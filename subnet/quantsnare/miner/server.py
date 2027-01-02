"""Miner HTTP app: POST /probes and POST /responses behind btauth/1, a body cap per path and a
validator-permit check. Order per request: path and declared size -> auth headers and permit (cheap,
unproven) -> raw body, capped and timed -> signature -> permit -> parse -> handler. So a stranger's
body is never buffered, and a caller that copies a validator's headers holds at most one capped body
for BODY_TIMEOUT_S."""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable, Mapping
from typing import Protocol

import uvicorn
from bittensor import timelock
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, StrictInt, ValidationError
from starlette.datastructures import Headers

from .. import auth
from ..protocol import EndpointResponses, ProbeSuite, Verdicts, encode_verdicts
from ..sealing import seal

log = logging.getLogger("quantsnare.miner")

# What each request needs. /probes is two integers. /responses is at most 20 endpoints x 8 probes x
# 64 tokens; real rounds measure up to 109 bytes a token, so 1.1 MB (the reference sends ~0.45 MB).
BODY_CAPS = {"/probes": 4096, "/responses": 1536 * 1024}
BODY_TIMEOUT_S = 10.0  # to receive a whole body; the validator gives up on a request after 10 s too
# Open connections per miner. Past it uvicorn answers 503. Validators are at most a few dozen.
MAX_CONNECTIONS = 256


class MinerStrategy(Protocol):
    def probes(self, round_id: int) -> ProbeSuite: ...

    async def verdicts(self, responses: EndpointResponses) -> Verdicts: ...


class ProbesRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    round_id: StrictInt
    reveal_round: StrictInt


class BodyCapMiddleware:
    """Pure ASGI. Only POSTs to the paths in `caps` get a body buffer, and only after `gate` (which
    raises AuthError) has seen the headers. Counts streamed bytes and answers 413 the moment the cap
    is passed, so the app (and any parser) never sees an oversize body. Works with or without
    Content-Length. A body that takes longer than BODY_TIMEOUT_S gets 408."""

    def __init__(self, app, caps: Mapping[str, int] = BODY_CAPS,
                 gate: Callable[[Headers], Awaitable[None]] | None = None):
        self.app = app
        self.caps = caps
        self.gate = gate

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        max_bytes = self.caps.get(scope["path"])
        if max_bytes is None:
            return await self._reject(send, 404, "not found")
        if scope.get("method", "POST") != "POST":
            return await self._reject(send, 405, "method not allowed")
        for name, value in scope.get("headers", []):
            if name == b"content-length":
                try:
                    declared = int(value)
                except ValueError:
                    return await self._reject(send, 400, "bad request")
                if declared < 0:
                    return await self._reject(send, 400, "bad request")
                if declared > max_bytes:
                    return await self._reject(send, 413, "payload too large")
        if self.gate is not None:
            try:
                await self.gate(Headers(scope=scope))
            except auth.AuthError as exc:
                return await self._reject(send, exc.status, _auth_text(exc))
        chunks: list[bytes] = []
        total = 0
        try:
            async with asyncio.timeout(BODY_TIMEOUT_S):
                while True:
                    msg = await receive()
                    if msg["type"] == "http.disconnect":
                        return
                    chunk = msg.get("body", b"")
                    total += len(chunk)
                    if total > max_bytes:
                        return await self._reject(send, 413, "payload too large")
                    chunks.append(chunk)
                    if not msg.get("more_body", False):
                        break
        except TimeoutError:
            return await self._reject(send, 408, "request timeout")
        replayed = False

        async def replay():
            nonlocal replayed
            if not replayed:
                replayed = True
                return {"type": "http.request", "body": b"".join(chunks), "more_body": False}
            return await receive()

        await self.app(scope, replay, send)

    @staticmethod
    async def _reject(send, status: int, text: str):
        body = f'{{"error":"{text}"}}'.encode()
        await send(
            {
                "type": "http.response.start",
                "status": status,
                "headers": [
                    (b"content-type", b"application/json"),
                    (b"content-length", str(len(body)).encode()),
                    (b"connection", b"close"),
                ],
            }
        )
        await send({"type": "http.response.body", "body": body})


def _auth_text(exc: auth.AuthError) -> str:
    return "unauthorized" if exc.status == 401 else "forbidden"


class PermitCheck(Protocol):
    """Who may call this miner. `allowed` is a cheap cache read; `refresh` must never block
    requests for long (it is awaited before every authentication)."""

    def allowed(self, hotkey: str) -> bool: ...

    async def refresh(self) -> None: ...


class StaticPermitCheck:
    """Fixed hotkey set (tests, single-validator setups)."""

    def __init__(self, hotkeys):
        self._hotkeys = frozenset(hotkeys)

    def allowed(self, hotkey: str) -> bool:
        return hotkey in self._hotkeys

    async def refresh(self) -> None:
        return None


class MetagraphPermitCheck:
    """True iff the hotkey is a cached neuron with validator_permit and stake >= min_stake.

    With a cache, `refresh()` returns at once: stale caches are refreshed by a single-flight
    background task bounded by `timeout_s`. Failure, timeout or an empty neuron list keeps the
    last good cache. With no cache yet, `refresh()` awaits one bounded fetch (at most
    `timeout_s`), then `allowed` fails closed; failed first fetches are retried at most every
    `retry_s`.
    """

    def __init__(
        self,
        chain,
        netuid: int,
        min_stake: float,
        ttl_s: float = 60.0,
        *,
        timeout_s: float = 5.0,
        retry_s: float = 5.0,
        clock=time.monotonic,
    ):
        self._chain = chain
        self._netuid = netuid
        self._min_stake = min_stake
        self._ttl = ttl_s
        self._timeout = timeout_s
        self._retry = retry_s
        self._clock = clock
        self._allowed: frozenset[str] | None = None
        self._last_attempt: float | None = None
        self._task: asyncio.Task | None = None

    def allowed(self, hotkey: str) -> bool:
        return self._allowed is not None and hotkey in self._allowed

    async def refresh(self) -> None:
        if self._task is not None and not self._task.done():
            if self._allowed is None:
                await asyncio.shield(self._task)
            return
        now = self._clock()
        wait = self._ttl if self._allowed is not None else self._retry
        if self._last_attempt is not None and now - self._last_attempt < wait:
            return
        self._last_attempt = now
        self._task = asyncio.create_task(self._fetch())
        if self._allowed is None:
            await asyncio.shield(self._task)

    async def settle(self) -> None:
        """Wait for any in-flight fetch (tests, shutdown)."""
        if self._task is not None:
            await asyncio.shield(self._task)

    async def _fetch(self) -> None:
        try:
            neurons = await asyncio.wait_for(self._chain.miners(self._netuid), self._timeout)
            if not neurons:
                raise ValueError("empty neuron list")
        except Exception:
            log.warning("metagraph refresh failed; keeping last good cache", exc_info=True)
            return
        self._allowed = frozenset(
            n.hotkey for n in neurons if n.validator_permit and n.stake >= self._min_stake
        )


def _err(status: int, text: str) -> JSONResponse:
    return JSONResponse({"error": text}, status_code=status)


def make_miner_app(
    strategy: MinerStrategy,
    self_ss58: str,
    permit: PermitCheck,
    nonce_store: auth.NonceStore,
) -> FastAPI:
    store = auth.PermitGatedNonceStore(nonce_store, permit.allowed)
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)

    async def gate(headers: Headers) -> None:
        sender = auth.check_headers(headers, self_ss58)
        await permit.refresh()
        if not permit.allowed(sender):
            raise auth.NotPermitted("NotPermitted")

    app.add_middleware(BodyCapMiddleware, gate=gate)

    async def authenticate(request: Request, body: bytes) -> None:
        raw = request.scope.get("raw_path")
        path = raw.decode("latin-1") if raw else request.scope["path"]
        qs = request.scope.get("query_string", b"")
        if qs:
            path += "?" + qs.decode("latin-1")
        await permit.refresh()  # bounded; before verify so the gated store sees a fresh view
        # Sync SDK verify + SQLite run in a worker thread so they never block the event loop.
        await asyncio.to_thread(
            auth.verify_request, request.headers, body, request.method, path, self_ss58, store
        )

    @app.exception_handler(auth.AuthError)
    async def _auth_error(_request: Request, exc: auth.AuthError):
        return _err(exc.status, _auth_text(exc))

    @app.post("/probes")
    async def probes(request: Request):
        body = await request.body()
        await authenticate(request, body)
        try:
            req = ProbesRequest.model_validate_json(body)
        except ValidationError:
            return _err(422, "invalid request")
        try:
            suite = strategy.probes(req.round_id).model_dump()
        except Exception:
            log.exception("strategy.probes failed")
            return _err(500, "internal error")
        log.info("round %d: probe suite sent (%d probes)", req.round_id, len(suite["probes"]))
        return JSONResponse(suite)

    @app.post("/responses")
    async def responses(request: Request):
        body = await request.body()
        await authenticate(request, body)
        try:
            resp = EndpointResponses.model_validate_json(body)
        except ValidationError:
            return _err(422, "invalid request")
        if resp.reveal_round <= timelock.current_round():
            return _err(422, "invalid request")
        try:
            verdicts = await strategy.verdicts(resp)
            sealed = await asyncio.to_thread(seal, encode_verdicts(verdicts), resp.reveal_round)
        except Exception:
            log.exception("verdict computation or sealing failed")
            return _err(500, "internal error")
        log.info("round %d: sealed verdicts sent (%d endpoints)", resp.round_id, len(verdicts.p))
        return {"sealed": sealed}

    return app


def server_config(app, port: int) -> uvicorn.Config:
    """uvicorn for one miner. It has no timeout for request headers, so someone who holds
    MAX_CONNECTIONS connections open can still keep others out; only a proxy or firewall stops that."""
    return uvicorn.Config(app, host="0.0.0.0", port=port, log_level="warning",
                          limit_concurrency=MAX_CONNECTIONS)
