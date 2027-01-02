"""btauth/1 + miner HTTP server. Throwaway wallets live in tmp dirs; nothing touches .wallets/."""

import asyncio
import gzip
import json
import threading
import time
from pathlib import Path

import bittensor as bt
import pytest
import uvicorn
from bittensor import timelock
from fastapi.testclient import TestClient

from quantsnare import auth, sealing
from quantsnare.beacon import Signature
from quantsnare.miner import server as srv
from quantsnare.protocol import (
    EndpointResponses,
    Probe,
    ProbeSuite,
    Verdicts,
    decode_verdicts,
)
from quantsnare.types import Neuron
from tests.sealed_sample import ROUND, SIGNATURE

CALIBRATION = Path(__file__).resolve().parents[1] / "scripts" / "calibration_data" / "round_02.json.gz"


def _wallet(tmp_path, name):
    w = bt.Wallet(name, "hk", path=str(tmp_path))
    w.create_new_coldkey(use_password=False, suppress=True, on_mnemonic=lambda _m: None)
    w.create_new_hotkey(use_password=False, suppress=True, on_mnemonic=lambda _m: None)
    return w


@pytest.fixture
def miner_w(tmp_path):
    return _wallet(tmp_path, "miner")


@pytest.fixture
def validator_w(tmp_path):
    return _wallet(tmp_path, "validator")


class DummyStrategy:
    def __init__(self):
        self.fail = False

    def probes(self, round_id):
        return ProbeSuite(
            probes=[
                Probe(id=f"p{round_id}", messages=[{"role": "user", "content": "hi"}], max_tokens=8)
            ]
        )

    async def verdicts(self, responses):
        if self.fail:
            raise RuntimeError("secret internal detail")
        return Verdicts(round_id=responses.round_id, p={"ep-01": 0.9, "ep-02": 0.1})


class Env:
    def __init__(self, tmp_path, miner_w, validator_w, permit=True):
        self.strategy = DummyStrategy()
        self.miner_ss58 = miner_w.hotkey.ss58_address
        self.validator = validator_w
        self.store = auth.SqliteNonceStore(str(tmp_path / "nonces.db"))
        permitted = {validator_w.hotkey.ss58_address} if permit else set()
        self.app = srv.make_miner_app(
            self.strategy, self.miner_ss58, srv.StaticPermitCheck(permitted), self.store
        )
        self.client = TestClient(self.app)

    def post(self, path, body: bytes, *, sign=True, **kw):
        headers = {"content-type": "application/json"}
        if sign:
            headers.update(
                auth.sign_request(self.validator, "POST", path, body, self.miner_ss58, **kw)
            )
        return self.client.post(path, content=body, headers=headers)


@pytest.fixture
def env(tmp_path, miner_w, validator_w):
    return Env(tmp_path, miner_w, validator_w)


PROBES_BODY = json.dumps({"round_id": 3, "reveal_round": 99}).encode()


def _responses_body(reveal_round):
    return json.dumps(
        {
            "round_id": 7,
            "reveal_round": reveal_round,
            "results": {"ep-01": [{"status": "unavailable"}]},
        }
    ).encode()


# ---- auth ----------------------------------------------------------------------------------


def test_probes_happy_path(env):
    r = env.post("/probes", PROBES_BODY)
    assert r.status_code == 200
    assert ProbeSuite.model_validate(r.json()).probes[0].id == "p3"


def test_a_miner_can_see_it_was_probed(env, caplog):
    """An outside miner has no other local sign of a round: uvicorn's access log is off."""
    caplog.set_level("INFO", logger="quantsnare.miner")
    env.post("/probes", PROBES_BODY, sign=False)
    assert not caplog.records  # a refused request is not a round
    env.post("/probes", PROBES_BODY)
    assert "round 3: probe suite sent (1 probes)" in caplog.text
    env.post("/responses", _responses_body(timelock.current_round() + 1000))
    assert "round 7: sealed verdicts sent (2 endpoints)" in caplog.text


def test_rejects_unsigned(env):
    assert env.post("/probes", PROBES_BODY, sign=False).status_code == 401


def test_rejects_non_validator(tmp_path, miner_w, validator_w):
    e = Env(tmp_path, miner_w, validator_w, permit=False)
    assert e.post("/probes", PROBES_BODY).status_code == 403
    assert e.store.count() == 0  # no nonce write for a non-permitted (but validly signed) hotkey
    assert e.post("/probes", PROBES_BODY, sign=False).status_code == 401
    assert e.store.count() == 0


def test_rejects_replayed_nonce(env):
    nonce = time.time_ns()
    assert env.post("/probes", PROBES_BODY, nonce_ns=nonce).status_code == 200
    assert env.post("/probes", PROBES_BODY, nonce_ns=nonce).status_code == 401


def test_rejects_stale(env):
    r = env.post("/probes", PROBES_BODY, nonce_ns=time.time_ns() - 120 * 10**9)
    assert r.status_code == 401


def test_rejects_tampered_body(env):
    headers = auth.sign_request(env.validator, "POST", "/probes", PROBES_BODY, env.miner_ss58)
    r = env.client.post("/probes", content=PROBES_BODY + b" ", headers=headers)
    assert r.status_code == 401


def test_rejects_wrong_receiver(env, tmp_path):
    other = _wallet(tmp_path, "other").hotkey.ss58_address
    headers = auth.sign_request(env.validator, "POST", "/probes", PROBES_BODY, other)
    assert env.client.post("/probes", content=PROBES_BODY, headers=headers).status_code == 401


def test_rejects_wrong_path(env):
    headers = auth.sign_request(env.validator, "POST", "/responses", PROBES_BODY, env.miner_ss58)
    assert env.client.post("/probes", content=PROBES_BODY, headers=headers).status_code == 401


def test_auth_errors_do_not_echo_headers(env):
    headers = auth.sign_request(env.validator, "POST", "/probes", PROBES_BODY, env.miner_ss58)
    headers["X-Bittensor-Signature"] = "0xdeadbeefcafe"
    r = env.client.post("/probes", content=PROBES_BODY, headers=headers)
    assert r.status_code == 401
    for v in headers.values():
        assert v not in r.text
    assert r.json() == {"error": "unauthorized"}


def test_auth_runs_before_parsing(env, monkeypatch):
    def boom(*_a, **_k):
        raise AssertionError("parser must not run for unauthenticated requests")

    monkeypatch.setattr(srv.ProbesRequest, "model_validate_json", boom)
    assert env.post("/probes", b"not json at all", sign=False).status_code == 401


# ---- body cap ------------------------------------------------------------------------------


def _no_parser(monkeypatch):
    def boom(*_a, **_k):
        raise AssertionError("parser called on an oversize body")

    monkeypatch.setattr(srv.ProbesRequest, "model_validate_json", boom)
    monkeypatch.setattr(srv.EndpointResponses, "model_validate_json", boom)
    monkeypatch.setattr(json, "loads", boom)


def test_caps_follow_the_protocol():
    """/probes carries two integers; /responses at most 20 endpoints x 8 probes x 64 tokens, which
    measures about 109 bytes a token on real rounds."""
    assert srv.BODY_CAPS["/probes"] == 4096
    assert 109 * 20 * 8 * 64 * 1.25 < srv.BODY_CAPS["/responses"] < 2 * 1024 * 1024


def test_rejects_oversize_body_content_length(env, monkeypatch):
    _no_parser(monkeypatch)
    for path, cap in srv.BODY_CAPS.items():
        assert env.post(path, b"x" * (cap + 1), sign=False).status_code == 413
        assert env.post(path, b"x" * (cap + 1)).status_code == 413


def test_rejects_oversize_body_chunked(env, monkeypatch):
    _no_parser(monkeypatch)

    def gen(n):
        for _ in range(n // 1024 + 10):
            yield b"x" * 1024

    for path, cap in srv.BODY_CAPS.items():
        headers = auth.sign_request(env.validator, "POST", path, b"", env.miner_ss58)
        r = env.client.post(path, content=gen(cap), headers=headers)
        assert r.status_code == 413


def test_chunked_under_cap_still_works(env):
    body = PROBES_BODY

    def gen():
        yield body[:5]
        yield body[5:]

    headers = auth.sign_request(env.validator, "POST", "/probes", body, env.miner_ss58)
    r = env.client.post("/probes", content=gen(), headers=headers)
    assert r.status_code == 200


async def test_middleware_stops_reading_at_cap():
    reads = 0
    sent = []
    inner_called = False

    async def app(scope, receive, send):
        nonlocal inner_called
        inner_called = True

    async def receive():
        nonlocal reads
        reads += 1
        return {"type": "http.request", "body": b"x" * 100_000, "more_body": True}

    async def send(msg):
        sent.append(msg)

    mw = srv.BodyCapMiddleware(app, caps={"/x": 2 * 1024 * 1024})
    await mw({"type": "http", "path": "/x", "headers": []}, receive, send)
    assert sent[0]["status"] == 413
    assert not inner_called
    assert reads == 21  # 2 MiB crossed on the 21st 100 KB chunk; nothing more was read


@pytest.mark.parametrize("spoil, status", [
    ({}, None),
    ({"X-Bittensor-Version": None}, 401),
    ({"X-Bittensor-Version": "2"}, 401),
    ({"X-Bittensor-Hotkey": None}, 401),
    ({"X-Bittensor-Receiver": None}, 401),
    ({"X-Bittensor-Receiver": "5Other"}, 401),
    ({"X-Bittensor-Nonce": None}, 401),
    ({"X-Bittensor-Nonce": "x"}, 401),
    ({"X-Bittensor-Nonce": "1"}, 401),
    ({"X-Bittensor-Nonce": str(time.time_ns() + 3600 * 10**9)}, 401),
    ({"X-Bittensor-Hotkey": "5Stranger"}, 403),
])
async def test_bad_headers_are_refused_before_the_body_is_read(env, spoil, status):
    headers = auth.sign_request(env.validator, "POST", "/responses", b"", env.miner_ss58) | spoil
    reads, sent = [], []

    async def receive():
        reads.append(1)
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(msg):
        sent.append(msg)

    await env.app({"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1",
                   "method": "POST", "path": "/responses", "raw_path": b"/responses",
                   "query_string": b"", "root_path": "", "scheme": "http",
                   "client": ("127.0.0.1", 1), "server": ("127.0.0.1", 2),
                   "headers": [(k.lower().encode(), v.encode()) for k, v in headers.items()
                               if v is not None]}, receive, send)
    if status is None:  # good headers: the body is read and then judged
        assert reads and sent[0]["status"] == 422
    else:
        assert not reads and sent[0]["status"] == status


def test_unknown_paths_get_no_body_buffer(env):
    assert env.client.post("/other", content=b"x" * 100).status_code == 404
    assert env.client.get("/docs").status_code == 404


async def test_real_server_cuts_a_slow_body_and_limits_connections(env, monkeypatch):
    """A caller with good headers that never finishes its body, against the real uvicorn."""
    monkeypatch.setattr(srv, "BODY_TIMEOUT_S", 0.3)
    config = srv.server_config(env.app, 0)
    config.host = "127.0.0.1"
    assert 0 < config.limit_concurrency <= 256
    server = uvicorn.Server(config)
    task = asyncio.create_task(server.serve())
    try:
        while not server.started:
            await asyncio.sleep(0.01)
        port = server.servers[0].sockets[0].getsockname()[1]
        headers = auth.sign_request(env.validator, "POST", "/responses", b"x" * 1000,
                                    env.miner_ss58)
        head = "".join(f"{k}: {v}\r\n" for k, v in headers.items())
        reader, writer = await asyncio.open_connection("127.0.0.1", port)
        writer.write(f"POST /responses HTTP/1.1\r\nhost: x\r\ncontent-length: 1000\r\n{head}"
                     "\r\nabc".encode())
        reply = await asyncio.wait_for(reader.read(), 5)  # answered, then closed by the server
        assert reply.startswith(b"HTTP/1.1 408 ")
        writer.close()
    finally:
        server.should_exit = True
        await task


def test_realistic_reference_responses_body_is_accepted(env):
    """A real 20-endpoint reference-suite round (Task 7 calibration data, ~410 KB) fits."""
    raw = json.loads(gzip.decompress(CALIBRATION.read_bytes()))
    body = EndpointResponses(round_id=7, reveal_round=timelock.current_round() + 20,
                             results=raw["responses"]["results"]).model_dump_json().encode()
    assert 256 * 1024 < len(body) < srv.BODY_CAPS["/responses"]
    r = env.post("/responses", body)
    assert r.status_code == 200, r.text
    assert r.json()["sealed"]


# ---- /responses ----------------------------------------------------------------------------


def test_responses_returns_sealed_verdicts(env, monkeypatch):
    """Sealed to a round whose signature we have, as if it were still to come."""
    monkeypatch.setattr(timelock, "current_round", lambda at=None: ROUND - 5)
    r = env.post("/responses", _responses_body(ROUND))
    assert r.status_code == 200
    v = decode_verdicts(sealing.open_sealed(r.json()["sealed"], Signature(ROUND, SIGNATURE)))
    assert v.round_id == 7
    assert v.p == {"ep-01": 0.9, "ep-02": 0.1}


def test_responses_seals_without_network(env):
    r = env.post("/responses", _responses_body(timelock.current_round() + 100))
    assert r.status_code == 200
    bytes.fromhex(r.json()["sealed"])


def test_malformed_responses_422(env):
    r = env.post("/responses", b'{"round_id": "x"}')
    assert r.status_code == 422
    assert r.json() == {"error": "invalid request"}
    assert env.post("/responses", b"\xff\xfe").status_code == 422


def test_probes_extra_key_422(env):
    body = json.dumps({"round_id": 1, "reveal_round": 2, "evil": 1}).encode()
    assert env.post("/probes", body).status_code == 422


def test_reveal_round_not_in_future_422(env):
    past = timelock.current_round() - 5
    assert env.post("/responses", _responses_body(past)).status_code == 422


def test_strategy_failure_is_generic_500(env, caplog):
    env.strategy.fail = True
    r = env.post("/responses", _responses_body(timelock.current_round() + 100))
    assert r.status_code == 500
    assert "secret internal detail" not in r.text
    assert r.json() == {"error": "internal error"}
    assert "secret internal detail" in caplog.text


# ---- nonce store ---------------------------------------------------------------------------


def test_nonce_store_basic(tmp_path):
    s = auth.SqliteNonceStore(str(tmp_path / "n.db"))
    assert s.check_and_store("a", 1) is True
    assert s.check_and_store("a", 1) is False
    assert s.check_and_store("b", 1) is True


def test_nonce_store_persists(tmp_path):
    p = str(tmp_path / "n.db")
    assert auth.SqliteNonceStore(p).check_and_store("a", 1) is True
    assert auth.SqliteNonceStore(p).check_and_store("a", 1) is False


def test_nonce_store_concurrent_same_nonce_one_winner(tmp_path):
    p = str(tmp_path / "n.db")
    stores = [auth.SqliteNonceStore(p) for _ in range(8)]  # separate connections too
    results, barrier = [], threading.Barrier(8)

    def go(s):
        barrier.wait()
        results.append(s.check_and_store("a", 42))

    ts = [threading.Thread(target=go, args=(s,)) for s in stores]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert results.count(True) == 1


def test_nonce_store_prunes_old(tmp_path):
    now = [1000.0]
    s = auth.SqliteNonceStore(str(tmp_path / "n.db"), clock=lambda: now[0])
    assert s.check_and_store("a", 1)
    now[0] += s.retention + 1
    assert s.check_and_store("b", 2)
    assert s.count() == 1  # "a" pruned


def test_nonce_store_retention_covers_btauth_window(tmp_path):
    s = auth.SqliteNonceStore(str(tmp_path / "n.db"))
    assert s.retention >= auth.MAX_AGE_S + bt.http_auth.DEFAULT_ALLOWED_SKEW


# ---- permit check --------------------------------------------------------------------------


def _n(hk, permit=True, stake=2000.0):
    return Neuron(
        uid=0, hotkey=hk, coldkey="c", ip=None, port=None, validator_permit=permit, stake=stake
    )


class FakeChain:
    def __init__(self, neurons):
        self.neurons = neurons
        self.calls = 0
        self.fail = False
        self.hang = False

    async def miners(self, netuid):
        self.calls += 1
        if self.hang:
            await asyncio.Event().wait()
        if self.fail:
            raise ConnectionError("chain down")
        return self.neurons


async def test_permit_fails_closed_without_cache():
    chain = FakeChain([_n("v")])
    chain.fail = True
    pc = srv.MetagraphPermitCheck(chain, 1, 1000)
    await pc.refresh()
    assert pc.allowed("v") is False


async def test_permit_first_fetch_bounded_then_fails_closed():
    chain = FakeChain([_n("v")])
    chain.hang = True
    pc = srv.MetagraphPermitCheck(chain, 1, 1000, timeout_s=0.1)
    t0 = time.monotonic()
    await pc.refresh()
    assert time.monotonic() - t0 < 1
    assert pc.allowed("v") is False


async def test_permit_rules():
    chain = FakeChain(
        [_n("v"), _n("lowstake", stake=5), _n("nopermit", permit=False), _n("m", False, 0)]
    )
    pc = srv.MetagraphPermitCheck(chain, 1, 1000)
    await pc.refresh()
    assert pc.allowed("v") is True
    assert pc.allowed("lowstake") is False
    assert pc.allowed("nopermit") is False
    assert pc.allowed("unknown") is False


async def test_permit_refreshes_in_background_at_most_every_ttl():
    t = [0.0]
    chain = FakeChain([_n("v")])
    pc = srv.MetagraphPermitCheck(chain, 1, 1000, ttl_s=60, clock=lambda: t[0])
    await pc.refresh()
    await pc.refresh()
    assert chain.calls == 1
    t[0] = 61
    chain.neurons = [_n("v", stake=1)]
    await pc.refresh()  # returns at once, stale cache still served
    assert pc.allowed("v") is True
    await pc.settle()
    assert chain.calls == 2
    assert pc.allowed("v") is False


async def test_permit_failed_refresh_keeps_last_good_cache():
    t = [0.0]
    chain = FakeChain([_n("v")])
    pc = srv.MetagraphPermitCheck(chain, 1, 1000, ttl_s=60, clock=lambda: t[0])
    await pc.refresh()
    t[0] = 61
    chain.fail = True
    await pc.refresh()
    await pc.settle()
    assert pc.allowed("v") is True
    await pc.refresh()
    assert chain.calls == 2  # the failed attempt still counts toward the ttl


async def test_permit_empty_neuron_list_keeps_old_cache():
    t = [0.0]
    chain = FakeChain([_n("v")])
    pc = srv.MetagraphPermitCheck(chain, 1, 1000, ttl_s=60, clock=lambda: t[0])
    await pc.refresh()
    t[0] = 61
    chain.neurons = []
    await pc.refresh()
    await pc.settle()
    assert chain.calls == 2
    assert pc.allowed("v") is True


async def test_permit_hung_chain_does_not_stall_requests():
    t = [0.0]
    chain = FakeChain([_n("v")])
    pc = srv.MetagraphPermitCheck(chain, 1, 1000, ttl_s=60, timeout_s=0.2, clock=lambda: t[0])
    await pc.refresh()
    t[0] = 61
    chain.hang = True
    t0 = time.monotonic()
    await asyncio.gather(*(pc.refresh() for _ in range(20)))
    assert time.monotonic() - t0 < 1
    assert pc.allowed("v") is True
    await pc.settle()
    assert chain.calls == 2  # single flight
    assert pc.allowed("v") is True  # timeout kept the cache


async def test_permit_concurrent_first_fetch_single_flight():
    chain = FakeChain([_n("v")])
    pc = srv.MetagraphPermitCheck(chain, 1, 1000)
    await asyncio.gather(*(pc.refresh() for _ in range(10)))
    assert chain.calls == 1
    assert pc.allowed("v") is True


def test_server_uses_metagraph_permit_check(tmp_path, miner_w, validator_w):
    hk = validator_w.hotkey.ss58_address
    pc = srv.MetagraphPermitCheck(FakeChain([_n(hk)]), 1, 1000)
    app = srv.make_miner_app(
        DummyStrategy(),
        miner_w.hotkey.ss58_address,
        pc,
        auth.SqliteNonceStore(str(tmp_path / "n.db")),
    )
    c = TestClient(app)
    h = auth.sign_request(validator_w, "POST", "/probes", PROBES_BODY, miner_w.hotkey.ss58_address)
    assert c.post("/probes", content=PROBES_BODY, headers=h).status_code == 200
