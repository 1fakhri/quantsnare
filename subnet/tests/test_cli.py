"""CLI helpers: miner strategy secrets (M5) and the verify fetcher's streaming size cap (M8).
verify_round itself is covered end to end in test_validator.py."""

import asyncio

import httpx
import pytest

from quantsnare import cli
from quantsnare.config import Settings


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
    assert seen == ["https://quantsnare.vercel.app/data/rounds/3.json"]
    out = capsys.readouterr().out
    assert "quantsnare.vercel.app/data/rounds/3.json" in out
    assert "blob.vercel-storage.com" not in out and "secret-store" not in out


async def test_verify_needs_no_store_url(monkeypatch, tmp_path):
    seen = _verify_env(monkeypatch, tmp_path)
    monkeypatch.delenv("BLOB_BASE_URL", raising=False)
    assert await cli.run_verify(5) == 2  # no SystemExit for a missing BLOB_BASE_URL
    assert seen == ["https://quantsnare.vercel.app/data/rounds/5.json"]


async def test_verify_base_url_env_override(monkeypatch, tmp_path):
    seen = _verify_env(monkeypatch, tmp_path)
    monkeypatch.setenv("QS_VERIFY_BASE_URL", "http://localhost:3000/data/")
    await cli.run_verify(2)
    assert seen == ["http://localhost:3000/data/rounds/2.json"]


async def test_verify_base_url_flag_beats_env(monkeypatch, tmp_path):
    seen = _verify_env(monkeypatch, tmp_path)
    monkeypatch.setenv("QS_VERIFY_BASE_URL", "http://localhost:3000/data")
    await cli.run_verify(2, base_url="https://mirror.example/data")
    assert seen == ["https://mirror.example/data/rounds/2.json"]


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
