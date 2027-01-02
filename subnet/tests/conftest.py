"""Shared fixtures."""

import asyncio

import httpx
import pytest

QUICKNET_INFO = (
    "https://api.drand.sh/52db9ba70e0cc0f6eaf7803dd07447a1f5477735fd3f661792ba94600c84e971/info"
)


@pytest.fixture(scope="session")
def drand():
    """Skips (loudly) when the drand quicknet is unreachable; never passes silently."""
    try:
        httpx.get(QUICKNET_INFO, timeout=10).raise_for_status()
    except httpx.HTTPError as exc:  # network down, DNS, 5xx
        pytest.skip(f"drand quicknet unreachable ({type(exc).__name__}); cannot test decrypt")


@pytest.fixture(autouse=True)
def mock_bodies_arrive_unread(monkeypatch):
    """httpx.Response(content=...) is already read (and decompressed) when a MockTransport returns
    it; a reply from a socket is not. Hand it over unread, so aiter_raw works as in production."""
    answer = httpx.MockTransport.handle_async_request

    async def unread(self, request):
        r = await answer(self, request)
        return httpx.Response(r.status_code, headers=r.headers, stream=r.stream,
                              extensions=r.extensions)

    monkeypatch.setattr(httpx.MockTransport, "handle_async_request", unread)


@pytest.fixture
async def raw_server():
    """`await raw_server(head, body)` -> port of a loopback server that answers every request with
    those exact bytes, then closes. `raw_server.requests` holds the request heads it received."""
    servers, requests = [], []

    async def serve(head: bytes, body: bytes = b"") -> int:
        async def handle(reader, writer):
            try:
                request = await reader.readuntil(b"\r\n\r\n")
                requests.append(request)
                writer.write(head + b"content-length: %d\r\n\r\n" % len(body) + body)
                await writer.drain()
            except (ConnectionError, asyncio.IncompleteReadError):
                pass
            finally:
                writer.close()

        server = await asyncio.start_server(handle, "127.0.0.1", 0)
        servers.append(server)
        return server.sockets[0].getsockname()[1]

    serve.requests = requests
    yield serve
    for server in servers:
        server.close()
