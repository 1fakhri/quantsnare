"""Build quantsnare/miner/lookup_table.json: one fixed-probe call per logprob-capable endpoint.

    uv run python scripts/build_lookup_table.py     # live; needs OPENROUTER_API_KEY (never printed)

Records {slug: {"declared_quant", "tokens", "logprobs": top-1 lp per position}}. Cumulative cost is
checked before every call and the script stops at HARD_STOP_USD ($0.05; expected ~$0.001).
"""

from __future__ import annotations

import asyncio
import json
import os
import sys

from quantsnare import openrouter
from quantsnare.miner.adversaries import FINGERPRINT_PROBE, TABLE_PATH, top1_logprobs

MODEL = "qwen/qwen3.8-27b"
HARD_STOP_USD = 0.05


async def main() -> int:
    key = os.environ.get("OPENROUTER_API_KEY", "")
    if not key:
        print("OPENROUTER_API_KEY is not set", file=sys.stderr)
        return 2
    try:
        providers = [p for p in await openrouter.fetch_registry(MODEL) if p.supports_logprobs]
    except openrouter.OpenRouterError as exc:
        print(f"registry fetch failed ({exc}); table left untouched", file=sys.stderr)
        return 1
    msgs = [m.model_dump() for m in FINGERPRINT_PROBE.messages]
    table: dict[str, dict] = {}
    spent, calls = 0.0, 0
    for p in providers:
        if spent >= HARD_STOP_USD:
            print(f"hard stop at ${spent:.5f}", file=sys.stderr)
            break
        try:
            r = await openrouter.chat(p.slug, MODEL, msgs, max_tokens=FINGERPRINT_PROBE.max_tokens,
                                      api_key=key, prices=(p.price_in, p.price_out))
        except openrouter.CreditExhausted:
            print("credit exhausted; stopping", file=sys.stderr)
            break
        except openrouter.OpenRouterError as exc:
            calls += 1
            print(f"skip {p.slug}: {type(exc).__name__}")
            continue
        calls += 1
        spent += r.cost_usd
        top1 = top1_logprobs(r.logprobs)
        if not r.tokens or any(x is None for x in top1):
            print(f"skip {p.slug}: no usable logprobs")
            continue
        table[p.slug] = {"declared_quant": p.declared_quant, "tokens": r.tokens, "logprobs": top1}
        print(f"ok   {p.slug} ({p.declared_quant}) {len(r.tokens)} tokens")
    if not table:
        print(f"no entries succeeded (calls={calls}, cost=${spent:.6f}); table left untouched",
              file=sys.stderr)
        return 1
    TABLE_PATH.write_text(json.dumps(dict(sorted(table.items())), indent=1) + "\n", "utf-8")
    print(f"calls={calls} entries={len(table)} cost=${spent:.6f} -> {TABLE_PATH}")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
