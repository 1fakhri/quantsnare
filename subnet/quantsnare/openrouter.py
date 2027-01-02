"""Pinned single-provider OpenRouter client, endpoint registry and cost accounting.

This is the only path the validator uses to reach a provider. Every request is pinned to one
provider (`allow_fallbacks: false`) so a silent re-route can never hide a mutation.
"""

from __future__ import annotations

import asyncio
import json
import math

import httpx

from quantsnare.types import ChatResult, ProviderInfo
from quantsnare.untrusted import NO_COMPRESSION, BodyRefused, no_cookies, read_body

BASE_URL = "https://openrouter.ai/api/v1"
REFERENCE_PROVIDER = "Cerebras"
MAX_TOKENS_CAP = 64
TIMEOUT_S = 30.0
REQUEST_DEADLINE_S = 30.0  # total wall-clock cap per HTTP attempt
MAX_RETRY_AFTER_S = 10.0
MAX_REPLY_BYTES = 2_000_000  # a 64-token reply with its top-5 logprobs is under 100 KB

# Fields the caller's `extra` may never override.
_PROTECTED = frozenset(
    {
        "provider",
        "logprobs",
        "top_logprobs",
        "reasoning",
        "model",
        "max_tokens",
        "messages",
        "temperature",
        "top_p",
    }
)

# (model, slug) -> (price_in, price_out), filled by fetch_registry, used for cost fallback.
_PRICES: dict[tuple[str, str], tuple[float, float]] = {}

# Tests inject an httpx.MockTransport here.
_transport: httpx.AsyncBaseTransport | None = None


class OpenRouterError(RuntimeError):
    pass


class CreditExhausted(OpenRouterError):
    """HTTP 402: the account is out of credit. Never retried."""


class RateLimited(OpenRouterError):
    """HTTP 429, after one retry unless the caller asked for none. Never billed. `retry_after`: the seconds
    the reply asked for, if it did."""

    retry_after: float | None = None


class EndpointUnavailable(OpenRouterError):
    """5xx, timeout, or the pinned provider refused (no fallback allowed)."""


class NotConnected(EndpointUnavailable):
    """No connection to OpenRouter came about, so nothing of this call was sent or can be billed."""


class PromptRejected(EndpointUnavailable):
    """The provider answered, and refused this request's content: says nothing about its health."""


def _prompt_rejected(code: object, err: object) -> bool:
    """Whether an error code blames the request: 400, 413, 422, or a 403 from moderation (a 403
    without moderation metadata is about the key or the account)."""
    if code == 403:
        meta = err.get("metadata") if isinstance(err, dict) else None
        return isinstance(meta, dict) and bool(meta.keys() & {"reasons", "flagged_input"})
    return code in (400, 413, 422)


def _error_of(raw: bytes) -> object:
    """The `error` member of an error reply, or None."""
    try:
        data = json.loads(raw)
    except (ValueError, RecursionError):
        return None
    return data.get("error") if isinstance(data, dict) else None


def _retry_after(resp: httpx.Response) -> float | None:
    """Retry-After in seconds; None when absent, a date, or nonsense."""
    try:
        seconds = float(resp.headers["Retry-After"])
    except (KeyError, ValueError):
        return None
    return seconds if math.isfinite(seconds) and seconds >= 0 else None


def _headers(api_key: str) -> dict[str, str]:
    if not api_key:
        raise OpenRouterError("api_key is empty")
    return {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}


def _client() -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=_transport, timeout=TIMEOUT_S, headers=NO_COMPRESSION,
                             cookies=no_cookies())


async def _send(client: httpx.AsyncClient, method: str, url: str,
                **kw) -> tuple[httpx.Response, bytes]:
    """(response, body of at most MAX_REPLY_BYTES); EndpointUnavailable for a body we refuse. An
    error status keeps its meaning whatever its body."""
    async with client.stream(method, url, **kw) as resp:
        try:
            return resp, await read_body(resp, MAX_REPLY_BYTES, allow_gzip=True)
        except BodyRefused as exc:
            if resp.status_code != 200:
                return resp, b""
            raise EndpointUnavailable(str(exc)) from exc


async def fetch_registry(model: str) -> list[ProviderInfo]:
    """GET /models/{model}/endpoints (public) -> one ProviderInfo per serving endpoint."""
    try:
        async with _client() as client:
            resp, raw = await _send(client, "GET", f"{BASE_URL}/models/{model}/endpoints")
    except httpx.HTTPError as exc:
        raise EndpointUnavailable(f"registry fetch failed: {type(exc).__name__}") from exc
    if resp.status_code != 200:
        raise EndpointUnavailable(f"registry fetch returned HTTP {resp.status_code}")
    out: list[ProviderInfo] = []
    for ep in json.loads(raw)["data"]["endpoints"]:
        pricing = ep.get("pricing") or {}
        info = ProviderInfo(
            slug=ep["tag"],  # endpoint tag, e.g. cerebras/fp16: what provider.order takes
            name=ep["provider_name"],
            declared_quant=ep.get("quantization") or "unknown",
            is_reference=ep["provider_name"] == REFERENCE_PROVIDER,
            supports_logprobs="logprobs" in (ep.get("supported_parameters") or []),
            price_in=float(pricing.get("prompt") or 0),
            price_out=float(pricing.get("completion") or 0),
        )
        _PRICES[(model, info.slug)] = (info.price_in, info.price_out)
        out.append(info)
    return out


def _build_body(
    provider_slug: str,
    model: str,
    messages: list[dict],
    max_tokens: int,
    temperature: float,
    top_p: float | None,
    extra: dict | None,
) -> dict:
    if max_tokens > MAX_TOKENS_CAP:
        raise ValueError(f"max_tokens {max_tokens} exceeds the cap of {MAX_TOKENS_CAP}")
    if extra:
        clash = _PROTECTED & extra.keys()
        if clash:
            raise ValueError(f"extra may not override {sorted(clash)}")
    body: dict = {
        "model": model,
        "messages": [{"role": m["role"], "content": m["content"]} for m in messages],
        "max_tokens": max_tokens,
        "temperature": temperature,
        "provider": {"order": [provider_slug], "allow_fallbacks": False},
        "logprobs": True,
        "top_logprobs": 5,
        "reasoning": {"enabled": False},
    }
    if top_p is not None:
        body["top_p"] = top_p
    if extra:
        body.update(extra)
    return body


def _parse_logprobs(choice: dict) -> tuple[list[str], list[list[tuple[str, float]]]]:
    content = ((choice.get("logprobs") or {}).get("content")) or []
    tokens: list[str] = []
    logprobs: list[list[tuple[str, float]]] = []
    for item in content:
        tokens.append(item.get("token", ""))
        top = item.get("top_logprobs") or []
        if top:
            logprobs.append([(t["token"], float(t["logprob"])) for t in top])
        elif "logprob" in item:
            logprobs.append([(item.get("token", ""), float(item["logprob"]))])
        else:
            logprobs.append([])
    return tokens, logprobs


def _parse_result(
    data: dict, model: str, provider_slug: str, prices: tuple[float, float] | None
) -> ChatResult:
    choice = (data.get("choices") or [{}])[0]
    text = (choice.get("message") or {}).get("content") or ""
    tokens, logprobs = _parse_logprobs(choice)
    usage = data.get("usage") or {}
    usage_in = int(usage.get("prompt_tokens") or 0)
    usage_out = int(usage.get("completion_tokens") or 0)
    # Prefer the provider-reported cost; otherwise tokens x registry price.
    if usage.get("cost") is not None:
        cost = float(usage["cost"])
    else:
        p_in, p_out = prices or _PRICES.get((model, provider_slug), (0.0, 0.0))
        cost = usage_in * p_in + usage_out * p_out
    return ChatResult(
        text=text,
        tokens=tokens,
        logprobs=logprobs,
        cost_usd=cost,
        status="ok",
        usage_in=usage_in,
        usage_out=usage_out,
    )


async def chat(
    provider_slug: str,
    model: str,
    messages: list[dict],
    *,
    max_tokens: int,
    temperature: float = 0,
    top_p: float | None = None,
    extra: dict | None = None,
    api_key: str,
    prices: tuple[float, float] | None = None,
    retry: bool = True,
) -> ChatResult:
    """One pinned chat completion. Raises CreditExhausted, RateLimited or EndpointUnavailable. A 429 is
    tried once more after Retry-After (at most MAX_RETRY_AFTER_S), or not at all with `retry` False."""
    body = _build_body(provider_slug, model, messages, max_tokens, temperature, top_p, extra)
    headers = _headers(api_key)
    retried = False
    async with _client() as client:
        while True:
            try:
                async with asyncio.timeout(REQUEST_DEADLINE_S):
                    resp, raw = await _send(
                        client, "POST", f"{BASE_URL}/chat/completions", json=body, headers=headers
                    )
            except (httpx.ConnectError, httpx.ConnectTimeout) as exc:
                # After a 429 the first try did reach OpenRouter, so that is no NotConnected.
                kind = EndpointUnavailable if retried else NotConnected
                raise kind(f"no connection: {type(exc).__name__}") from exc
            except (TimeoutError, httpx.TimeoutException) as exc:
                raise EndpointUnavailable("timeout") from exc
            except httpx.HTTPError as exc:
                raise EndpointUnavailable(f"transport error: {type(exc).__name__}") from exc
            code = resp.status_code
            data: dict = {}
            if code == 200:
                try:
                    data = json.loads(raw)
                except ValueError as exc:
                    raise EndpointUnavailable("non-JSON response") from exc
                if not isinstance(data, dict):
                    raise EndpointUnavailable("malformed response: not a JSON object")
                err = data.get("error")
                if err:
                    # OpenRouter can report 402/429 inside a 200 body; honour the embedded code.
                    code = err.get("code") if isinstance(err, dict) else None
                    if code not in (402, 429):
                        kind = PromptRejected if _prompt_rejected(code, err) else EndpointUnavailable
                        raise kind(f"provider error: {str(err)[:300]}")
            if code == 402:
                raise CreditExhausted("OpenRouter credit exhausted (402)")
            if code == 429:
                delay = _retry_after(resp)
                if retried or not retry:
                    limited = RateLimited("rate limited (429)" + " after one retry" * retried)
                    limited.retry_after = delay
                    raise limited
                retried = True
                await asyncio.sleep(min(1.0 if delay is None else delay, MAX_RETRY_AFTER_S))
                continue
            if code != 200:
                text = raw[:1200].decode("utf-8", "replace")[:300]
                kind = (PromptRejected if _prompt_rejected(code, _error_of(raw))
                        else EndpointUnavailable)
                raise kind(f"HTTP {code}: {text}")
            try:
                return _parse_result(data, model, provider_slug, prices)
            except (ValueError, TypeError, AttributeError, IndexError) as exc:
                # sent and answered: never the pre-send ValueError of body validation
                raise EndpointUnavailable(f"malformed response: {type(exc).__name__}") from exc
