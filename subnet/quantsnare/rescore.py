"""Recompute what a revealed round document claims, from its own plan and verdicts.

Checks every miner's score, the headline, the combined verdicts on real providers and, when the document
of the revealed round before it is given too, the moving average and the weights. It uses the validator's
own scoring.py. It can't show that the published verdicts are the ones the miners sealed.

Pure: no I/O, no chain, no network.
"""

from __future__ import annotations

from . import scoring
from .plan import RoundPlan
from .protocol import Verdicts
from .untrusted import printable

# Documents round scores, EMAs and weights to 6 decimals and combined verdicts to 4. An EMA is recomputed
# from a rounded one, and weights from rounded EMAs, so their last digits can differ.
SCORE_TOL, EMA_TOL, WEIGHT_TOL, VERDICT_TOL = 1e-6, 2e-6, 1e-5, 1e-4
MAX_MINERS = 256  # a subnet has at most 256 uids


class Malformed(ValueError):
    """The document can't be re-scored."""


def _differs(a: object, b: float, tol: float) -> bool:
    return isinstance(a, bool) or not isinstance(a, int | float) or not abs(a - b) <= tol


def check_round(doc: dict, prev: dict | None) -> tuple[list[str], bool]:
    """(what doesn't match, whether the moving average was checked). `prev` is the last revealed round
    before `doc`, or None. Malformed if `doc` or `prev` lacks what is needed."""
    try:
        plan = RoundPlan.model_validate(doc["plan"])
        unavailable = set(doc["unavailable"])
        miners = list(doc["miners"])
        if len(miners) > MAX_MINERS:
            raise ValueError("too many miners")
        by_key = {m["hotkey"]: m for m in miners}
        if len(by_key) != len(miners) or len({m["uid"] for m in miners}) != len(miners):
            raise ValueError("a miner is listed twice")
        unprobed = {hk for hk, m in by_key.items() if m.get("unprobed")}
        verdicts = {hk: Verdicts(round_id=plan.round_id, p=m["verdicts"]) if m["verdicts"] else None
                    for hk, m in by_key.items() if hk not in unprobed}
        before = None if prev is None else {m["hotkey"]: float(m["ema"]) for m in prev["miners"]}
        headline, real = doc["headline"], dict(doc["real_target_verdicts"])
    except (KeyError, TypeError, ValueError, AttributeError) as exc:
        raise Malformed(printable(f"{type(exc).__name__}: {exc}")[:200]) from None

    bad: list[str] = []

    def compare(what: str, published: object, computed: float, tol: float) -> None:
        if _differs(published, computed, tol):
            bad.append(f"{what}: published {printable(repr(published))[:40]}, recomputed {computed:.6f}")

    def name(hk: str) -> str:
        return f"uid {printable(by_key[hk]['uid'])}"

    scores = scoring.round_scores(plan, verdicts, unavailable)
    for hk, m in by_key.items():
        compare(f"{name(hk)} score", m.get("score"), scores.get(hk, 0.0), SCORE_TOL)

    if any(v is not None for v in verdicts.values()):
        head = scoring.headline(plan, verdicts, scores, unavailable)
        for field in ("caught_pct", "false_accusation_pct", "n_plants", "n_controls"):
            published = headline.get(field) if isinstance(headline, dict) else None
            compare(field, published, getattr(head, field), SCORE_TOL)
    elif headline is not None:
        bad.append("headline: published, but no miner has a verdict")

    available = plan.model_copy(update={
        "endpoints": [e for e in plan.endpoints if e.label not in unavailable]})
    combined = scoring.real_target_verdicts(available, verdicts, scores)
    for slug in sorted(set(combined) | set(real)):
        if slug in combined:
            compare(f"verdict on {printable(slug)}", real.get(slug), combined[slug], VERDICT_TOL)
        else:
            bad.append(f"verdict on {printable(slug)}: published, but no miner gave one")

    if before is None:
        return bad, False
    ema = scoring.ema({hk: v for hk, v in before.items() if hk not in unprobed}, scores)
    ema.update({hk: before.get(hk, 0.0) for hk in unprobed})
    ema = {hk: v for hk, v in ema.items() if hk in by_key}
    for hk, m in by_key.items():
        compare(f"{name(hk)} moving average", m.get("ema"), ema.get(hk, 0.0), EMA_TOL)
    if any(m.get("weight") for m in miners):  # all 0: the round set no weights
        weights = scoring.to_weights(ema, {hk: m["uid"] for hk, m in by_key.items()})
        for m in miners:
            compare(f"{name(m['hotkey'])} weight", m.get("weight"), weights.get(m["uid"], 0.0), WEIGHT_TOL)
    return bad, True
