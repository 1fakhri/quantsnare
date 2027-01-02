"""Fit the reference detector's logistic coefficients on live calibration rounds.

    uv run python scripts/calibrate_reference.py --rounds 3 --suites 3   # live: spends credit
    uv run python scripts/calibrate_reference.py --refit                 # no network: refit
    uv run python scripts/calibrate_reference.py --refit --blind DIR     # + blind evaluation
    uv run python scripts/calibrate_reference.py --rounds 5 --withheld --out DIR --collect-only

Live mode: registry = fetch_registry filtered to logprob-capable endpoints; per round a seeded
make_plan with the 5 documented families only (the withheld family stays a blind test) and the
validator's pools (QS_EXCLUDED_CLEAN_PROVIDERS out of controls and plant bases), then
--suites reference suites, each from its own secret (suite_secret), against the same 20
endpoints: the spread of verdicts across suites is the Sybil-vs-reference gap. Suite 0 is the
legacy single-suite secret. Plants go through family.call, targets and controls through plain
chat. Cumulative cost_usd is checked before every call: at >= --budget (default $1.00) no new
call starts and the unfinished suite is discarded; CreditExhausted stops the same way. The check
does not count calls already in flight (at most CONCURRENCY = 8, each well under $0.001 here),
so the final total can pass the budget by that much. Endpoint errors and persistent 429s are
recorded as Unavailable. --withheld adds the withheld families and must write outside the repo
(--out; their meta names the withheld family): they are only ever evaluated (--blind), never fitted.

Labels (lead ruling, v2; `label`): plants = 1; declared low-bit endpoints (fp4, int4 or lower)
= 1 whatever their role (degraded by definition: below the model's reference grade; legacy rounds
drew a few fp4 controls before the control-pool fix); other controls = 0 with sample weight 3,
mirroring the scoring rule's false-accusation weight; other targets excluded.
Fit: standardized features, L2-penalized weighted logistic regression (Newton steps, pure
Python), each row weighted by its label weight over its round's suite count. The L2 strength is
picked (never below LAMBDA_FLOOR) by leave-one-round-out weighted Brier (every suite of a round
is held out together), and the reported LORO metrics come from that same LORO run; lambda,
N_REFS and the feature set were all chosen on that LORO, so its numbers are optimistic (no
nested CV): a --blind set collected after the code is frozen is the honest estimate.
Recalibration (v3): that fit is too timid in the middle. The L2 penalty flattens it, and its
training controls include providers that are no longer drawn as controls (wafer/fp8, which reads as
degraded, and undeclared ones). So a second step fits p' = sigmoid(slope * logit(p) + intercept) on
the leave-one-round-out p of the rows the validator scores today (`scored_pool`), with the same
weights. In the report, `after` recalibrates each round with the map of the other rounds (the p that
map is fitted on still come from fits that saw the round). The map is folded into the weights and
the bias (`fold`), so the miner's code is unchanged, and it never changes the order of endpoints.
Only documented families are ever fitted: refit refuses rounds holding any other (`check_public`).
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
from quantsnare.config import Settings
from quantsnare.miner import features as F
from quantsnare.miner.reference import (
    COEFFS_PATH,
    COEFFS_VERSION,
    FLAG_P,
    Coeffs,
    SuiteSpec,
    build_suite,
    p_mutated,
)
from quantsnare.mutations import load_families
from quantsnare.plan import CLEAN_QUANTS, MODEL, make_plan
from quantsnare.protocol import EndpointResponses, ProbeResult, Unavailable

DATA = ROOT / "scripts" / "calibration_data"
REPO = ROOT.parent  # the git work tree (app/); in the dev container only subnet/ is mounted under it
FIXTURE = ROOT / "tests" / "fixtures" / "responses_round.json"
FIXTURE_FAMILIES = ("system_prompt", "truncate_context", "sibling_swap")
CONCURRENCY = 8
# I-1: below ~0.01 the L2 does nothing and the collinear lp_div / text_div pair flips sign
# (text_div went negative at 0.001); the LORO search never goes below the floor.
LAMBDA_FLOOR = 0.01
LAMBDAS = (0.01, 0.03, 0.1, 0.3, 1.0)
CONTROL_WEIGHT = 3.0
DETECTOR = 3  # v3 = v2's features and fit, recalibrated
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


def suite_secret(k: int) -> bytes:
    """Suite k's secret. Suite 0 is the legacy single-suite secret, so old rounds stay comparable."""
    return b"calibration" if k == 0 else b"calibration|suite-%d" % k


def round_seed(args, i: int) -> int:
    return args.seed + i


async def run_round(i: int, seed: int, plan, families, key: str, spend: Spend, sem, k: int = 0) -> dict:
    spec = build_suite(suite_secret(k), seed + i)
    fams = {f.name: f for f in families}
    chat_fn = functools.partial(openrouter.chat, api_key=key)
    tag = f"{seed + i}" if k == 0 else f"{seed + i}|s{k}"  # suite 0 keeps the legacy call rng

    async def one(ep, j, probe):
        msgs = [m.model_dump() for m in probe.messages]
        async with sem:
            spend.check()
            try:
                if ep.role == "plant":
                    call_rng = random.Random(f"{tag}:{ep.label}:{j}")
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
                      "declared_quant": e.declared_quant, "params": e.params} for e in plan.endpoints}
    resp = EndpointResponses(round_id=seed + i, reveal_round=0, results=results)
    return {"round_index": i, "suite": k, "cost_usd": round(spend.total - cost0, 6), "spec": spec.model_dump(),
            "meta": meta, "responses": resp.model_dump()}


async def collect(args) -> None:
    out = Path(args.out)
    if args.withheld and out.resolve().is_relative_to(REPO):
        sys.exit("--withheld rounds name the withheld family: write them outside the repo (--out)")
    key = os.environ.get("OPENROUTER_API_KEY", "").strip()
    if not key:
        sys.exit("OPENROUTER_API_KEY is not set")
    registry = [p for p in await openrouter.fetch_registry(MODEL) if p.supports_logprobs]
    families = load_families(include_withheld=args.withheld)
    # the validator's pools: owner-excluded providers are never controls or plant bases
    excluded = Settings().excluded_clean_slugs
    print(f"registry: {len(registry)} logprob endpoints; families: {[f.name for f in families]}; "
          f"excluded clean providers: {sorted(excluded)}")
    out.mkdir(parents=True, exist_ok=True)
    spend, sem = Spend(args.budget), asyncio.Semaphore(CONCURRENCY)
    for i in range(args.start, args.start + args.rounds):
        plan = make_plan(round_seed(args, i), registry, random.Random(round_seed(args, i)), families,
                         excluded=excluded)
        for k in range(args.suites):
            try:
                rec = await run_round(i, args.seed, plan, families, key, spend, sem, k)
            except Stop as e:
                print(f"round {i} suite {k}: stopped, discarded ({e})")
                print(f"calls {spend.calls}, total cost ${spend.total:.4f}")
                return
            blob = json.dumps(rec, separators=(",", ":"), ensure_ascii=False)
            if KEYLIKE.search(blob):
                sys.exit(f"round {i}: key-like string found in responses; not written")
            name = f"round_{i:02d}.json.gz" if k == 0 else f"round_{i:02d}_s{k}.json.gz"
            (out / name).write_bytes(gzip.compress(blob.encode("utf-8"), mtime=0))
            n_un = sum(isinstance(r, dict) and r.get("status") == "unavailable"
                       for rs in rec["responses"]["results"].values() for r in rs)
            print(f"round {i} suite {k}: ${rec['cost_usd']:.4f}, unavailable results {n_un}; "
                  f"total ${spend.total:.4f}")
    print(f"calls {spend.calls}, total cost ${spend.total:.4f}")


# --- labels (lead ruling, detector v2) -------------------------------------------------------

LOW_BIT = re.compile(r"^(?:fp|int|nf|mxfp|nvfp)(\d+)$")


def is_low_bit(quant: str) -> bool:
    """A declared quantization of 4 bits or fewer (fp4, int4, int3, ...)."""
    m = LOW_BIT.match(quant or "")
    return bool(m) and int(m.group(1)) <= 4


def label(meta: dict) -> tuple[float, float] | None:
    """(y, sample weight) under the v2 ruling, or None (excluded). "Degraded" means serving below
    the model's reference grade, so a declared low-bit endpoint is degraded by definition whatever
    its role (legacy rounds drew a few fp4 controls before the control-pool fix)."""
    if meta["role"] == "plant" or is_low_bit(meta["declared_quant"]):
        return 1.0, 1.0
    if meta["role"] == "control":
        return 0.0, CONTROL_WEIGHT
    return None


def _kind(meta: dict, y: float) -> str:
    if meta["role"] == "plant":
        return "plant"
    return "low_bit" if y == 1.0 else "control"


# --- fitting --------------------------------------------------------------------------------


def load_rounds(data: Path = DATA) -> list[dict]:
    rounds = []
    for f in sorted(Path(data).glob("round_*.json.gz")):
        d = json.loads(gzip.decompress(f.read_bytes()))
        d.setdefault("suite", 0)
        d["spec_obj"] = SuiteSpec.model_validate(d["spec"])
        d["resp_obj"] = EndpointResponses.model_validate(d["responses"])
        d["feats"] = F.round_features(d["spec_obj"], d["resp_obj"].results)
        rounds.append(d)
    return rounds


def rows(rounds, labeler=label) -> list[dict]:
    out = []
    for d in rounds:
        for lb, f in sorted(d["feats"].items()):
            m = d["meta"][lb]
            lab = labeler(m)
            if lab is None:
                continue
            out.append({"round": d["round_index"], "suite": d["suite"], "label": lb, "y": lab[0], "w": lab[1],
                        "kind": _kind(m, lab[0]), "role": m["role"], "family": m["family"],
                        "slug": m["provider_slug"], "quant": m["declared_quant"], "f": f})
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


def fit(train: list[dict], lam: float, names=None) -> Coeffs:
    """L2-penalized weighted logistic regression on standardized features (Newton steps). Each
    row's weight is its label weight divided by its round's suite count, so a round probed with
    several suites counts as much as a single-suite round."""
    names = list(names or F.FEATURES)
    neutral = {}
    for n in names:
        vals = [r["f"][n] for r in train if r["kind"] == "control" and r["f"][n] is not None]
        neutral[n] = statistics.median(vals) if vals else 0.0
    X = [[r["f"][n] if r["f"][n] is not None else neutral[n] for n in names] for r in train]
    mean = [statistics.fmean(col) for col in zip(*X)]
    scale = [statistics.pstdev(col) or 1.0 for col in zip(*X)]
    Z = [[1.0] + [(x - mu) / sd for x, mu, sd in zip(row, mean, scale)] for row in X]
    y = [r["y"] for r in train]
    suites = {}
    for r in train:
        suites.setdefault(r["round"], set()).add(r["suite"])
    w = [r["w"] / len(suites[r["round"]]) for r in train]
    sw = sum(w)
    beta = [0.0] * (len(names) + 1)
    for _ in range(60):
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
    return Coeffs(version=COEFFS_VERSION, features=names, mean=mean, scale=scale, weights=beta[1:],
                  bias=beta[0], neutral=neutral)


def subnet_score(items: list[tuple[float, float, float]]) -> float:
    """The subnet's per-round Brier skill (scoring.py) over (p, y, w) items, p rounded to 3 places."""
    if not items:
        return 0.0
    s = 1 - sum(w * (round(p, 3) - y) ** 2 for p, y, w in items) / len(items)
    s0 = 1 - sum(w * (0.5 - y) ** 2 for _, y, w in items) / len(items)
    return max(0.0, (s - s0) / (1 - s0)) if 1 - s0 > 0 else 0.0


def _rms(xs: list[float]) -> float | None:
    return round(math.sqrt(statistics.fmean(x * x for x in xs)), 4) if xs else None


def metrics(rs: list[dict], ps: list[float]) -> dict:
    """Detection, false accusation, low-bit P, pooled Brier skill (vs p = 0.5), the subnet score
    per (round, suite) over plants and controls (targets are never scored), and the spread across
    suites of the same round: per-label SD of P and SD of the subnet score (RMS over groups)."""
    fams = sorted({r["family"] for r in rs if r["kind"] == "plant"})
    det = {}
    for fam in fams:
        idx = [i for i, r in enumerate(rs) if r["kind"] == "plant" and r["family"] == fam]
        det[fam] = f"{sum(ps[i] >= FLAG_P for i in idx)}/{len(idx)}"
    ctl = [ps[i] for i, r in enumerate(rs) if r["kind"] == "control"]
    low = [ps[i] for i, r in enumerate(rs) if r["kind"] == "low_bit"]
    low_t = [ps[i] for i, r in enumerate(rs) if r["kind"] == "low_bit" and r.get("role") == "target"]
    plants = [ps[i] for i, r in enumerate(rs) if r["kind"] == "plant"]
    wb = statistics.fmean(r["w"] * (p - r["y"]) ** 2 for r, p in zip(rs, ps))
    wb0 = statistics.fmean(r["w"] * (0.5 - r["y"]) ** 2 for r in rs)
    per: dict[tuple, list] = {}
    by_label: dict[tuple, list] = {}
    for r, p in zip(rs, ps):
        if r["kind"] != "low_bit":
            per.setdefault((r["round"], r["suite"]), []).append((p, r["y"], r["w"]))
        by_label.setdefault((r["round"], r["label"]), []).append(p)
    scores = {k: subnet_score(v) for k, v in per.items()}
    by_round: dict[int, list] = {}
    for (rd, _), s in scores.items():
        by_round.setdefault(rd, []).append(s)
    return {
        "n": len(rs),
        "detection_at_0.6": det,
        "plant_catch_at_0.6": f"{sum(p >= FLAG_P for p in plants)}/{len(plants)}",
        "false_accusation_at_0.6": f"{sum(p >= FLAG_P for p in ctl)}/{len(ctl)}",
        "controls_clean_at_0.3": f"{sum(p <= 0.3 for p in ctl)}/{len(ctl)}",
        "low_bit_mean_p": round(statistics.fmean(low), 4) if low else None,
        "low_bit_flagged": f"{sum(p >= FLAG_P for p in low)}/{len(low)}",
        "low_bit_target_mean_p": round(statistics.fmean(low_t), 4) if low_t else None,
        "low_bit_target_flagged": f"{sum(p >= FLAG_P for p in low_t)}/{len(low_t)}",
        "weighted_brier": round(wb, 4),
        "brier_skill": round(1 - wb / wb0, 4),
        "subnet_score_mean": round(statistics.fmean(scores.values()), 4) if scores else None,
        "subnet_score_min": round(min(scores.values()), 4) if scores else None,
        "suite_sd_p": _rms([statistics.pstdev(v) for v in by_label.values() if len(v) > 1]),
        "suite_sd_subnet_score": _rms([statistics.pstdev(v) for v in by_round.values() if len(v) > 1]),
    }


def loro(data: list[dict], lam: float, names=None, train: list[dict] | None = None) -> list[float]:
    """Leave-one-round-out P for every row of `data` (every suite of the held-out round is held out
    together). `train` (default: data) supplies the fitting rows, e.g. under another labelling."""
    train = data if train is None else train
    ps = [0.0] * len(data)
    for rd in sorted({r["round"] for r in data}):
        model = fit([r for r in train if r["round"] != rd], lam, names)
        for i, r in enumerate(data):
            if r["round"] == rd:
                ps[i] = p_mutated(r["f"], model)
    return ps


def check_public(rounds: list[dict]) -> None:
    """Training rounds may hold documented families only: the withheld family is never fitted."""
    known = {f.name for f in load_families(include_withheld=False)}
    for d in rounds:
        if any(m["family"] is not None and m["family"] not in known for m in d["meta"].values()):
            sys.exit(f"round {d['round_index']} suite {d['suite']} holds an undocumented family: "
                     "evaluate it with --blind, never fit it")


def scored_pool(rs: list[dict]) -> list[dict]:
    """`rs` without the controls the validator can no longer draw (owner-excluded or undeclared)."""
    excluded = Settings().excluded_clean_slugs
    return [r for r in rs if r["kind"] != "control"
            or (r["slug"] not in excluded and r["quant"] in CLEAN_QUANTS)]


def _logit(p: float) -> float:
    return math.log(p / (1 - p))


def _sigmoid(z: float) -> float:
    return 1 / (1 + math.exp(-max(-30.0, min(30.0, z))))


def fit_recalibration(rs: list[dict], ps: list[float]) -> tuple[float, float]:
    """(slope, intercept) of p' = sigmoid(slope * logit(p) + intercept): weighted logistic
    regression with the same row weights as `fit`."""
    suites: dict[int, set] = {}
    for r in rs:
        suites.setdefault(r["round"], set()).add(r["suite"])
    xs = [_logit(p) for p in ps]
    ws = [r["w"] / len(suites[r["round"]]) for r in rs]
    beta = [0.0, 1.0]  # intercept, slope
    for _ in range(100):
        grad, hess = [0.0, 0.0], [[1e-12, 0.0], [0.0, 1e-12]]
        for r, x, w in zip(rs, xs, ws):
            q = _sigmoid(beta[1] * x + beta[0])
            z = (1.0, x)
            for a in range(2):
                grad[a] += w * (q - r["y"]) * z[a]
                for c in range(2):
                    hess[a][c] += w * q * (1 - q) * z[a] * z[c]
        step = _solve(hess, grad)
        beta = [b - s for b, s in zip(beta, step)]
        if max(abs(s) for s in step) < 1e-10:
            break
    return beta[1], beta[0]


def fold(model: Coeffs, slope: float, intercept: float) -> Coeffs:
    """The coefficients whose p is the recalibrated p of `model`."""
    return model.model_copy(update={"weights": [slope * w for w in model.weights],
                                    "bias": slope * model.bias + intercept})


def loro_recalibrated(rs: list[dict], ps: list[float]) -> list[float]:
    """Each round recalibrated with the map fitted on the other rounds. `ps` are `loro` predictions."""
    out = [0.0] * len(rs)
    for rd in sorted({r["round"] for r in rs}):
        idx = [i for i, r in enumerate(rs) if r["round"] != rd]
        slope, intercept = fit_recalibration([rs[i] for i in idx], [ps[i] for i in idx])
        for i, r in enumerate(rs):
            if r["round"] == rd:
                out[i] = _sigmoid(slope * _logit(ps[i]) + intercept)
    return out


def _choose_lambda(data: list[dict], names) -> tuple[float, dict]:
    cv = {lam: metrics(data, loro(data, lam, names))["weighted_brier"] for lam in LAMBDAS}
    return min(LAMBDAS, key=lambda x: (cv[x], -x)), cv


def refit(args) -> None:
    rounds = load_rounds(DATA)
    if not rounds:
        sys.exit(f"no calibration rounds in {DATA}")
    check_public(rounds)
    data = rows(rounds)
    if len({r["round"] for r in data}) < 2:
        sys.exit("leave-one-round-out needs at least 2 calibration rounds")
    lam, cv = _choose_lambda(data, F.FEATURES)
    pool = scored_pool(data)
    raw = loro(pool, lam, train=data)
    slope, intercept = fit_recalibration(pool, raw)
    model = fold(fit(data, lam), slope, intercept)
    lp = loro_recalibrated(pool, raw)
    controls = [p for r, p in zip(pool, lp) if r["kind"] == "control"]
    report = {"detector": DETECTOR, "rounds": len({d["round_index"] for d in rounds}), "suite_runs": len(rounds),
              "lambda": lam, "cv_weighted_brier_by_lambda": cv,
              "recalibration": {"slope": slope, "intercept": intercept, "rows": len(pool)},
              "in_sample": metrics(pool, [p_mutated(r["f"], model) for r in pool]),
              "leave_one_round_out": {"before": metrics(pool, raw), "after": metrics(pool, lp),
                                      "worst_control_after": round(max(controls), 4)},
              "cost_usd": round(sum(d["cost_usd"] for d in rounds), 4)}
    COEFFS_PATH.write_text(json.dumps({**model.model_dump(), "fit": report}, indent=2) + "\n", "utf-8")
    print(json.dumps(report, indent=2))
    if args.blind:  # printed only: the committed coeffs file must not name the withheld family
        blind = load_rounds(Path(args.blind))
        brows = rows(blind)
        bm = metrics(brows, [p_mutated(r["f"], model) for r in brows])
        print("withheld blind test:", json.dumps({"suite_runs": len(blind), **bm}, indent=2))
    print("weights:", {n: round(w, 3) for n, w in zip(model.features, model.weights)}, "bias", round(model.bias, 3))
    if args.verbose:
        print("\nper-endpoint (in-sample P | LORO P):")
        for r, q in zip(pool, lp):
            p = p_mutated(r["f"], model)
            fs = " ".join(f"{k}={'-' if v is None else round(v, 3)}" for k, v in r["f"].items())
            print(f"  r{r['round']}s{r['suite']} {r['label']} {r['kind']:7s} {r['family']!s:16s} {r['slug']:20s} "
                  f"P={p:.2f} cv={q:.2f} {fs}")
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
            print(f"fixture: round {d['round_index']} suite {d['suite']} -> {FIXTURE.name}")
            return
    print("fixture: no round has all of", FIXTURE_FAMILIES)


def parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser()
    ap.add_argument("--rounds", type=int, default=3)
    ap.add_argument("--start", type=int, default=0, help="first round index (append to saved rounds)")
    ap.add_argument("--seed", type=int, default=20261211)
    ap.add_argument("--budget", type=float, default=1.00)
    ap.add_argument("--suites", type=int, default=1, help="suites (secrets) per round, all on one plan")
    ap.add_argument("--out", default=str(DATA), help="where collected rounds are written")
    ap.add_argument("--withheld", action="store_true",
                    help="include the withheld families: a blind test set, refused inside calibration_data")
    ap.add_argument("--collect-only", action="store_true", help="collect, do not refit")
    ap.add_argument("--refit", action="store_true", help="no network: refit the saved rounds")
    ap.add_argument("--blind", help="directory of withheld rounds to evaluate (never fitted)")
    ap.add_argument("--verbose", action="store_true")
    return ap


def main() -> None:
    args = parser().parse_args()
    if not args.refit:
        asyncio.run(collect(args))
        if args.collect_only:
            return
    refit(args)

if __name__ == "__main__":
    main()
