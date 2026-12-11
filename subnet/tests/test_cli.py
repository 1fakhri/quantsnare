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
