"""Replies from miners, providers and document mirrors, on real loopback sockets: a small reply that
inflates to a large one must be refused without being inflated."""

import gzip
import json
import tracemalloc

import httpx
import pytest

from quantsnare import cli
from quantsnare import openrouter as orr
from quantsnare import validator as vmod
from quantsnare.miner.adversaries import Copier
from quantsnare.openrouter import EndpointUnavailable
from quantsnare.types import Neuron
from tests.test_store import reading
from tests.test_validator import Env, FakeMiner, hk, wallet  # noqa: F401

INFLATED = 24 * 2**20
PEAK = 6 * 2**20  # far below INFLATED, far above what an honest read needs
MESSAGES = [{"role": "user", "content": "hi"}]


def bomb(layers: int) -> bytes:
    body = b"[" + b" " * INFLATED + b"]"
    for _ in range(layers):
        body = gzip.compress(body)
    return body


def head(encoding: str | None = None) -> bytes:
    extra = f"content-encoding: {encoding}\r\n" if encoding else ""
    return f"HTTP/1.1 200 OK\r\ncontent-type: application/json\r\n{extra}".encode()


@pytest.fixture(params=[1, 2, 3])
def layers(request):
    return request.param


class peak_memory:
    def __enter__(self):
        tracemalloc.start()
        return self

    def __exit__(self, *_exc):
        self.bytes = tracemalloc.get_traced_memory()[1]
        tracemalloc.stop()


async def post_miner(tmp_path, wallet, port):  # noqa: F811
    v = Env(tmp_path, wallet, []).validator
    async with httpx.AsyncClient() as http:
        v.http, v.miner_timeout_s = http, 5
        return await v._post_miner(Neuron(2, hk(1), "c", "127.0.0.1", port, False, 0.0),
                                   "/probes", b"{}")


async def test_a_miners_compressed_reply_is_refused_unread(tmp_path, wallet, raw_server,  # noqa: F811
                                                            layers):
    port = await raw_server(head(", ".join(["gzip"] * layers)), bomb(layers))
    with peak_memory() as peak, pytest.raises(vmod.MinerError, match="compressed"):
        await post_miner(tmp_path, wallet, port)
    assert peak.bytes < PEAK


@pytest.mark.parametrize("encoding", ["gzip", "deflate", "br", "identity, gzip", "x"])
async def test_a_miner_may_not_compress_at_all(tmp_path, wallet, raw_server, encoding):  # noqa: F811
    port = await raw_server(head(encoding), b'{"probes": []}')
    with pytest.raises(vmod.MinerError, match="compressed"):
        await post_miner(tmp_path, wallet, port)


@pytest.mark.parametrize("encoding", [None, "identity"])
async def test_a_plain_miner_reply_is_read(tmp_path, wallet, raw_server, encoding):  # noqa: F811
    port = await raw_server(head(encoding), b'{"probes": []}')
    assert await post_miner(tmp_path, wallet, port) == {"probes": []}
    assert b"accept-encoding: identity" in raw_server.requests[0].lower()


async def test_a_large_plain_miner_reply_is_refused(tmp_path, wallet, raw_server):  # noqa: F811
    port = await raw_server(head(), b"[" + b" " * 2**20 + b"]")
    with pytest.raises(vmod.MinerError, match="larger than 65536 bytes"):
        await post_miner(tmp_path, wallet, port)


async def test_verify_does_not_inflate_a_document(raw_server, layers):
    port = await raw_server(head(", ".join(["gzip"] * layers)), bomb(layers))
    async with httpx.AsyncClient() as http:
        with peak_memory() as peak:
            status, doc, note = await cli._fetch_json(http, f"http://127.0.0.1:{port}/r.json")
    assert (status, doc) == (200, None) and note
    assert peak.bytes < PEAK


async def test_verify_still_reads_a_gzipped_document(raw_server):
    """A mirror or CDN may ignore Accept-Encoding: one bounded gzip layer is fine."""
    port = await raw_server(head("gzip"), gzip.compress(b'{"ok": 1}'))
    async with httpx.AsyncClient() as http:
        assert await cli._fetch_json(http, f"http://127.0.0.1:{port}/r.json") == (
            200, {"ok": 1}, "")


async def test_a_providers_reply_is_not_inflated(raw_server, layers, monkeypatch):
    port = await raw_server(head(", ".join(["gzip"] * layers)), bomb(layers))
    monkeypatch.setattr(orr, "BASE_URL", f"http://127.0.0.1:{port}")
    for call in (lambda: orr.chat("p", "m", MESSAGES, max_tokens=1, api_key="k"),
                 lambda: orr.fetch_registry("m")):
        with peak_memory() as peak, pytest.raises(EndpointUnavailable):
            await call()
        assert peak.bytes < PEAK


@pytest.mark.parametrize("encoding", [None, "gzip"])
async def test_a_normal_provider_reply_is_read(raw_server, monkeypatch, encoding):
    body = json.dumps({"choices": [{"message": {"content": "hé"}}]}).encode()
    port = await raw_server(head(encoding), gzip.compress(body) if encoding else body)
    monkeypatch.setattr(orr, "BASE_URL", f"http://127.0.0.1:{port}")
    res = await orr.chat("p", "m", MESSAGES, max_tokens=1, api_key="k")
    assert res.text == "hé"
    assert b"accept-encoding: identity" in raw_server.requests[0].lower()


async def test_the_public_index_is_not_inflated(raw_server, layers):
    port = await raw_server(head(", ".join(["gzip"] * layers)), bomb(layers))
    store, _reads = reading(404)
    store._base = f"http://127.0.0.1:{port}"
    async with httpx.AsyncClient() as http:
        store._http = http
        with peak_memory() as peak:
            assert await store._read_index()  # a reason: it is unreadable
    assert peak.bytes < PEAK


async def test_the_copier_does_not_inflate_its_source(raw_server, layers):
    port = await raw_server(head(", ".join(["gzip"] * layers)), bomb(layers))
    async with httpx.AsyncClient() as http:
        with peak_memory() as peak, pytest.raises(Exception, match=r"compressed|larger"):
            await Copier(f"http://127.0.0.1:{port}")._get_json(http, "index.json")
    assert peak.bytes < PEAK


async def test_a_compressed_reply_costs_only_its_sender(tmp_path, wallet):  # noqa: F811
    payload = bomb(1)

    class Bomber(FakeMiner):
        async def handle(self, req, events):
            async def body():
                yield payload
            return httpx.Response(200, headers={"content-encoding": "gzip"}, content=body())

    env = Env(tmp_path, wallet, [FakeMiner(hk(1), "oracle"), Bomber(hk(2))])
    with peak_memory() as peak:
        out = await env.validator.run_round()
    assert out.status == "revealed" and out.scores[hk(1)] > 0.5 and out.scores[hk(2)] == 0
    assert peak.bytes < INFLATED
