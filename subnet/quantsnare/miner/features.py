"""Feature extraction for the reference detector: pure functions of (suite spec, responses).

Every feature is "bigger = more suspicious". Logprob features return None when the data they
need is missing (no logprobs, or no position where the logprobs are trustworthy); the combiner
then substitutes a neutral value (see reference.py). With fewer than MIN_LABELS usable labels
the reference choice is meaningless (2 disagreeing labels: who is the reference?), so the
reference-relative features (REFERENCE_FEATURES) are None, i.e. neutral, for all.

References (v2). The miner cannot see which label is which provider, so "the reference" is a
consensus: labels are ranked by how often their ref_lp tokens match the cross-endpoint
per-position majority (rank_references), and each label is compared with the first N_REFS
ranked labels other than itself. Every reference-relative feature is a median over those
references, so one odd reference (a mutated or nondeterministic endpoint that happens to agree on
tokens) moves no clean label's verdict. v1 used the single top label, and a different suite
could crown a different, odd reference: the main source of verdict variance across suites.
A label whose logprobs contain an impossible value (non-finite, or above 0) is never a
reference.

Returned logprobs are untrusted input. Finite values are clamped to [LP_FLOOR, 0] (a logprob
above 0 is impossible; clamping keeps exp() bounded); non-finite entries (nan, +-inf) are
dropped from their list, and a list left empty makes the position invalid.

A logprob position is *valid* when the generated token appears in its own (cleaned) top-5 list
and that list is not an exact copy of the previous position's list. Some providers return stale
lists (one fp8 provider repeats the previous list for speculatively accepted tokens); those
positions say nothing about the distribution and are skipped everywhere.

The divergence features are log10(LOG_EPS + x): raw divergences are heavy-tailed (clean ~0.01,
truncation ~10) and a linear combiner needs them on a log scale.
"""

from __future__ import annotations

import logging
import math
import statistics
from collections import Counter
from typing import TYPE_CHECKING

from ..protocol import ProbeResult

if TYPE_CHECKING:
    from .reference import SuiteSpec

FEATURES = (
    "lp_div",  # log10(eps + median over references of the mean per-probe divergence)
    "lp_div_max",  # log10(eps + max over probes of the median-over-references divergence): per-call swaps
    "lp_tail",  # log10(eps + median over references of the mean |logprob gap| of shared top-k tokens)
    "text_div",  # median over references of the mean over probes of 1 - common-prefix / shorter length
    "off_argmax",  # share of valid positions whose token is not the endpoint's own top-1
    "needle_miss",  # share of needle probes whose answer lacks the needle
    "canary_miss",  # share of canary probes whose answer lacks the canary code
)
LP_FEATURES = frozenset({"lp_div", "lp_div_max", "lp_tail", "off_argmax"})
REFERENCE_FEATURES = ("lp_div", "lp_div_max", "lp_tail", "text_div")  # relative to the references
MIN_LABELS = 3
N_REFS = 5
KINDS = ("canary_echo", "needle_first", "det_repeat", "ref_lp")
LP_FLOOR = -30.0
LOG_EPS = 1e-3
LP_IMPOSSIBLE = 1e-3  # a returned logprob above this is malformed (a logprob is <= 0)

Results = dict[str, list[ProbeResult]]
log = logging.getLogger("quantsnare.miner.features")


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


def tail_diff(a: list[tuple[str, float]], b: list[tuple[str, float]]) -> float | None:
    """Mean |logprob gap| over the tokens both top-k lists hold. Unlike the divergence it weighs
    the low-probability tail as much as the top token, and that is where lower precision shows:
    rounding noise in the logits shifts every log-probability, not just the likely ones.
    None when the lists share no token."""
    da, db = _lp(a), _lp(b)
    shared = sorted(da.keys() & db.keys())
    if not shared:
        return None
    return sum(abs(da[t] - db[t]) for t in shared) / len(shared)


def _common_prefix(a, b) -> int:
    n = 0
    for x, y in zip(a, b):
        if x != y:
            break
        n += 1
    return n


def _aligned(e: ProbeResult, r: ProbeResult) -> list[int]:
    """Positions whose context is identical (token prefixes agree) and valid in both results.
    Position 0 always shares the context (the prompt)."""
    lcp = _common_prefix(e.tokens, r.tokens)
    return [j for j in range(lcp + 1) if _valid(e, j) and _valid(r, j)]


def probe_lp_div(e: ProbeResult, r: ProbeResult) -> float | None:
    """Mean divergence over aligned positions (see _aligned)."""
    vals = [jeffreys(e.logprobs[j], r.logprobs[j]) for j in _aligned(e, r)]
    return sum(vals) / len(vals) if vals else None


def probe_lp_tail(e: ProbeResult, r: ProbeResult) -> float | None:
    """Mean tail_diff over aligned positions."""
    vals = [d for d in (tail_diff(e.logprobs[j], r.logprobs[j]) for j in _aligned(e, r)) if d is not None]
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


def _impossible(results: list[ProbeResult]) -> bool:
    for r in results:
        for pos in r.logprobs:
            for _, lp in pos:
                lp = float(lp)
                if not math.isfinite(lp) or lp > LP_IMPOSSIBLE:
                    return True
    return False


def rank_references(spec: SuiteSpec, results: Results) -> list[str]:
    """Reference candidates, best first: by how many ref_lp tokens agree with the cross-endpoint
    per-position majority. At temperature 0 the generated token is the endpoint's top-1 choice;
    it is used instead of the argmax of the returned list because some providers return stale
    lists. Candidates must have logprobs on every ref_lp probe when any label does, and never
    carry an impossible logprob. Ties go to the smallest label."""
    labels = sorted(results)
    idx = [i for i, p in enumerate(spec.probes.probes) if kind(p.id) == "ref_lp"]
    sane = [lb for lb in labels if not _impossible(results[lb])]
    with_lp = [lb for lb in sane if all(results[lb][i].logprobs for i in idx)]
    cands = with_lp or sane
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
    return sorted(cands, key=lambda lb: (-score[lb], lb))


def choose_reference(spec: SuiteSpec, results: Results) -> str:
    """The single best-ranked reference (v1's reference; kept for callers and tests)."""
    ranked = rank_references(spec, results)
    return ranked[0] if ranked else min(results)


def references_for(label: str, ranked: list[str]) -> list[str]:
    """The first N_REFS ranked labels other than `label`: a label is never its own reference."""
    return [lb for lb in ranked if lb != label][:N_REFS]


def _mean(xs: list[float]) -> float | None:
    return sum(xs) / len(xs) if xs else None


def _median(xs: list[float]) -> float | None:
    return statistics.median(xs) if xs else None


def _log(x: float | None) -> float | None:
    return None if x is None else math.log10(LOG_EPS + x)


def reference_features(res: list[ProbeResult], refs: list[list[ProbeResult]]) -> dict[str, float | None]:
    """The REFERENCE_FEATURES of one label against its references (medians over references)."""
    if not refs:
        return dict.fromkeys(REFERENCE_FEATURES)
    n = len(res)
    div = [[probe_lp_div(res[i], ref[i]) for i in range(n)] for ref in refs]  # [ref][probe]
    tail = [[probe_lp_tail(res[i], ref[i]) for i in range(n)] for ref in refs]
    per_probe = [_median([d[i] for d in div if d[i] is not None]) for i in range(n)]
    return {
        "lp_div": _log(_median([m for m in (_mean([x for x in d if x is not None]) for d in div) if m is not None])),
        "lp_div_max": _log(max((x for x in per_probe if x is not None), default=None)),
        "lp_tail": _log(_median([m for m in (_mean([x for x in t if x is not None]) for t in tail) if m is not None])),
        "text_div": _median([_mean([text_div(e.text, r.text) for e, r in zip(res, ref)]) or 0.0 for ref in refs]),
    }


def label_features(spec: SuiteSpec, res: list[ProbeResult], refs: list[list[ProbeResult]]) -> dict[str, float | None]:
    probes = spec.probes.probes
    needles = [spec.expect[p.id] not in res[i].text for i, p in enumerate(probes) if kind(p.id) == "needle_first"]
    canaries = [spec.expect[p.id] not in res[i].text for i, p in enumerate(probes) if kind(p.id) == "canary_echo"]
    return {
        **reference_features(res, refs),
        "off_argmax": off_argmax(res),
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
    few = len(ok) < MIN_LABELS
    ranked = [] if few else rank_references(spec, ok)
    if not few and not ranked:
        log.warning("no label qualifies as a reference (all %d carry impossible logprobs): "
                    "reference-relative features are neutral this round", len(ok))
    return {lb: label_features(spec, rs, [ok[x] for x in references_for(lb, ranked)]) for lb, rs in ok.items()}
