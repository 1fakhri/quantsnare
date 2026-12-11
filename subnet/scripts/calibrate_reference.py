"""Fit the reference detector's logistic coefficients on live calibration rounds.

    uv run python scripts/calibrate_reference.py --rounds 3      # live: spends real credit
    uv run python scripts/calibrate_reference.py --refit         # no network: refit saved rounds

Live mode: registry = fetch_registry filtered to logprob-capable endpoints; per round a seeded
make_plan with the 5 documented families only (the withheld family stays a blind test), then the
reference suite against all 20 endpoints. Plants go through family.call, targets and controls
through plain chat. Cumulative cost_usd is checked before every call: at >= --budget (default
$1.00) no new call starts and the unfinished round is discarded; CreditExhausted stops the same
way. The check does not count calls already in flight (at most CONCURRENCY = 8, each well under
$0.001 here), so the final total can pass the budget by that much. Endpoint errors and persistent 429s are recorded as Unavailable.

Fit: plants = 1, controls = 0 (targets excluded), sample weight 3 on controls to mirror the
scoring rule's false-accusation weight, standardized features, L2-penalized logistic regression
(Newton steps, pure Python). The L2 strength is picked by leave-one-round-out weighted Brier,
and the reported LORO metrics come from that same LORO run, so they are slightly optimistic
(no nested CV).
Writes quantsnare/miner/reference_coeffs.json and tests/fixtures/responses_round.json.
"""

from __future__ import annotations

import argparse
import asyncio
import functools
import gzip
import json
import math
import os
import random
import re
import statistics
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from quantsnare import openrouter
from quantsnare.miner import features as F
from quantsnare.miner.reference import (
    COEFFS_PATH,
    FLAG_P,
    Coeffs,
    SuiteSpec,
    build_suite,
    p_mutated,
)
from quantsnare.mutations import load_families
from quantsnare.plan import MODEL, make_plan
from quantsnare.protocol import EndpointResponses, ProbeResult, Unavailable

DATA = ROOT / "scripts" / "calibration_data"
FIXTURE = ROOT / "tests" / "fixtures" / "responses_round.json"
FIXTURE_FAMILIES = ("system_prompt", "truncate_context", "sibling_swap")
CONCURRENCY = 8
LAMBDAS = (0.003, 0.01, 0.03, 0.1, 0.3, 1.0)
CONTROL_WEIGHT = 3.0
KEYLIKE = re.compile(r"sk-or-|sk-[A-Za-z0-9]{20,}|Bearer\s")


class Stop(Exception):
    pass


class Spend:
    def __init__(self, budget: float):
        self.budget, self.total, self.calls, self.stopped = budget, 0.0, 0, None

    def check(self) -> None:
        if self.stopped:
            raise Stop(self.stopped)
        if self.total >= self.budget:
            self.stopped = f"budget reached (${self.total:.4f} >= ${self.budget:.2f})"
            raise Stop(self.stopped)


async def run_round(i: int, seed: int, registry, families, key: str, spend: Spend, sem) -> dict:
    rng = random.Random(seed + i)
    plan = make_plan(seed + i, registry, rng, families)
    spec = build_suite(b"calibration", seed + i)
    fams = {f.name: f for f in families}
    chat_fn = functools.partial(openrouter.chat, api_key=key)

    async def one(ep, j, probe):
        msgs = [m.model_dump() for m in probe.messages]
        async with sem:
            spend.check()
            try:
                if ep.role == "plant":
                    call_rng = random.Random(f"{seed + i}:{ep.label}:{j}")
                    r = await fams[ep.family].call(chat_fn, ep.provider_slug, MODEL, msgs, probe.max_tokens,
                                                   ep.params, call_rng)
                else:
                    r = await chat_fn(ep.provider_slug, MODEL, msgs, max_tokens=probe.max_tokens)
            except openrouter.CreditExhausted:
                spend.stopped = "credit exhausted (402)"
                raise Stop(spend.stopped)
            except (openrouter.EndpointUnavailable, openrouter.RateLimited):
                spend.calls += 1
                return Unavailable()
            spend.calls += 1
            spend.total += r.cost_usd
        lps = [[(t, round(lp, 4)) for t, lp in pos] for pos in r.logprobs]
        return ProbeResult(text=r.text, tokens=r.tokens, logprobs=lps)

    cost0 = spend.total
    results: dict[str, list] = {}
    for ep in plan.endpoints:
        results[ep.label] = [one(ep, j, p) for j, p in enumerate(spec.probes.probes)]
    flat = [(lb, c) for lb, cs in results.items() for c in cs]
    done = await asyncio.gather(*(c for _, c in flat), return_exceptions=True)
    for d in done:
        if isinstance(d, BaseException):
            raise d if isinstance(d, Stop) else Stop(f"unexpected error: {type(d).__name__}")
    it = iter(done)
    results = {lb: [next(it) for _ in cs] for lb, cs in results.items()}
    meta = {e.label: {"role": e.role, "family": e.family, "provider_slug": e.provider_slug,
                      "params": e.params} for e in plan.endpoints}
    resp = EndpointResponses(round_id=seed + i, reveal_round=0, results=results)
    return {"round_index": i, "cost_usd": round(spend.total - cost0, 6), "spec": spec.model_dump(),
            "meta": meta, "responses": resp.model_dump()}


async def collect(args) -> None:
    key = os.environ.get("OPENROUTER_API_KEY", "").strip()
    if not key:
        sys.exit("OPENROUTER_API_KEY is not set")
    registry = [p for p in await openrouter.fetch_registry(MODEL) if p.supports_logprobs]
    families = load_families(include_withheld=False)
    print(f"registry: {len(registry)} logprob endpoints; families: {[f.name for f in families]}")
    DATA.mkdir(parents=True, exist_ok=True)
    spend, sem = Spend(args.budget), asyncio.Semaphore(CONCURRENCY)
    for i in range(args.start, args.start + args.rounds):
        try:
            rec = await run_round(i, args.seed, registry, families, key, spend, sem)
        except Stop as e:
            print(f"round {i}: stopped, discarded ({e})")
            break
        blob = json.dumps(rec, separators=(",", ":"), ensure_ascii=False)
        if KEYLIKE.search(blob):
            sys.exit(f"round {i}: key-like string found in responses; not written")
        (DATA / f"round_{i:02d}.json.gz").write_bytes(gzip.compress(blob.encode("utf-8"), mtime=0))
        n_un = sum(isinstance(r, dict) and r.get("status") == "unavailable"
                   for rs in rec["responses"]["results"].values() for r in rs)
        print(f"round {i}: ${rec['cost_usd']:.4f}, unavailable results {n_un}; total ${spend.total:.4f}")
    print(f"calls {spend.calls}, total cost ${spend.total:.4f}")


# --- fitting --------------------------------------------------------------------------------

def load_rounds() -> list[dict]:
    rounds = []
    for f in sorted(DATA.glob("round_*.json.gz")):
        d = json.loads(gzip.decompress(f.read_bytes()))
        d["spec_obj"] = SuiteSpec.model_validate(d["spec"])
        d["resp_obj"] = EndpointResponses.model_validate(d["responses"])
        d["feats"] = F.round_features(d["spec_obj"], d["resp_obj"].results)
        rounds.append(d)
    return rounds


def rows(rounds, roles=("plant", "control")):
    out = []
    for d in rounds:
        for lb, f in d["feats"].items():
            m = d["meta"][lb]
            if m["role"] in roles:
                out.append({"round": d["round_index"], "label": lb, "y": 1.0 if m["role"] == "plant" else 0.0,
                            "role": m["role"], "family": m["family"], "slug": m["provider_slug"], "f": f})
    return out


def _solve(a: list[list[float]], b: list[float]) -> list[float]:
    n = len(b)
    m = [row[:] + [b[i]] for i, row in enumerate(a)]
    for c in range(n):
        piv = max(range(c, n), key=lambda r: abs(m[r][c]))
        m[c], m[piv] = m[piv], m[c]
        for r in range(n):
            if r != c and m[c][c]:
                k = m[r][c] / m[c][c]
                m[r] = [x - k * y for x, y in zip(m[r], m[c])]
    return [m[i][n] / m[i][i] for i in range(n)]


def fit(train: list[dict], lam: float) -> Coeffs:
    names = list(F.FEATURES)
    neutral = {}
    for n in names:
        vals = [r["f"][n] for r in train if r["role"] == "control" and r["f"][n] is not None]
        neutral[n] = statistics.median(vals) if vals else 0.0
    X = [[r["f"][n] if r["f"][n] is not None else neutral[n] for n in names] for r in train]
    mean = [statistics.fmean(col) for col in zip(*X)]
    scale = [statistics.pstdev(col) or 1.0 for col in zip(*X)]
    Z = [[1.0] + [(x - mu) / sd for x, mu, sd in zip(row, mean, scale)] for row in X]
    y = [r["y"] for r in train]
    w = [CONTROL_WEIGHT if r["role"] == "control" else 1.0 for r in train]
    sw = sum(w)
    beta = [0.0] * (len(names) + 1)
    for _ in range(50):
        p = [1 / (1 + math.exp(-max(-30, min(30, sum(b * z for b, z in zip(beta, zr)))))) for zr in Z]
        k = len(beta)
        grad = [sum(wi * (pi - yi) * zr[a] for wi, pi, yi, zr in zip(w, p, y, Z)) / sw + (lam * beta[a] if a else 0)
                for a in range(k)]
        hess = [[sum(wi * pi * (1 - pi) * zr[a] * zr[c] for wi, pi, zr in zip(w, p, Z)) / sw
                 + (lam if a == c and a else 0) + (1e-9 if a == c else 0) for c in range(k)] for a in range(k)]
        step = _solve(hess, grad)
        beta = [b - s for b, s in zip(beta, step)]
        if max(abs(s) for s in step) < 1e-9:
            break
    return Coeffs(features=names, mean=mean, scale=scale, weights=beta[1:], bias=beta[0], neutral=neutral)


def metrics(rs: list[dict], ps: list[float]) -> dict:
    fams = sorted({r["family"] for r in rs if r["role"] == "plant"})
    det = {}
    for fam in fams:
        idx = [i for i, r in enumerate(rs) if r["family"] == fam]
        det[fam] = f"{sum(ps[i] >= FLAG_P for i in idx)}/{len(idx)}"
    ctl = [i for i, r in enumerate(rs) if r["role"] == "control"]
    wb = [(CONTROL_WEIGHT if r["role"] == "control" else 1.0) * (p - r["y"]) ** 2 for r, p in zip(rs, ps)]
    return {
        "n": len(rs),
        "detection_at_0.6": det,
        "false_accusation_at_0.6": f"{sum(ps[i] >= FLAG_P for i in ctl)}/{len(ctl)}",
        "controls_clean_at_0.3": f"{sum(ps[i] <= 0.3 for i in ctl)}/{len(ctl)}",
        "brier": round(statistics.fmean((p - r["y"]) ** 2 for r, p in zip(rs, ps)), 4),
        "weighted_brier": round(statistics.fmean(wb), 4),
        "round_score": round(1 - statistics.fmean(wb), 4),
    }


def loro(data: list[dict], lam: float) -> list[float]:
    ps = [0.0] * len(data)
    for rd in sorted({r["round"] for r in data}):
        model = fit([r for r in data if r["round"] != rd], lam)
        for i, r in enumerate(data):
            if r["round"] == rd:
                ps[i] = p_mutated(r["f"], model)
    return ps


def refit() -> None:
    rounds = load_rounds()
    if not rounds:
        sys.exit(f"no calibration rounds in {DATA}")
    data = rows(rounds)
    multi = len({r["round"] for r in data}) > 1
    cv = {}
    if multi:
        for lam in LAMBDAS:
            cv[lam] = metrics(data, loro(data, lam))["weighted_brier"]
        lam = min(LAMBDAS, key=lambda x: (cv[x], -x))
    else:
        lam = 0.1
    model = fit(data, lam)
    ins = metrics(data, [p_mutated(r["f"], model) for r in data])
    out = metrics(data, loro(data, lam)) if multi else None
    report = {"rounds": len(rounds), "lambda": lam, "cv_weighted_brier_by_lambda": cv,
              "in_sample": ins, "leave_one_round_out": out,
              "cost_usd": round(sum(d["cost_usd"] for d in rounds), 4)}
    COEFFS_PATH.write_text(json.dumps({**model.model_dump(), "fit": report}, indent=2) + "\n", "utf-8")
    print(json.dumps(report, indent=2))
    print("weights:", {n: round(w, 3) for n, w in zip(model.features, model.weights)}, "bias", round(model.bias, 3))
    print("\nper-endpoint (in-sample P | LORO P):")
    lp = loro(data, lam) if multi else [None] * len(data)
    for r, q in zip(data, lp):
        p = p_mutated(r["f"], model)
        fs = " ".join(f"{k}={'-' if v is None else round(v, 3)}" for k, v in r["f"].items())
        print(f"  r{r['round']} {r['label']} {r['role']:7s} {r['family']!s:16s} {r['slug']:22s} "
              f"P={p:.2f} cv={'-' if q is None else round(q, 2)} {fs}")
    tg = rows(rounds, roles=("target",))
    print("targets (not fitted):", ", ".join(f"{r['slug']}={p_mutated(r['f'], model):.2f}" for r in tg))
    write_fixture(rounds)


def write_fixture(rounds: list[dict]) -> None:
    """The first saved round with every FIXTURE_FAMILIES plant fully available (rule fixed before
    looking at any scores)."""
    for d in rounds:
        have = {d["meta"][lb]["family"] for lb in d["feats"]}
        if all(f in have for f in FIXTURE_FAMILIES):
            meta = {lb: {"role": m["role"], "family": m["family"]} for lb, m in d["meta"].items()}
            FIXTURE.write_text(json.dumps({"spec": d["spec"], "meta": meta, "responses": d["responses"]},
                                          separators=(",", ":"), ensure_ascii=False), "utf-8")
            print(f"fixture: round {d['round_index']} -> {FIXTURE.name}")
            return
    print("fixture: no round has all of", FIXTURE_FAMILIES)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--rounds", type=int, default=3)
    ap.add_argument("--start", type=int, default=0, help="first round index (append to saved rounds)")
    ap.add_argument("--seed", type=int, default=20261211)
    ap.add_argument("--budget", type=float, default=1.00)
    ap.add_argument("--refit", action="store_true", help="no network: refit the saved rounds")
    args = ap.parse_args()
    if not args.refit:
        asyncio.run(collect(args))
    refit()


if __name__ == "__main__":
    main()
