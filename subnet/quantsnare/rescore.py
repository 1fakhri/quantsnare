"""Recompute what a revealed round document claims, from its own plan and verdicts.

Checks every miner's score, the headline, the combined verdicts on real providers, the moving average and
the weights, with the validator's own scoring.py. Taken on trust, because only the validator saw them: that
the verdicts are the ones the miners sealed, which endpoints were unavailable, and which miners were not
probed.

The validator saves its averages just before it publishes a round. If that publication fails, the round is
listed as failed but the average has moved, and the next round can't be recomputed: an honest MISMATCH.

Pure: no I/O, no chain, no network.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

from . import scoring
from .plan import RoundPlan
from .protocol import Verdicts
from .untrusted import printable

# Documents round scores, EMAs and weights to 6 decimals and combined verdicts to 4. An EMA is recomputed
# from a rounded one, and weights from rounded EMAs, so their last digits can differ.
SCORE_TOL, EMA_TOL, WEIGHT_TOL, VERDICT_TOL = 1e-6, 2e-6, 1e-5, 1e-4
MIN_EMA_SUM = 0.2  # below it, rounding an EMA to 6 decimals can move a weight by more than WEIGHT_TOL
MAX_MINERS = 256  # a subnet has at most 256 uids


class Malformed(ValueError):
    """The document can't be re-scored."""


@dataclass
class Check:
    bad: list[str] = field(default_factory=list)  # published figures that don't follow
    unchecked: list[str] = field(default_factory=list)  # what this could not check, and why
    notes: list[str] = field(default_factory=list)
    did: list[str] = field(default_factory=list)  # what was recomputed


def _number(v: object) -> float | None:
    """v as a finite float, or None."""
    if isinstance(v, bool) or not isinstance(v, int | float):
        return None
    try:
        return float(v) if math.isfinite(v) else None
    except OverflowError:
        return None


def _miners(doc: dict) -> dict[str, dict]:
    miners = list(doc["miners"])
    if not 0 < len(miners) <= MAX_MINERS:
        raise ValueError(f"{len(miners)} miners")
    by_key = {m["hotkey"]: m for m in miners}
    uids = {m["uid"] for m in miners}
    if not all(type(u) is int and 0 <= u < 65536 for u in uids):
        raise ValueError("a uid is not a number")
    if len(by_key) != len(miners) or len(uids) != len(miners):
        raise ValueError("a miner is listed twice")
    return by_key


def _averages(doc: dict) -> dict[str, float] | None:
    """hotkey -> average, or None for a document from before averages were published (rounds 1 and 2)."""
    if not any("ema" in m for m in _miners(doc).values()):
        return None
    out = {hk: _number(m.get("ema")) for hk, m in _miners(doc).items()}
    if any(v is None for v in out.values()):
        raise ValueError("a moving average is not a number")
    return out


def check_round(doc: dict, prev: dict | None, *, first: bool = False) -> Check:
    """`prev` is the last revealed round before `doc` on the same chain. Without it, `first` says that there
    was none, so that every average started at 0; otherwise averages and weights are left unchecked.
    Malformed if `doc` or `prev` lacks what is needed."""
    try:
        plan = RoundPlan.model_validate(doc["plan"])
        unavailable = set(doc["unavailable"])
        by_key = _miners(doc)
        unprobed = {hk for hk, m in by_key.items() if m.get("unprobed")}
        verdicts = {hk: Verdicts(round_id=plan.round_id, p=m["verdicts"]) if m["verdicts"] else None
                    for hk, m in by_key.items() if hk not in unprobed}
        before = _averages(prev) if prev is not None else {} if first else None
        headline, real = doc["headline"], dict(doc["real_target_verdicts"])
    except (KeyError, TypeError, ValueError, AttributeError, OverflowError) as exc:
        raise Malformed(printable(f"{type(exc).__name__}: {exc}")[:200]) from None

    out = Check(did=["scores", "headline"])

    def compare(what: str, published: object, computed: float, tol: float) -> None:
        if (n := _number(published)) is None or abs(n - computed) > tol:
            shown = printable(repr(published) if not isinstance(published, int) else str(published)[:40])
            out.bad.append(f"{what}: published {shown[:40]}, recomputed {computed:.6f}")

    def name(hk: str) -> str:
        return f"uid {by_key[hk]['uid']}"

    if plan.round_id != doc.get("id"):
        out.bad.append(f"the plan is for round {plan.round_id}")
    if not scoring.can_tell_detectors(plan, unavailable):
        out.bad.append("too few plants or controls were available for the round to be scored")

    scores = scoring.round_scores(plan, verdicts, unavailable)
    for hk, m in by_key.items():
        compare(f"{name(hk)} score", m.get("score"), scores.get(hk, 0.0), SCORE_TOL)

    answered = any(v is not None for v in verdicts.values())
    if answered or headline is not None:  # without an answer, null and an all-zero headline are both right
        head = scoring.headline(plan, verdicts, scores, unavailable)
        for key in ("caught_pct", "false_accusation_pct", "n_plants", "n_controls"):
            published = headline.get(key) if isinstance(headline, dict) else None
            compare(key, published, getattr(head, key), SCORE_TOL)

    available = plan.model_copy(update={
        "endpoints": [e for e in plan.endpoints if e.label not in unavailable]})
    combined = scoring.real_target_verdicts(available, verdicts, scores)
    for slug in sorted(set(combined) | set(real)):
        if slug in combined:
            compare(f"verdict on {printable(slug)}", real.get(slug), combined[slug], VERDICT_TOL)
        else:
            out.bad.append(f"verdict on {printable(slug)}: published, but no miner gave one")

    if not any("ema" in m or "weight" in m for m in by_key.values()):
        out.unchecked.append("moving averages and weights (the document has none)")
        return out
    if before is None:
        out.unchecked.append("moving averages and weights (the averages of the round before could not be read)")
        return out
    if gone := len(set(before) - set(by_key)):
        out.notes.append(f"{gone} miner(s) of the round before are no longer listed")
    ema = scoring.ema({hk: v for hk, v in before.items() if hk not in unprobed}, scores)
    ema.update({hk: before.get(hk, 0.0) for hk in unprobed})
    ema = {hk: v for hk, v in ema.items() if hk in by_key}
    for hk, m in by_key.items():
        compare(f"{name(hk)} moving average", m.get("ema"), ema.get(hk, 0.0), EMA_TOL)
    out.did.append("moving averages")

    published = [_number(m.get("weight")) for m in by_key.values()]
    if all(w == 0 for w in published):
        if sum(ema.values()) > 0:
            out.unchecked.append("weights (the document says none were set)")
    elif sum(ema.values()) < MIN_EMA_SUM and None not in published:
        out.unchecked.append("weights (the averages are too small to recompute them)")
    else:
        weights = scoring.to_weights(ema, {hk: m["uid"] for hk, m in by_key.items()})
        for hk, m in by_key.items():
            compare(f"{name(hk)} weight", m.get("weight"), weights.get(m["uid"], 0.0), WEIGHT_TOL)
        out.did.append("weights")
    return out
