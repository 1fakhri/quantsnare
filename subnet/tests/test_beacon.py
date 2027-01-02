"""The drand beacon through several relays, and what the validator does when none answers. The
relays are fakes; the signatures are real (sealed_sample.py), checked by the real native code."""

import asyncio
import gzip
import json
import struct

import httpx
import pytest
from bittensor import timelock

from quantsnare import beacon as bmod
from quantsnare import validator as vmod
from quantsnare.beacon import CHAIN_HASH, Beacon, BeaconUnreachable, Signature
from quantsnare.sealing import SealError, open_sealed
from tests.sealed_sample import NEXT_SIGNATURE, ROUND, SEALED, SIGNATURE
from tests.test_validator import (  # noqa: F401
    GRACE_S,
    ROUND_S,
    T0,
    Env,
    FakeMiner,
    Host,
    hk,
    saved_state,
    wallet,
)

RELAYS = ("https://one.example", "https://two.example", "https://three.example")
PUBLISHED = timelock.reveal_time(ROUND).timestamp()


def answer(**over) -> httpx.Response:
    body = {"round": ROUND, "signature": SIGNATURE, "randomness": "x"} | over
    return httpx.Response(200, content=json.dumps(body))


def relays(*answers, **kw):
    """(beacon, requests): relay i answers with answers[i]: a response, an exception or a callable."""
    seen = []

    async def handler(req):
        seen.append(req)
        a = answers[[r.removeprefix("https://") for r in RELAYS].index(req.url.host)]
        a = a() if callable(a) else a
        if asyncio.iscoroutine(a):
            a = await a
        if isinstance(a, Exception):
            raise a
        return a

    kw = {"wall": lambda: PUBLISHED + 60, **kw}
    return Beacon(RELAYS[:len(answers)], transport=httpx.MockTransport(handler), **kw), seen


async def _hang():
    await asyncio.sleep(3600)


BAD = {
    "down": httpx.ConnectError("refused"), "timeout": httpx.ConnectTimeout("slow"),
    "500": httpx.Response(500), "404": httpx.Response(404, json={"error": "no such round"}),
    "redirect": httpx.Response(302, headers={"location": "https://evil.example/x"}),
    "not-json": httpx.Response(200, content=b"<html>"), "list": httpx.Response(200, json=[]),
    "deep": httpx.Response(200, content=b"[" * 3000), "null": httpx.Response(200, json=None),
    "huge": httpx.Response(200, content=b" " * 100_000),
    "gzip-bomb": lambda: httpx.Response(200, headers={"content-encoding": "gzip"},
                                        stream=httpx.ByteStream(gzip.compress(b" " * 10**7))),
    "other-round": answer(round=ROUND + 1), "round-text": answer(round=str(ROUND)),
    "no-round": httpx.Response(200, json={"signature": SIGNATURE}),
    "signature-of-another-round": answer(signature=NEXT_SIGNATURE),
    "forged-signature": answer(signature="ab" * 48), "zero-signature": answer(signature="00" * 48),
    "infinity": answer(signature="c0" + "00" * 47), "short": answer(signature="ab"),
    "long": answer(signature=SIGNATURE * 2), "not-hex": answer(signature="zz" * 48),
    "null-signature": answer(signature=None), "lone-surrogate": answer(signature="\ud800" * 96),
}


@pytest.mark.parametrize("bad", list(BAD), ids=list(BAD))
async def test_a_bad_relay_is_skipped_for_the_next_one(bad):
    beacon, seen = relays(BAD[bad], answer())
    assert await beacon.signature(ROUND) == Signature(ROUND, SIGNATURE)
    assert [r.url.host for r in seen] == ["one.example", "two.example"]
    beacon, _ = relays(BAD[bad], BAD[bad])
    assert await beacon.signature(ROUND) is None


async def test_a_relay_that_never_answers_is_skipped(monkeypatch):
    monkeypatch.setattr(bmod, "RELAY_TIMEOUT_S", 0.05)
    beacon, _ = relays(_hang, answer())
    assert (await asyncio.wait_for(beacon.signature(ROUND), 2)).hex == SIGNATURE


async def test_requests_name_the_chain_and_carry_nothing_of_ours():
    cookie = httpx.Response(503, headers={"set-cookie": "a=b; Domain=two.example"})
    beacon, seen = relays(cookie, answer(), answer())
    await beacon.signature(ROUND)
    await beacon.signature(ROUND)
    assert [str(r.url) for r in seen] == [
        f"{relay}/{CHAIN_HASH}/public/{ROUND}" for relay in RELAYS[:2] * 2]  # stops at the first good one
    assert not any("cookie" in r.headers or "authorization" in r.headers for r in seen)
    assert CHAIN_HASH == "52db9ba70e0cc0f6eaf7803dd07447a1f5477735fd3f661792ba94600c84e971"
    assert "https://drand.cloudflare.com" in bmod.RELAYS and len(bmod.RELAYS) >= 3
    assert all(r.startswith("https://") for r in bmod.RELAYS)


async def test_signature_waits_until_the_round_is_published():
    now = [PUBLISHED - 100]

    async def sleep(s):
        now[0] += s

    beacon, seen = relays(lambda: answer() if now[0] >= PUBLISHED else httpx.Response(404),
                          wall=lambda: now[0], sleep=sleep)
    assert (await beacon.signature(ROUND)).hex == SIGNATURE
    assert len(seen) == 1 and now[0] < PUBLISHED + 5


async def test_check_needs_one_relay_with_a_recent_round():
    wall = lambda: PUBLISHED + bmod.CHECK_ROUNDS_BACK * 3
    beacon, _ = relays(httpx.ConnectError("x"), answer(), wall=wall)
    await beacon.check()
    for bad in (httpx.ConnectError("x"), answer(signature=NEXT_SIGNATURE), answer(round=1)):
        beacon, _ = relays(bad, bad, wall=wall)
        with pytest.raises(BeaconUnreachable):
            await beacon.check()


# ---- opening with a signature -----------------------------------------------------------------

GOOD = Signature(ROUND, SIGNATURE)


def test_a_verdict_opens_only_with_its_rounds_signature():
    assert json.loads(open_sealed(SEALED, GOOD))["r"] == 21
    for sig in (Signature(ROUND, NEXT_SIGNATURE), Signature(ROUND + 1, NEXT_SIGNATURE)):
        with pytest.raises(SealError):
            open_sealed(SEALED, sig)


# ---- the round --------------------------------------------------------------------------------

def sealed_for(round_: int) -> str:
    return (bytes.fromhex(SEALED)[:-8] + struct.pack("<Q", round_)).hex()


class Sealer(FakeMiner):
    """Answers /responses with a fixed sealed verdict."""

    def __init__(self, hotkey, sealed):
        super().__init__(hotkey)
        self.sealed = sealed

    async def handle(self, req, events):
        if req.url.path == "/responses":
            return httpx.Response(200, json={"sealed": self.sealed})
        return await super().handle(req, events)


async def test_real_verdicts_open_through_the_second_relay(tmp_path, wallet, monkeypatch):  # noqa: F811
    """The whole path with the real native code: the first relay lies, and bad verdicts next to the
    good one cost only their senders. The signature is fetched once for everybody."""
    broken = bytearray.fromhex(SEALED)
    broken[200] ^= 1
    bad = {hk(2): broken.hex(), hk(3): sealed_for(ROUND + 1), hk(4): sealed_for(1), hk(5): "ab" * 300}
    env = Env(tmp_path, wallet, [Sealer(hk(1), SEALED), *(Sealer(h, s) for h, s in bad.items())])
    v = env.validator
    v.state.last_round_id, v.state.published_rounds = 20, None  # the sample is a verdict of round 21
    monkeypatch.setattr(v, "_reveal_round", lambda: ROUND)
    v.wall = lambda: PUBLISHED - 60
    v.opener = vmod._default_opener
    real, seen = relays(answer(signature=NEXT_SIGNATURE), answer())
    monkeypatch.setattr(v.beacon, "signature", real.signature)
    out = await v.run_round()
    assert (out.round_id, out.status, len(seen)) == (21, "revealed", 2)
    assert out.verdicts[hk(1)].p["ep-20"] == 0.123
    assert all(out.verdicts[h] is None and out.scores[h] == 0 for h in bad)


async def test_no_relay_before_the_round_means_nothing_is_spent(tmp_path, wallet, caplog):  # noqa: F811
    state = saved_state(T0 - 25 * 3600)
    host = Host(tmp_path, wallet, state)
    host.env.beacon.down = True
    await host.run(6 * 3600)
    env = host.env
    assert host.paid == [] and env.router.calls == [] and env.router.health_calls == []
    assert env.blob.puts == [] and env.chain.commitment is None
    saved = json.loads(env.state_path.read_text())
    assert saved["last_round_id"] == 17 and saved["last_round_started_at"] == T0 - 25 * 3600
    assert saved["ema"] == state["ema"] and host.weights_at[0] < GRACE_S + 120
    assert 5 < len(env.beacon.checks) < 20  # retried, with a backoff
    assert "round skipped, nothing spent or written" in caplog.text
    env.beacon.down = False
    recovered = host.now - T0
    await host.run(3600)
    assert host.paid == [recovered + GRACE_S]  # it was still due


async def test_a_forced_round_refuses_without_a_beacon(tmp_path, wallet):  # noqa: F811
    env = Env(tmp_path, wallet, [FakeMiner(hk(1), "oracle")])
    env.beacon.down = True
    with pytest.raises(BeaconUnreachable):
        await env.validator.run_round()
    assert env.router.health_calls == [] and env.blob.puts == []


async def test_beacon_outage_at_the_reveal_fails_the_round_and_nobodys_score(tmp_path, wallet):  # noqa: F811
    host = Host(tmp_path, wallet, saved_state(T0 - 25 * 3600))
    env = host.env
    env.add_miner(FakeMiner(hk(2), "undecryptable"))
    env.beacon.missing = 10**9
    await host.run(GRACE_S + ROUND_S - 1)
    assert host.paid == [GRACE_S]
    saved = json.loads(env.state_path.read_text())
    assert saved["ema"] == {hk(1): 0.4} and saved["last_round_id"] == 18
    # weights: only the unchanged scores are ever submitted
    assert all(set(w) == {2} for w in env.chain.weights)
    entry = env.blob.doc("index.json")["rounds"][0]
    assert (entry["id"], entry["status"], entry["reason"]) == (18, "failed", "beacon_unreachable")
    assert "rounds/18.json" not in env.blob.docs and "verdicts/latest.json" not in env.blob.docs
    assert not any(e[0] == "open" for e in env.events)
    waited = env.beacon.asked_at[-1] - env.beacon.asked_at[0]
    assert vmod.BEACON_WAIT_S * 0.9 <= waited <= vmod.BEACON_WAIT_S + 60
    assert len(env.beacon.asked_at) < 100
    # the next round is not delayed, and scores as usual
    env.beacon.missing = 0
    await host.run(GRACE_S + 10)
    assert len(host.paid) == 2 and host.paid[1] <= 2 * GRACE_S + ROUND_S
    assert [r["status"] for r in env.blob.doc("index.json")["rounds"][:2]] == ["revealed", "failed"]


async def test_weights_stay_alive_while_waiting_for_the_beacon(tmp_path, wallet):  # noqa: F811
    """The last set was long ago: a keep-alive falls due during the wait, and is not held back."""
    state = saved_state(T0 - 25 * 3600) | {"last_weights_block": 1_000_000 - 2400}
    host = Host(tmp_path, wallet, state)
    host.env.beacon.missing = 10**9
    await host.run(3600)
    wait_from = host.env.beacon.asked_at[0] - T0
    assert any(wait_from < t < wait_from + vmod.BEACON_WAIT_S for t in host.weights_at)


async def test_a_beacon_that_comes_back_in_time_saves_the_round(tmp_path, wallet):  # noqa: F811
    host = Host(tmp_path, wallet, saved_state(T0 - 25 * 3600))
    host.env.add_miner(FakeMiner(hk(2), "undecryptable"))
    host.env.beacon.missing = 12
    await host.run(3600)
    doc = host.env.blob.doc("rounds/18.json")
    scores = {m["hotkey"]: m["score"] for m in doc["miners"]}
    assert doc["status"] == "revealed" and scores[hk(1)] > 0.5 and scores[hk(2)] == 0


async def test_bad_verdicts_never_look_like_an_outage(tmp_path, wallet):  # noqa: F811
    """Every verdict of the round is unusable but the beacon answers: that is the miners' fault."""
    env = Env(tmp_path, wallet, [FakeMiner(hk(1), "undecryptable"), FakeMiner(hk(2), "wrong_round")])
    env.validator.state.ema = {hk(1): 0.5, hk(2): 0.5}
    out = await env.validator.run_round()
    assert out.status == "revealed" and out.scores == {hk(1): 0.0, hk(2): 0.0}
    assert out.ema[hk(1)] < 0.5
    assert len(env.beacon.asked_at) == 1


async def test_miners_without_a_verdict_are_scored_even_in_an_outage(tmp_path, wallet):  # noqa: F811
    """Nothing was sealed, so nothing waits for the beacon."""
    env = Env(tmp_path, wallet, [FakeMiner(hk(1), "garbage")])
    env.beacon.missing = 10**9
    out = await env.validator.run_round()
    assert out.status == "revealed" and out.scores == {hk(1): 0.0} and env.beacon.asked_at == []
