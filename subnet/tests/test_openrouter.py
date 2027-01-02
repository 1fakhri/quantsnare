import json
from pathlib import Path

import httpx
import pytest

from quantsnare import openrouter as orr
from quantsnare.openrouter import (
    CreditExhausted,
    EndpointUnavailable,
    RateLimited,
    fetch_registry,
)
from quantsnare.openrouter import chat as _chat

FIX = Path(__file__).parent / "fixtures" / "openrouter_endpoints_qwen3.8-27b.json"
MODEL = "qwen/qwen3.8-27b"
MSGS = [{"role": "user", "content": "hi"}]


async def chat(*args, **kw):
    return await _chat(*args, api_key="test-key", **kw)


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setattr(orr, "_PRICES", {})
    yield
    monkeypatch.setattr(orr, "_transport", None)


def use(monkeypatch, handler):
    monkeypatch.setattr(orr, "_transport", httpx.MockTransport(handler))


def ok_response(usage=None, logprobs=True):
    choice = {"message": {"content": "hello"}}
    if logprobs:
        choice["logprobs"] = {
            "content": [
                {
                    "token": "hello",
                    "logprob": -0.1,
                    "top_logprobs": [
                        {"token": "hello", "logprob": -0.1},
                        {"token": "hi", "logprob": -2.0},
                    ],
                }
            ]
        }
    return httpx.Response(
        200, json={"choices": [choice], "usage": usage or {"prompt_tokens": 10, "completion_tokens": 4}}
    )


async def test_request_is_pinned(monkeypatch):
    seen = {}

    def handler(req):
        seen["body"] = json.loads(req.content)
        seen["auth"] = req.headers["authorization"]
        return ok_response()

    use(monkeypatch, handler)
    res = await chat("cerebras/fp16", MODEL, MSGS, max_tokens=16)
    b = seen["body"]
    assert b["provider"] == {"order": ["cerebras/fp16"], "allow_fallbacks": False}
    assert b["logprobs"] is True and b["top_logprobs"] == 5
    assert b["reasoning"] == {"enabled": False}
    assert b["max_tokens"] <= 64 and b["temperature"] == 0 and b["model"] == MODEL
    assert "top_p" not in b
    assert res.text == "hello" and res.tokens == ["hello"]
    assert res.logprobs == [[("hello", -0.1), ("hi", -2.0)]]
    assert res.status == "ok"


async def test_max_tokens_cap_and_protected_extra(monkeypatch):
    use(monkeypatch, lambda r: ok_response())
    with pytest.raises(ValueError):
        await chat("c", MODEL, MSGS, max_tokens=65)
    for key in (
        "provider", "logprobs", "top_logprobs", "reasoning", "model",
        "max_tokens", "messages", "temperature", "top_p",
    ):
        with pytest.raises(ValueError):
            await chat("c", MODEL, MSGS, max_tokens=8, extra={key: 1})


async def test_extra_and_top_p_merged(monkeypatch):
    seen = {}
    use(monkeypatch, lambda r: seen.update(b=json.loads(r.content)) or ok_response())
    await chat("c", MODEL, MSGS, max_tokens=8, top_p=0.5, extra={"seed": 7})
    assert seen["b"]["top_p"] == 0.5 and seen["b"]["seed"] == 7


async def test_402_raises_credit_exhausted_without_retry(monkeypatch):
    calls = []
    use(monkeypatch, lambda r: calls.append(1) or httpx.Response(402, json={"error": "credits"}))
    with pytest.raises(CreditExhausted):
        await chat("c", MODEL, MSGS, max_tokens=8)
    assert len(calls) == 1


async def test_429_retries_once_then_raises(monkeypatch):
    calls = []
    slept = []

    async def fake_sleep(s):
        slept.append(s)

    monkeypatch.setattr(orr.asyncio, "sleep", fake_sleep)
    use(monkeypatch, lambda r: calls.append(1) or httpx.Response(429, headers={"Retry-After": "2"}))
    with pytest.raises(RateLimited):
        await chat("c", MODEL, MSGS, max_tokens=8)
    assert len(calls) == 2 and slept == [2.0]


async def test_429_then_success(monkeypatch):
    n = []

    async def fake_sleep(s):
        pass

    monkeypatch.setattr(orr.asyncio, "sleep", fake_sleep)
    use(monkeypatch, lambda r: httpx.Response(429) if not n.append(1) and len(n) == 1 else ok_response())
    assert (await chat("c", MODEL, MSGS, max_tokens=8)).text == "hello"


async def test_200_with_embedded_402_raises_credit_exhausted(monkeypatch):
    use(monkeypatch, lambda r: httpx.Response(200, json={"error": {"code": 402, "message": "x"}}))
    with pytest.raises(CreditExhausted):
        await chat("c", MODEL, MSGS, max_tokens=8)


async def test_200_with_embedded_429_retries_then_succeeds(monkeypatch):
    n = []

    async def fake_sleep(s):
        pass

    monkeypatch.setattr(orr.asyncio, "sleep", fake_sleep)

    def handler(r):
        n.append(1)
        if len(n) == 1:
            return httpx.Response(200, json={"error": {"code": 429}})
        return ok_response()

    use(monkeypatch, handler)
    assert (await chat("c", MODEL, MSGS, max_tokens=8)).text == "hello"
    assert len(n) == 2


async def test_200_with_embedded_429_twice_raises_rate_limited(monkeypatch):
    async def fake_sleep(s):
        pass

    monkeypatch.setattr(orr.asyncio, "sleep", fake_sleep)
    use(monkeypatch, lambda r: httpx.Response(200, json={"error": {"code": 429}}))
    with pytest.raises(RateLimited):
        await chat("c", MODEL, MSGS, max_tokens=8)


async def test_200_with_other_embedded_error_is_unavailable(monkeypatch):
    use(monkeypatch, lambda r: httpx.Response(200, json={"error": {"code": 502}}))
    with pytest.raises(EndpointUnavailable):
        await chat("c", MODEL, MSGS, max_tokens=8)


@pytest.mark.parametrize("body", [
    {"choices": [{"message": {"content": "x"}}], "usage": {"prompt_tokens": "many"}},
    {"choices": [{"message": {"content": "x"}}], "usage": {"cost": "free"}},
    {"choices": "nope"},
    ["not", "an", "object"],
])
async def test_malformed_200_body_is_unavailable(monkeypatch, body):
    """After sending, a malformed body is EndpointUnavailable, never the ValueError that
    body validation raises before sending (the validator refunds a spend reservation only
    for errors raised before sending)."""
    use(monkeypatch, lambda r: httpx.Response(200, json=body))
    with pytest.raises(EndpointUnavailable):
        await chat("c", MODEL, MSGS, max_tokens=8)


async def test_total_deadline_maps_to_unavailable(monkeypatch):
    import asyncio

    monkeypatch.setattr(orr, "REQUEST_DEADLINE_S", 0.05)

    async def handler(req):
        await asyncio.sleep(5)
        return ok_response()

    use(monkeypatch, handler)
    with pytest.raises(EndpointUnavailable):
        await chat("c", MODEL, MSGS, max_tokens=8)


async def test_api_key_is_required():
    with pytest.raises(TypeError):
        await _chat("c", MODEL, MSGS, max_tokens=8)


async def test_timeout_raises_unavailable(monkeypatch):
    def handler(req):
        raise httpx.ReadTimeout("slow", request=req)

    use(monkeypatch, handler)
    with pytest.raises(EndpointUnavailable):
        await chat("c", MODEL, MSGS, max_tokens=8)


@pytest.mark.parametrize("code", [500, 502, 404, 400])
async def test_http_errors_raise_unavailable(monkeypatch, code):
    use(monkeypatch, lambda r: httpx.Response(code, json={"error": {"message": "no endpoints"}}))
    with pytest.raises(EndpointUnavailable):
        await chat("c", MODEL, MSGS, max_tokens=8)


async def test_missing_logprobs_gives_empty_lists(monkeypatch):
    use(monkeypatch, lambda r: ok_response(logprobs=False))
    res = await chat("c", MODEL, MSGS, max_tokens=8)
    assert res.tokens == [] and res.logprobs == []


async def test_cost_from_usage(monkeypatch):
    use(monkeypatch, lambda r: ok_response({"prompt_tokens": 1000, "completion_tokens": 50}))
    res = await chat("c", MODEL, MSGS, max_tokens=8, prices=(1e-6, 4e-6))
    assert res.usage_in == 1000 and res.usage_out == 50
    assert res.cost_usd == pytest.approx(1000 * 1e-6 + 50 * 4e-6)


async def test_cost_prefers_reported_cost(monkeypatch):
    use(monkeypatch, lambda r: ok_response({"prompt_tokens": 1000, "completion_tokens": 50, "cost": 0.0042}))
    res = await chat("c", MODEL, MSGS, max_tokens=8, prices=(1e-6, 4e-6))
    assert res.cost_usd == 0.0042


async def test_cost_uses_registry_prices(monkeypatch):
    def handler(req):
        if req.url.path.endswith("/endpoints"):
            return httpx.Response(200, json=json.loads(FIX.read_text()))
        return ok_response({"prompt_tokens": 100, "completion_tokens": 10})

    use(monkeypatch, handler)
    reg = {p.slug: p for p in await fetch_registry(MODEL)}
    cb = reg["cerebras/fp16"]
    res = await chat(cb.slug, MODEL, MSGS, max_tokens=8)
    assert res.cost_usd == pytest.approx(100 * cb.price_in + 10 * cb.price_out)
    assert res.cost_usd > 0


async def test_registry_parses_real_fixture(monkeypatch):
    use(monkeypatch, lambda r: httpx.Response(200, json=json.loads(FIX.read_text())))
    reg = await fetch_registry(MODEL)
    assert len(reg) == 23
    by_slug = {p.slug: p for p in reg}
    assert len(by_slug) == 23
    assert by_slug["darkbloom/fp4"].declared_quant == "fp4"
    cb = by_slug["cerebras/fp16"]
    assert cb.declared_quant == "fp16" and cb.name == "Cerebras"
    assert cb.price_in == pytest.approx(9.9e-07) and cb.price_out == pytest.approx(1.49e-06)
    assert [p.slug for p in reg if p.is_reference] == ["cerebras/fp16"]
    pi = [p.slug for p in reg if p.name == "PrimeIntellect"]
    assert sorted(pi) == ["primeintellect/fast", "primeintellect/flex", "primeintellect/fp8"]
    assert by_slug["chutes/fp8"].supports_logprobs is False
    assert sum(not p.supports_logprobs for p in reg) == 5
    assert by_slug["modal"].declared_quant == "unknown"


@pytest.mark.parametrize("exc, never_sent", [
    (httpx.ConnectError("no route"), True), (httpx.ConnectTimeout("slow"), True),
    (httpx.ReadTimeout("slow"), False), (httpx.ReadError("reset"), False),
    (httpx.WriteError("reset"), False), (httpx.WriteTimeout("slow"), False),
    (httpx.PoolTimeout("busy"), False), (httpx.RemoteProtocolError("closed"), False),
], ids=lambda x: type(x).__name__)
async def test_only_a_failed_connection_counts_as_never_sent(monkeypatch, exc, never_sent):
    def handler(_req):
        raise exc

    use(monkeypatch, handler)
    with pytest.raises(EndpointUnavailable) as err:
        await chat("c", MODEL, MSGS, max_tokens=8)
    assert isinstance(err.value, orr.NotConnected) is never_sent


async def test_a_call_that_was_answered_once_is_not_never_sent(monkeypatch):
    """A 429 came back, then the retry could not connect: the call did reach OpenRouter."""
    seen = []

    def handler(req):
        seen.append(req)
        if len(seen) == 1:
            return httpx.Response(429, headers={"retry-after": "0"}, json={})
        raise httpx.ConnectError("no route")

    use(monkeypatch, handler)
    with pytest.raises(EndpointUnavailable) as err:
        await chat("c", MODEL, MSGS, max_tokens=8)
    assert not isinstance(err.value, orr.NotConnected)


async def test_a_retry_sends_no_cookie_back(monkeypatch):
    seen = []

    def handler(req):
        seen.append(req.headers.get("cookie"))
        if len(seen) == 1:
            return httpx.Response(429, headers={"set-cookie": "cf=1", "retry-after": "0"}, json={})
        return ok_response()

    use(monkeypatch, handler)
    await chat("c", MODEL, MSGS, max_tokens=8)
    assert seen == [None, None]


@pytest.mark.parametrize("header, seconds", [
    ("7", 7), ("0", 0), ("2.5", 2.5), (None, None), ("Fri, 31 Dec 1999 23:59:59 GMT", None),
    ("-1", None), ("nan", None), ("inf", None)])
async def test_without_a_retry_a_429_is_raised_at_once_with_its_wait(monkeypatch, header, seconds):
    calls = []
    use(monkeypatch, lambda r: calls.append(1) or httpx.Response(
        429, headers={"Retry-After": header} if header else {}))
    with pytest.raises(RateLimited) as err:
        await chat("c", MODEL, MSGS, max_tokens=8, retry=False)
    assert len(calls) == 1 and err.value.retry_after == seconds
