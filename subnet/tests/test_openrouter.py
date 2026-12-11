import json
from pathlib import Path

import httpx
import pytest

from quantsnare import openrouter as orr
from quantsnare.openrouter import (
    CreditExhausted,
    EndpointUnavailable,
    RateLimited,
    chat,
    fetch_registry,
)

FIX = Path(__file__).parent / "fixtures" / "openrouter_endpoints_qwen3.8-27b.json"
MODEL = "qwen/qwen3.8-27b"
MSGS = [{"role": "user", "content": "hi"}]


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")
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
    res = await chat("cerebras", MODEL, MSGS, max_tokens=16)
    b = seen["body"]
    assert b["provider"] == {"order": ["cerebras"], "allow_fallbacks": False}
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
    for key in ("provider", "logprobs", "top_logprobs", "reasoning", "model"):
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
    reg = {p.name: p for p in await fetch_registry(MODEL)}
    cb = reg["Cerebras"]
    res = await chat(cb.slug, MODEL, MSGS, max_tokens=8)
    assert res.cost_usd == pytest.approx(100 * cb.price_in + 10 * cb.price_out)
    assert res.cost_usd > 0


async def test_registry_parses_quantization(monkeypatch):
    use(monkeypatch, lambda r: httpx.Response(200, json=json.loads(FIX.read_text())))
    reg = {p.name: p for p in await fetch_registry(MODEL)}
    assert reg["Darkbloom"].declared_quant == "fp4"
    assert reg["Cerebras"].declared_quant == "fp16"
    assert reg["Alibaba"].declared_quant == "unknown"
    assert reg["Cerebras"].is_reference and not reg["Darkbloom"].is_reference
    assert reg["Cerebras"].supports_logprobs and not reg["Chutes"].supports_logprobs
    assert reg["Cerebras"].price_in == pytest.approx(0.00000099)
    assert reg["Cerebras"].slug == "cerebras"
