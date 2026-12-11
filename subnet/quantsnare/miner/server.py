"""Miner HTTP app: POST /probes and POST /responses behind btauth/1, a 256 KB body cap and a
validator-permit check. Order per request: cap -> raw body -> auth -> permit -> parse -> handler."""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Callable, Protocol

from bittensor import timelock
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, StrictInt, ValidationError

from .. import auth
from ..protocol import EndpointResponses, ProbeSuite, Verdicts, encode_verdicts
from ..sealing import seal

log = logging.getLogger("quantsnare.miner")

MAX_BODY_BYTES = 256 * 1024


class MinerStrategy(Protocol):
    def probes(self, round_id: int) -> ProbeSuite: ...

    async def verdicts(self, responses: EndpointResponses) -> Verdicts: ...


class ProbesRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    round_id: StrictInt
    reveal_round: StrictInt


class BodyCapMiddleware:
    """Pure ASGI. Counts streamed bytes and answers 413 the moment the cap is passed, so the
    app (and any parser) never sees an oversize body. Works with or without Content-Length."""

    def __init__(self, app, max_bytes: int = MAX_BODY_BYTES):
        self.app = app
        self.max_bytes = max_bytes

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        for name, value in scope.get("headers", []):
            if name == b"content-length":
                try:
                    declared = int(value)
                except ValueError:
                    return await self._reject(send, 400, "bad request")
                if declared < 0:
                    return await self._reject(send, 400, "bad request")
                if declared > self.max_bytes:
                    return await self._reject(send, 413, "payload too large")
        chunks: list[bytes] = []
        total = 0
        while True:
            msg = await receive()
            if msg["type"] == "http.disconnect":
                return
            chunk = msg.get("body", b"")
            total += len(chunk)
            if total > self.max_bytes:
                return await self._reject(send, 413, "payload too large")
            chunks.append(chunk)
            if not msg.get("more_body", False):
                break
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
        body = ('{"error":"%s"}' % text).encode()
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


class MetagraphPermitCheck:
    """`(hotkey) -> bool`: True iff the hotkey is a cached neuron with validator_permit and
    stake >= min_stake. The call itself only reads the cache; `await ensure_fresh()` refreshes it
    (at most once per `ttl_s`, failed attempts included). A failed refresh keeps the last good
    cache; with no cache every hotkey is refused (fail closed)."""

    def __init__(
        self, chain, netuid: int, min_stake: float, ttl_s: float = 60.0, clock=time.monotonic
    ):
        self._chain = chain
        self._netuid = netuid
        self._min_stake = min_stake
        self._ttl = ttl_s
        self._clock = clock
        self._allowed: frozenset[str] | None = None
        self._last_attempt: float | None = None
        self._lock = asyncio.Lock()

    def __call__(self, hotkey: str) -> bool:
        return self._allowed is not None and hotkey in self._allowed

    async def ensure_fresh(self) -> None:
        async with self._lock:
            now = self._clock()
            if self._last_attempt is not None and now - self._last_attempt < self._ttl:
                return
            self._last_attempt = now
            try:
                neurons = await self._chain.miners(self._netuid)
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
    permit_check: Callable[[str], bool],
    *,
    nonce_store: auth.NonceStore | None = None,
) -> FastAPI:
    store = nonce_store if nonce_store is not None else auth.SqliteNonceStore(":memory:")
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    app.add_middleware(BodyCapMiddleware, max_bytes=MAX_BODY_BYTES)

    async def authenticate(request: Request, body: bytes) -> None:
        raw = request.scope.get("raw_path")
        path = raw.decode("latin-1") if raw else request.scope["path"]
        qs = request.scope.get("query_string", b"")
        if qs:
            path += "?" + qs.decode("latin-1")
        caller = auth.verify_request(request.headers, body, request.method, path, self_ss58, store)
        refresh = getattr(permit_check, "ensure_fresh", None)
        if refresh is not None:
            await refresh()
        if not permit_check(caller.hotkey_ss58):
            raise auth.NotPermitted("NotPermitted")

    @app.exception_handler(auth.AuthError)
    async def _auth_error(_request: Request, exc: auth.AuthError):
        return _err(exc.status, "unauthorized" if exc.status == 401 else "forbidden")

    @app.post("/probes")
    async def probes(request: Request):
        body = await request.body()
        await authenticate(request, body)
        try:
            req = ProbesRequest.model_validate_json(body)
        except ValidationError:
            return _err(422, "invalid request")
        try:
            return JSONResponse(strategy.probes(req.round_id).model_dump())
        except Exception:
            log.exception("strategy.probes failed")
            return _err(500, "internal error")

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
        return {"sealed": sealed}

    return app
