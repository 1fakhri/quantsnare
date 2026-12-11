"""Live OpenRouter check. At most 2 calls, max_tokens <= 16, pinned to Cerebras. Under $0.01."""

import os

import pytest

from quantsnare.openrouter import chat, fetch_registry

pytestmark = [
    pytest.mark.live,
    pytest.mark.skipif(not os.environ.get("OPENROUTER_API_KEY"), reason="OPENROUTER_API_KEY unset"),
]

MODEL = "qwen/qwen3.8-27b"


async def test_pinned_cerebras_returns_logprobs():
    reg = {p.slug: p for p in await fetch_registry(MODEL)}
    cb = reg["cerebras/fp16"]
    assert cb.slug == "cerebras/fp16" and cb.is_reference and cb.declared_quant == "fp16"
    res = await chat(
        cb.slug, MODEL, [{"role": "user", "content": "Say the word blue."}], max_tokens=16,
        api_key=os.environ["OPENROUTER_API_KEY"],
    )
    assert res.text.strip() != "" or res.tokens
    assert res.tokens and res.logprobs and res.logprobs[0]
    assert res.usage_in > 0 and res.usage_out > 0
    assert 0 < res.cost_usd < 0.01
    print(f"LIVE cost_usd={res.cost_usd} in={res.usage_in} out={res.usage_out}")
