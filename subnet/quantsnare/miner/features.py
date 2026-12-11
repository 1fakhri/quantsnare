"""Feature extraction for the reference detector: pure functions of (suite spec, responses).

Every feature is "bigger = more suspicious". Logprob features return None when the data they
need is missing (no logprobs, or no position where the logprobs are trustworthy); the combiner
then substitutes a neutral value (see reference.py). With fewer than MIN_LABELS usable labels
the reference choice is meaningless (2 disagreeing labels: who is the reference?), so the
reference-relative features (lp_div, lp_div_max, text_div) are None, i.e. neutral, for all.

Returned logprobs are untrusted input. Finite values are clamped to [LP_FLOOR, 0] (a logprob
above 0 is impossible; clamping keeps exp() bounded); non-finite entries (nan, +-inf) are
dropped from their list, and a list left empty makes the position invalid.

A logprob position is *valid* when the generated token appears in its own (cleaned) top-5 list
and that list is not an exact copy of the previous position's list. Some providers return stale
lists (one fp8 provider repeats the previous list for speculatively accepted tokens); those
positions say nothing about the distribution and are skipped everywhere.

The two divergence features are log10(1e-3 + x): raw divergences are heavy-tailed (clean ~0.01,
truncation ~10) and a linear combiner needs them on a log scale.
"""

from __future__ import annotations

import math
from collections import Counter
from typing import TYPE_CHECKING

from ..protocol import ProbeResult

if TYPE_CHECKING:
    from .reference import SuiteSpec

FEATURES = (
    "lp_div",  # log10(1e-3 + mean over probes of the mean divergence on aligned positions)
    "lp_div_max",  # log10(1e-3 + max of the same per-probe values): catches per-call sibling dilution
    "text_div",  # mean over probes of 1 - common-prefix(text, reference text) / shorter length
    "off_argmax",  # share of valid positions whose token is not the endpoint's own top-1
    "repeat_div",  # 1 - common-prefix / longer length between the two identical det_repeat calls
    "needle_miss",  # share of needle probes whose answer lacks the needle
    "canary_miss",  # share of canary probes whose answer lacks the canary code
)
LP_FEATURES = frozenset({"lp_div", "lp_div_max", "off_argmax"})
REFERENCE_FEATURES = ("lp_div", "lp_div_max", "text_div")  # relative to the chosen reference
MIN_LABELS = 3
KINDS = ("canary_echo", "needle_first", "det_repeat", "ref_lp")
LP_FLOOR = -30.0
LOG_EPS = 1e-3

Results = dict[str, list[ProbeResult]]


def kind(probe_id: str) -> str:
    for k in KINDS:
        if probe_id.startswith(k):
            return k
    raise ValueError(f"unknown probe id {probe_id!r}")


def _lp(entries: list[tuple[str, float]]) -> dict[str, float]:
    """Cleaned top-k list: finite values clamped to [LP_FLOOR, 0], non-finite entries dropped."""
    out: dict[str, float] = {}
    for tok, lp in entries:
        lp = float(lp)
        if not math.isfinite(lp):
            continue
        lp = min(0.0, max(lp, LP_FLOOR))
        out[tok] = max(out.get(tok, LP_FLOOR), lp)
    return out


def _valid(r: ProbeResult, j: int) -> bool:
    if j >= len(r.tokens) or j >= len(r.logprobs) or not r.logprobs[j]:
        return False
    if j > 0 and r.logprobs[j] == r.logprobs[j - 1]:  # stale copy of the previous list
        return False
    return r.tokens[j] in _lp(r.logprobs[j])


def jeffreys(a: list[tuple[str, float]], b: list[tuple[str, float]]) -> float:
    """Symmetric KL over the union of two top-k lists. A token missing from one list gets that
    list's smallest logprob (an upper bound on its true value), so the estimate is conservative.
    A list with no usable entry carries no evidence: 0."""
    da, db = _lp(a), _lp(b)
    if not da or not db:
        return 0.0
    fa, fb = min(da.values()), min(db.values())
    total = 0.0
    for t in sorted(da.keys() | db.keys()):  # fixed order: bit-identical across processes
        la, lb = da.get(t, fa), db.get(t, fb)
        total += (math.exp(la) - math.exp(lb)) * (la - lb)
    return total


def _common_prefix(a, b) -> int:
    n = 0
    for x, y in zip(a, b):
        if x != y:
            break
        n += 1
    return n


def probe_lp_div(e: ProbeResult, r: ProbeResult) -> float | None:
    """Mean divergence over positions whose context is identical (token prefixes agree), valid
    in both results. Position 0 always shares the context (the prompt)."""
    lcp = _common_prefix(e.tokens, r.tokens)
    vals = [jeffreys(e.logprobs[j], r.logprobs[j]) for j in range(lcp + 1) if _valid(e, j) and _valid(r, j)]
    return sum(vals) / len(vals) if vals else None


def text_div(a: str, b: str) -> float:
    n = min(len(a), len(b))
    if n == 0:
        return 0.0 if len(a) == len(b) else 1.0
    return 1.0 - _common_prefix(a, b) / n


def off_argmax(results: list[ProbeResult]) -> float | None:
    valid = off = 0
    for r in results:
        for j in range(len(r.tokens)):
            if not _valid(r, j):
                continue
            lps = _lp(r.logprobs[j])
            valid += 1
            if lps[r.tokens[j]] < max(lps.values()) - 1e-6:  # strictly below top-1: ties are not off
                off += 1
    return off / valid if valid else None


def choose_reference(spec: SuiteSpec, results: Results) -> str:
    """The label whose ref_lp tokens best agree with the cross-endpoint per-position majority.
    At temperature 0 the generated token is the endpoint's top-1 choice; it is used instead of
    the argmax of the returned list because some providers return stale lists. Candidates must
    have logprobs on every ref_lp probe when any label does. Ties go to the smallest label."""
    labels = sorted(results)
    idx = [i for i, p in enumerate(spec.probes.probes) if kind(p.id) == "ref_lp"]
    with_lp = [lb for lb in labels if all(results[lb][i].logprobs for i in idx)]
    cands = with_lp or labels
    score = dict.fromkeys(labels, 0)
    for i in idx:
        width = max((len(results[lb][i].tokens) for lb in labels), default=0)
        for j in range(width):
            votes = Counter(results[lb][i].tokens[j] for lb in labels if j < len(results[lb][i].tokens))
            top = max(votes.values())
            winner = min(t for t, c in votes.items() if c == top)
            for lb in labels:
                if j < len(results[lb][i].tokens) and results[lb][i].tokens[j] == winner:
                    score[lb] += 1
    return max(cands, key=lambda lb: score[lb])  # max keeps the first (smallest) on ties


def _mean(xs: list[float]) -> float | None:
    return sum(xs) / len(xs) if xs else None


def label_features(spec: SuiteSpec, res: list[ProbeResult], ref: list[ProbeResult]) -> dict[str, float | None]:
    probes = spec.probes.probes
    divs = [d for d in (probe_lp_div(e, r) for e, r in zip(res, ref)) if d is not None]
    det = [res[i].text for i, p in enumerate(probes) if kind(p.id) == "det_repeat"]
    needles = [spec.expect[p.id] not in res[i].text for i, p in enumerate(probes) if kind(p.id) == "needle_first"]
    canaries = [spec.expect[p.id] not in res[i].text for i, p in enumerate(probes) if kind(p.id) == "canary_echo"]
    if len(det) >= 2:
        a, b = det[0], det[1]
        longest = max(len(a), len(b))
        repeat = 1.0 - _common_prefix(a, b) / longest if longest else 0.0
    else:
        repeat = 0.0
    return {
        "lp_div": math.log10(LOG_EPS + sum(divs) / len(divs)) if divs else None,
        "lp_div_max": math.log10(LOG_EPS + max(divs)) if divs else None,
        "text_div": _mean([text_div(e.text, r.text) for e, r in zip(res, ref)]) or 0.0,
        "off_argmax": off_argmax(res),
        "repeat_div": repeat,
        "needle_miss": _mean([float(x) for x in needles]) or 0.0,
        "canary_miss": _mean([float(x) for x in canaries]) or 0.0,
    }


def usable(spec: SuiteSpec, results: dict[str, list]) -> Results:
    """Labels with a ProbeResult for every probe of the suite. Anything else (an Unavailable,
    a short or long list) is dropped: such a label gets no verdict."""
    n = len(spec.probes.probes)
    return {
        lb: rs for lb, rs in results.items()
        if len(rs) == n and all(isinstance(r, ProbeResult) for r in rs)
    }


def round_features(spec: SuiteSpec, results: dict[str, list]) -> dict[str, dict[str, float | None]]:
    ok = usable(spec, results)
    if not ok:
        return {}
    ref = ok[choose_reference(spec, ok)]
    feats = {lb: label_features(spec, rs, ref) for lb, rs in ok.items()}
    if len(ok) < MIN_LABELS:
        for f in feats.values():
            f.update(dict.fromkeys(REFERENCE_FEATURES))
    return feats
