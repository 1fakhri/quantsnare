"""Scoring: Brier skill score vs a coin-flip baseline, sybil split, EMA, chain weights.

For one miner, over available plants (y=1, w=1) and controls (y=0, w=3; reference-grade
endpoints only, see plan.CLEAN_QUANTS); targets are never scored:

    S      = 1 - mean_i[ w_i * (p_i - y_i)^2 ]       (omitted label counts as p = 0.5)
    S0     = the same S with every p = 0.5            (depends only on the item counts)
    score  = max(0, (S - S0) / (1 - S0))

So a constant 0.5, junk keys, or always-clean earn 0, and a perfect miner earns 1.
None or empty verdicts score 0; labels in `unavailable` are excluded; labels not in the
plan are ignored; with no items (or 1 - S0 = 0) every miner scores 0. p is clamped and
rounded to 3 decimals first. That holds only with enough available plants and controls: a round
below MIN_PLANTS or MIN_CONTROLS is not scored at all (can_tell_detectors).

Sybil split: miners whose scored-label vectors are identical (sha256 of the available
plant and control values at 3 decimals, 0.5 for omitted, sorted by label) share one
score equally (score / group size). Target values and extra keys do not affect grouping.

Pure functions: no I/O, no chain, no network.
"""

from __future__ import annotations

import hashlib
import json
import math
from collections.abc import Collection, Mapping
from dataclasses import dataclass

from quantsnare.plan import RoundPlan
from quantsnare.protocol import Verdicts

CONTROL_WEIGHT = 3.0
FLAG_THRESHOLD = 0.6
# The fewest available endpoints with which a round can tell a detector from a constant answer, out of
# the 10 plants and 5 controls a plan has. Replaying rounds 11-21 with every subset of their plants, the
# always-clean miner (p = 0.05) earns up to 0.99 with none, 0.22 with 5 and 0.09 with 6, and 0 from 7
# on; the fewest a published round had is 8. With 1 control "all flagged" still earns 0.16, with 2 nothing.
MIN_PLANTS, MIN_CONTROLS = 7, 2


@dataclass(frozen=True)
class Headline:
    caught_pct: float
    false_accusation_pct: float
    n_plants: int
    n_controls: int


def _clamp(x: float) -> float:
    return 0.5 if math.isnan(x) else min(1.0, max(0.0, x))


def _items(plan: RoundPlan, unavailable: Collection[str], role: str | None = None):
    return [e for e in plan.endpoints
            if e.role != "target" and e.label not in unavailable
            and (role is None or e.role == role)]


def can_tell_detectors(plan: RoundPlan, unavailable: Collection[str]) -> bool:
    """Whether enough plants and controls are available for the scores to mean anything."""
    return (len(_items(plan, unavailable, "plant")) >= MIN_PLANTS
            and len(_items(plan, unavailable, "control")) >= MIN_CONTROLS)


def _value(v: Verdicts, label: str) -> float:
    return round(_clamp(v.p.get(label, 0.5)), 3)


def _digest(v: Verdicts, items) -> str:
    pairs = [[e.label, _value(v, e.label)] for e in sorted(items, key=lambda e: e.label)]
    canon = json.dumps(pairs, separators=(",", ":"))
    return hashlib.sha256(canon.encode()).hexdigest()


def _brier_success(values: list[tuple[float, str]]) -> float:
    total = sum(
        (1.0 if role == "plant" else CONTROL_WEIGHT) * (p - (1.0 if role == "plant" else 0.0)) ** 2
        for p, role in values
    )
    return 1.0 - total / len(values)


def round_scores(
    plan: RoundPlan,
    verdicts: Mapping[str, Verdicts | None],
    unavailable: Collection[str],
) -> dict[str, float]:
    items = _items(plan, unavailable)
    s0 = _brier_success([(0.5, e.role) for e in items]) if items else 1.0
    raw: dict[str, float] = {}
    for hk, v in verdicts.items():
        if v is None or not v.p or not items or 1.0 - s0 <= 0:
            raw[hk] = 0.0
            continue
        s = _brier_success([(_value(v, e.label), e.role) for e in items])
        raw[hk] = max(0.0, (s - s0) / (1.0 - s0))
    groups: dict[str, list[str]] = {}
    for hk, v in verdicts.items():
        if v is not None and v.p:
            groups.setdefault(_digest(v, items), []).append(hk)
    out = dict(raw)
    for members in groups.values():
        for hk in members:
            out[hk] = raw[hk] / len(members)
    return out


def ema(
    prev: Mapping[str, float], cur: Mapping[str, float], alpha: float = 0.3
) -> dict[str, float]:
    return {
        hk: alpha * cur.get(hk, 0.0) + (1 - alpha) * prev.get(hk, 0.0)
        for hk in dict.fromkeys([*prev, *cur])
    }


def to_weights(ema_scores: Mapping[str, float], uid_of: Mapping[str, int]) -> dict[int, float]:
    picked = {uid_of[hk]: s for hk, s in ema_scores.items() if hk in uid_of}
    total = sum(picked.values())
    if total <= 0:
        return {}
    return {uid: s / total for uid, s in picked.items()}


def _weighted_p(
    labels: list[str],
    verdicts: Mapping[str, Verdicts | None],
    weight: Mapping[str, float],
) -> float | None:
    num = den = 0.0
    for hk, v in verdicts.items():
        w = weight.get(hk, 0.0)
        if v is None or w <= 0:
            continue
        for label in labels:
            if label in v.p:
                num += w * _clamp(v.p[label])
                den += w
    return num / den if den else None


def real_target_verdicts(
    plan: RoundPlan,
    verdicts: Mapping[str, Verdicts | None],
    plant_accuracy: Mapping[str, float],
) -> dict[str, float]:
    by_slug: dict[str, list[str]] = {}
    for e in plan.endpoints:
        if e.role == "target":
            by_slug.setdefault(e.provider_slug, []).append(e.label)
    out: dict[str, float] = {}
    for slug, labels in by_slug.items():
        p = _weighted_p(labels, verdicts, plant_accuracy)
        if p is not None:
            out[slug] = p
    return out


def headline(
    plan: RoundPlan,
    verdicts: Mapping[str, Verdicts | None],
    scores: Mapping[str, float],
    unavailable: Collection[str] = frozenset(),
) -> Headline:
    def flagged_pct(role: str) -> tuple[float, int]:
        items = _items(plan, unavailable, role)
        hits = sum(
            1 for e in items
            if (p := _weighted_p([e.label], verdicts, scores)) is not None and p >= FLAG_THRESHOLD
        )
        return (round(100.0 * hits / len(items), 1) if items else 0.0), len(items)

    caught, n_plants = flagged_pct("plant")
    false_acc, n_controls = flagged_pct("control")
    return Headline(caught, false_acc, n_plants, n_controls)
