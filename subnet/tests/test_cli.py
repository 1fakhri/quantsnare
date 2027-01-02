"""CLI helpers: miner strategy secrets (M5) and the verify fetcher's streaming size cap (M8).
verify_round itself is covered end to end in test_validator.py."""

import asyncio
from pathlib import Path

import httpx
import pytest

from quantsnare import cli
from quantsnare.config import ConfigError, Settings


def test_sybil_uses_only_its_own_secret_path(tmp_path):
    s = Settings(reference_secret_path=str(tmp_path / "ref.secret"),
                 sybil_secret_path=str(tmp_path / "syb.secret"))
    cli.build_strategy("sybil", s)
    assert (tmp_path / "syb.secret").exists()
    assert not (tmp_path / "ref.secret").exists()
    cli.build_strategy("reference", s)
    assert (tmp_path / "ref.secret").read_bytes() != (tmp_path / "syb.secret").read_bytes()


def test_sybil_refuses_the_reference_secret_path(tmp_path):
    same = str(tmp_path / "ref.secret")
    s = Settings(reference_secret_path=same, sybil_secret_path=str(tmp_path / "." / "ref.secret"))
    with pytest.raises(SystemExit, match="QS_SYBIL_SECRET_PATH"):
        cli.build_strategy("sybil", s)
    assert not (tmp_path / "ref.secret").exists()
    cli.build_strategy("reference", s)  # the reference itself still starts


async def test_fetch_json_caps_size_while_streaming(monkeypatch):
    async def endless():
        while True:
            yield b"x" * 65536

    http = httpx.AsyncClient(transport=httpx.MockTransport(
        lambda req: httpx.Response(200, content=endless())))
    status, doc, note = await asyncio.wait_for(cli._fetch_json(http, "https://x/r.json"), 5)
    assert (status, doc) == (200, None) and note == f"larger than {cli.MAX_DOC_BYTES} bytes"


async def test_fetch_json_notes():
    def route(req):
        if req.url.path == "/missing":
            return httpx.Response(404)
        if req.url.path == "/garbage":
            return httpx.Response(200, content=b"{not json")
        if req.url.path == "/down":
            raise httpx.ConnectError("refused")
        return httpx.Response(200, json={"ok": 1})

    http = httpx.AsyncClient(transport=httpx.MockTransport(route))
    assert await cli._fetch_json(http, "https://x/missing") == (404, None, "HTTP 404")
    assert await cli._fetch_json(http, "https://x/garbage") == (200, None, "not JSON")
    assert (await cli._fetch_json(http, "https://x/down"))[0] == 0
    assert await cli._fetch_json(http, "https://x/ok") == (200, {"ok": 1}, "")


# ---- verify reads through the site proxy (security gate 1, M-1 follow-up) ------------------

STORE = "https://secret-store.public.blob.vercel-storage.com"


class _FakeChain:
    def __init__(self, wallet):
        self.connected_to = None

    async def connect(self, network):
        self.connected_to = network

    async def close(self):
        pass

    async def plan_commitment(self, netuid, hotkey, block=None):
        return None, None


def _verify_env(monkeypatch, tmp_path):
    """run_verify with a recording MockTransport and a fake chain. Returns the requested URLs."""
    import quantsnare.chain

    seen: list[str] = []

    def route(req: httpx.Request) -> httpx.Response:
        seen.append(str(req.url))
        return httpx.Response(404)

    real_client = httpx.AsyncClient
    monkeypatch.setattr(cli.httpx, "AsyncClient",
                        lambda *a, **kw: real_client(transport=httpx.MockTransport(route)))
    monkeypatch.setattr(quantsnare.chain, "Chain", _FakeChain)
    monkeypatch.setattr(cli, "VERIFY_WAIT_S", 0)
    monkeypatch.chdir(tmp_path)  # no stray .env
    monkeypatch.delenv("QS_VERIFY_BASE_URL", raising=False)
    monkeypatch.setenv("BLOB_BASE_URL", STORE)  # set, but verify must not use it
    return seen


async def test_verify_defaults_to_the_site_proxy(monkeypatch, tmp_path, capsys):
    seen = _verify_env(monkeypatch, tmp_path)
    assert cli.SITE_DATA_URL == "https://quantsnare.vercel.app/data"
    assert await cli.run_verify(3) == 2  # 404: not revealed yet
    assert seen == ["https://quantsnare.vercel.app/data/rounds/3.json",
                    "https://quantsnare.vercel.app/data/index.json"]  # 404: index read once
    out = capsys.readouterr().out
    assert "quantsnare.vercel.app/data/rounds/3.json" in out
    assert "blob.vercel-storage.com" not in out and "secret-store" not in out


async def test_verify_needs_no_store_url(monkeypatch, tmp_path):
    seen = _verify_env(monkeypatch, tmp_path)
    monkeypatch.delenv("BLOB_BASE_URL", raising=False)
    assert await cli.run_verify(5) == 2  # no SystemExit for a missing BLOB_BASE_URL
    assert seen[0] == "https://quantsnare.vercel.app/data/rounds/5.json"


async def test_verify_base_url_env_override(monkeypatch, tmp_path):
    seen = _verify_env(monkeypatch, tmp_path)
    monkeypatch.setenv("QS_VERIFY_BASE_URL", "http://localhost:3000/data/")
    await cli.run_verify(2)
    assert seen[0] == "http://localhost:3000/data/rounds/2.json"


async def test_verify_base_url_flag_beats_env(monkeypatch, tmp_path):
    seen = _verify_env(monkeypatch, tmp_path)
    monkeypatch.setenv("QS_VERIFY_BASE_URL", "http://localhost:3000/data")
    await cli.run_verify(2, base_url="https://mirror.example/data")
    assert seen[0] == "https://mirror.example/data/rounds/2.json"


# ---- verify explains rounds the site cannot serve (review I1) ----------------------------

SITE = "https://quantsnare.vercel.app/data"


def _site(index: dict | None, *, round_status: int = 404, index_status: int = 200):
    """A MockTransport client: rounds/<id>.json -> round_status, index.json -> the index."""
    seen: list[str] = []

    def route(req: httpx.Request) -> httpx.Response:
        seen.append(req.url.path)
        if req.url.path.endswith("/index.json"):
            if index is None:
                return httpx.Response(index_status, json={"error": "feed_unavailable"})
            return httpx.Response(200, json=index)
        return httpx.Response(round_status, json={"error": "not_found"})

    return httpx.AsyncClient(transport=httpx.MockTransport(route)), seen


def _index(*entries: tuple[int, str]) -> dict:
    return {"status": "running", "rounds": [{"id": i, "status": s} for i, s in entries]}


async def _verify(http, round_id: int, wait_s: float = 90.0) -> int:
    # a 90 s wait budget: returning within 2 s proves there was no wait
    return await asyncio.wait_for(cli.verify_round(
        round_id, base_url=SITE, chain=_FakeChain(None), http=http, wait_s=wait_s,
        poll_s=0.01), 2)


async def test_verify_round_older_than_the_window_exits_at_once(capsys):
    http, seen = _site(_index((60, "sealed"), (59, "revealed"), (11, "revealed")))
    assert await _verify(http, 3) == 2
    assert seen == ["/data/rounds/3.json", "/data/index.json"]
    out = capsys.readouterr().out
    assert "outside the site's window" in out and "11" in out and "60" in out
    assert "--base-url" in out and "not revealed yet" not in out


async def test_verify_round_listed_revealed_but_not_served_exits_at_once(capsys):
    http, seen = _site(_index((12, "revealed"), (11, "revealed")))
    assert await _verify(http, 12) == 2
    assert seen == ["/data/rounds/12.json", "/data/index.json"]
    out = capsys.readouterr().out
    assert "site cache" in out and "--base-url" in out and "not revealed yet" not in out


async def test_verify_round_not_revealed_yet_still_waits(capsys):
    """The current round (sealed) and the next one are worth the wait; the index is read once."""
    for rid in (12, 13):
        http, seen = _site(_index((12, "sealed"), (11, "revealed")))
        assert await _verify(http, rid, wait_s=0.05) == 2
        assert seen.count("/data/index.json") == 1 and seen.count(f"/data/rounds/{rid}.json") > 1
        assert "not revealed yet" in capsys.readouterr().out


@pytest.mark.parametrize(("rid", "status"), [(11, "failed"), (12, "paused_credit"),
                                             (13, None)])
async def test_verify_round_that_will_never_be_revealed_exits_at_once(capsys, rid, status):
    """N2: an aborted (failed), paused_credit, or unlisted id inside the window is never
    revealed: say so at once."""
    http, seen = _site(_index((14, "sealed"), (12, "paused_credit"), (11, "failed"),
                              (10, "revealed")))
    assert await _verify(http, rid) == 2
    assert seen == [f"/data/rounds/{rid}.json", "/data/index.json"]
    out = capsys.readouterr().out
    assert f"round {rid} was not revealed (status {status or 'not listed'})" in out
    assert "not revealed yet" not in out


async def test_verify_unreadable_index_falls_back_to_waiting(capsys):
    http, seen = _site(None, index_status=404)
    assert await _verify(http, 3, wait_s=0.05) == 2
    assert seen.count("/data/index.json") == 1
    assert "not revealed yet" in capsys.readouterr().out


async def test_verify_503_is_site_feed_unavailable(capsys):
    http, seen = _site(_index((11, "revealed")), round_status=503)
    assert await _verify(http, 11) == 2
    assert seen == ["/data/rounds/11.json"]
    out = capsys.readouterr().out
    assert "site feed unavailable" in out and "not revealed yet" not in out


def test_verify_wait_comment_names_the_site_cache():
    lines = Path(cli.__file__).read_text("utf-8").splitlines()
    i = next(n for n, ln in enumerate(lines) if ln.startswith("VERIFY_WAIT_S"))
    comment = " ".join(ln for ln in lines[max(0, i - 4):i] if ln.startswith("#"))
    assert "site proxy" in comment and "revalidate" in comment  # review M4
    assert "Blob CDN's minimum" not in lines[i]


def test_verify_argparse_passes_base_url(monkeypatch):
    got = {}

    async def fake_run_verify(round_id, validator=None, base_url=None):
        got.update(round_id=round_id, validator=validator, base_url=base_url)
        return 0

    monkeypatch.setattr(cli, "run_verify", fake_run_verify)
    with pytest.raises(SystemExit) as e:
        cli.main(["verify", "--round", "4", "--base-url", "https://mirror.example/data"])
    assert e.value.code == 0
    assert got == {"round_id": 4, "validator": None, "base_url": "https://mirror.example/data"}
    with pytest.raises(SystemExit):
        cli.main(["verify", "--round", "4"])
    assert got["base_url"] is None


async def test_refused_validator_start_has_no_side_effects(monkeypatch, tmp_path):
    """validator-testnet restarts by itself: a refusal must stop before the wallet, the chain, the
    store and the state file, so Docker's (backed-off) retries do nothing."""
    import bittensor as bt

    from quantsnare import chain

    def touched(*_a, **_kw):
        raise AssertionError("a refused start went past the settings check")

    for name in ("OPENROUTER_API_KEY", "BLOB_READ_WRITE_TOKEN", "BLOB_BASE_URL"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.chdir(tmp_path)  # no stray .env
    monkeypatch.setattr(bt, "Wallet", touched)
    monkeypatch.setattr(chain, "Chain", touched)
    monkeypatch.setattr(cli, "WALLETS_DIR", str(tmp_path / "wallets"))
    with pytest.raises(ConfigError, match="OPENROUTER_API_KEY"):
        await cli.run_validator(once=False)
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("commit,shown", [("abc123", "abc123"), ("", "not a release build")])
def test_validator_start_logs_the_released_commit(monkeypatch, caplog, commit, shown):
    async def fake_run_validator(once):
        pass

    monkeypatch.setattr(cli, "run_validator", fake_run_validator)
    monkeypatch.setenv("QS_GIT_COMMIT", commit)
    with caplog.at_level("INFO", logger=cli.log.name):
        cli.main(["validator"])
    assert f"code version: {shown}" in caplog.text


async def test_verify_escapes_what_a_document_says(capsys):
    """A mirror's document must not be able to print its own result line."""
    forged = "5Val\nMATCH\x1b[2J"
    doc = {"status": "revealed", "plan": {"round_id": "7\nMATCH"}, "netuid": 1,
           "validator_ss58": forged, "plan_commit_block": 5}
    for body, kw in ((doc, {}), (doc, {"validator": "5Other"}),
                     ({**doc, "plan": {"round_id": 7}}, {})):
        http = httpx.AsyncClient(transport=httpx.MockTransport(
            lambda r, b=body: httpx.Response(200, json=b)))
        assert await cli.verify_round(7, base_url="https://x", chain=_FakeChain(None), http=http,
                                      wait_s=0, **kw) in (1, 2)
    out = capsys.readouterr().out
    assert "5Val" in out and "\x1b" not in out
    assert "MATCH" not in out.splitlines()
