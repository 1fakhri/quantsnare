"""Reading bytes and text that somebody else controls: miners, providers, document mirrors."""

from __future__ import annotations

import zlib
from http.cookiejar import CookieJar, DefaultCookiePolicy

import httpx

# Sent with every such request: a server that honours it replies uncompressed.
NO_COMPRESSION = {"accept-encoding": "identity"}


# One request at a time to each of a subnet's 256 uids, plus the store's own.
MAX_CONNECTIONS = 300


def miner_client() -> httpx.AsyncClient:
    """The client for requests to miners. Two httpx defaults are wrong for that:
    - it keeps every cookie any reply sets and copies the whole jar into each new request, so a
      miner's cookies would pile up for the life of the process: this jar accepts none;
    - it opens at most 100 connections, so stalling miners would keep the others waiting."""
    return httpx.AsyncClient(
        cookies=no_cookies(),
        limits=httpx.Limits(max_connections=MAX_CONNECTIONS, max_keepalive_connections=20))


def no_cookies() -> CookieJar:
    """A jar that accepts no cookie from anyone."""
    return CookieJar(DefaultCookiePolicy(allowed_domains=[]))


class BodyRefused(Exception):
    """The reply is compressed in a way we don't accept, or larger than the limit."""


async def read_body(resp: httpx.Response, limit: int, *, allow_gzip: bool = False) -> bytes:
    """The body of a streamed response, at most `limit` bytes.

    httpx's own readers (aiter_bytes, .content, .json) decompress a whole network chunk before the
    caller sees any of it, with no output limit. So this counts the bytes on the wire and refuses
    every Content-Encoding. `allow_gzip` (fixed hosts and document mirrors, never a miner) accepts
    one gzip layer, inflated no further than `limit`."""
    coding = resp.headers.get("content-encoding", "").strip().lower()
    gzipped = allow_gzip and coding == "gzip"
    if coding not in ("", "identity") and not gzipped:
        raise BodyRefused("compressed reply")
    too_big = f"larger than {limit} bytes"
    buf = bytearray()
    async for chunk in resp.aiter_raw():
        buf += chunk
        if len(buf) > limit:
            raise BodyRefused(too_big)
    if not gzipped:
        return bytes(buf)
    try:
        body = zlib.decompressobj(wbits=31).decompress(buf, limit + 1)
    except zlib.error:
        raise BodyRefused("bad gzip") from None
    if len(body) > limit:
        raise BodyRefused(too_big)
    return body


def printable(text: object, limit: int = 160) -> str:
    """`text` cut to `limit` characters, for a log line or a terminal: newlines, control characters
    and everything outside ASCII come out as escapes, so it can't forge a line or move the cursor."""
    return str(text)[:limit].encode("unicode_escape").decode("ascii")


def brief(exc: BaseException) -> str:
    """One safe log line for an exception whose message may quote untrusted data. Never raises."""
    try:
        return f"{type(exc).__name__}: {printable(exc)}"
    except Exception:  # the message itself can't be rendered
        return type(exc).__name__
