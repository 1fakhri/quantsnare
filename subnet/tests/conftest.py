"""Shared fixtures."""

import asyncio
import os
import sys
from pathlib import Path

import httpx
import pytest

QUICKNET_INFO = (
    "https://api.drand.sh/52db9ba70e0cc0f6eaf7803dd07447a1f5477735fd3f661792ba94600c84e971/info"
)

# ---- tests never write to the real withheld pack or wallets (validator state, hotkeys) ------
# The dev container mounts both read-write from the host, and the live validator uses them. Only
# tests marked `integration` may write there (local-chain wallets). Child processes are not covered:
# a test that starts one must give it paths under tmp_path.

_APP = Path(__file__).resolve().parents[2]
LIVE_PATHS = (_APP / "subnet" / "quantsnare" / "_withheld", Path.home() / ".bittensor" / "wallets",
              _APP / ".wallets")
blocked_writes: list[str] = []
_guard = {"on": True}
_WRITE_FLAGS = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND
_WRITE_EVENTS = {"os.remove": 1, "os.rename": 2, "os.mkdir": 1, "os.rmdir": 1, "os.truncate": 1,
                 "os.link": 2, "os.symlink": 2, "os.chmod": 1, "shutil.rmtree": 1,
                 "sqlite3.connect": 1}  # event -> how many of its first arguments are paths


def _refuse_live_writes(event, args):
    if not _guard["on"]:
        return
    if event == "open":
        paths = args[:1] if isinstance(args[2], int) and args[2] & _WRITE_FLAGS else ()
    else:
        paths = args[:_WRITE_EVENTS.get(event, 0)]
    for path in paths:
        if not isinstance(path, (str, bytes, os.PathLike)):
            continue  # a file descriptor
        real = Path(os.path.realpath(os.fsdecode(path)))
        if any(real == p or p in real.parents for p in LIVE_PATHS):
            if "__pycache__" not in real.parts:  # importing the pack: Python skips its cache quietly
                blocked_writes.append(f"{event} {real}")
            raise PermissionError(f"a test may not write to {real}")


sys.addaudithook(_refuse_live_writes)


@pytest.hookimpl(tryfirst=True)
def pytest_runtest_setup(item):
    _guard["on"] = item.get_closest_marker("integration") is None


@pytest.fixture(autouse=True)
def no_blocked_writes():
    """Also fails a test whose code swallowed the PermissionError."""
    yield
    tried, blocked_writes[:] = list(blocked_writes), []
    assert not tried, f"tried to write to live files: {tried}"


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
