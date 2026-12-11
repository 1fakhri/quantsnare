"""Scoring: weighted Brier round score, sybil split, EMA, chain weights, aggregates.

Round score for one miner (plants and controls only; targets are never scored):

    score = max(0, 1 - mean_i[ w_i * (p_i - y_i)^2 ])

with y = 1 for plants and 0 for controls; w = 3 for controls (a false accusation costs
triple) and 1 for plants. The mean is a plain mean over available items (not divided by
sum of w). A label the miner omitted counts as p = 0.5. A miner with no verdicts (None) or
an empty verdict (abstention) scores 0. p is rounded to 3 decimals first, so equal digests give equal scores. Labels in `unavailable` are excluded; labels not in
the plan are ignored. With no available plants or controls every miner scores 0.

Sybil split: miners whose non-empty verdict vectors are identical (same sha256 of the
canonical 3-decimal form) share one score equally (each gets score / group size).

Pure functions: no I/O, no chain, no network.
"""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass
from collections.abc import Collection, Mapping

from quantsnare.plan import RoundPlan
from quantsnare.protocol import Verdicts

CONTROL_WEIGHT = 3.0
FLAG_THRESHOLD = 0.6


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
            if e.role != "target" and e.label not in unavailable and (role is None or e.role == role)]


def _digest(v: Verdicts) -> str:
    canon = json.dumps({k: round(x, 3) for k, x in sorted(v.p.items())}, separators=(",", ":"))
    return hashlib.sha256(canon.encode()).hexdigest()


def round_scores(
    plan: RoundPlan,
    verdicts: Mapping[str, Verdicts | None],
    unavailable: Collection[str],
) -> dict[str, float]:
    items = _items(plan, unavailable)
    raw: dict[str, float] = {}
    for hk, v in verdicts.items():
        if v is None or not v.p or not items:
            raw[hk] = 0.0
            continue
        total = 0.0
        for e in items:
            y, w = (1.0, 1.0) if e.role == "plant" else (0.0, CONTROL_WEIGHT)
            total += w * (round(_clamp(v.p.get(e.label, 0.5)), 3) - y) ** 2
        raw[hk] = max(0.0, 1.0 - total / len(items))
    groups: dict[str, list[str]] = {}
    for hk, v in verdicts.items():
        if v is not None and v.p:
            groups.setdefault(_digest(v), []).append(hk)
    out = dict(raw)
    for members in groups.values():
        for hk in members:
            out[hk] = raw[hk] / len(members)
    return out


def ema(prev: Mapping[str, float], cur: Mapping[str, float], alpha: float = 0.3) -> dict[str, float]:
    return {hk: alpha * cur.get(hk, 0.0) + (1 - alpha) * prev.get(hk, 0.0) for hk in {*prev, *cur}}


def to_weights(ema_scores: Mapping[str, float], uid_of: Mapping[str, int]) -> dict[int, float]:
    picked = {uid_of[hk]: s for hk, s in ema_scores.items() if hk in uid_of}
    total = sum(picked.values())
    if total <= 0:
        return {}
    return {uid: s / total for uid, s in picked.items()}


def _weighted_p(label: str, verdicts: Mapping[str, Verdicts | None], weight: Mapping[str, float]) -> float | None:
    num = den = 0.0
    for hk, v in verdicts.items():
        w = weight.get(hk, 0.0)
        if v is not None and w > 0 and label in v.p:
            num += w * _clamp(v.p[label])
            den += w
    return num / den if den else None


def real_target_verdicts(
    plan: RoundPlan,
    verdicts: Mapping[str, Verdicts | None],
    plant_accuracy: Mapping[str, float],
) -> dict[str, float]:
    out: dict[str, float] = {}
    for e in plan.endpoints:
        if e.role == "target":
            p = _weighted_p(e.label, verdicts, plant_accuracy)
            if p is not None:
                out[e.provider_slug] = p
    return out


def headline(
    plan: RoundPlan,
    verdicts: Mapping[str, Verdicts | None],
    scores: Mapping[str, float],
    unavailable: Collection[str] = frozenset(),
) -> Headline:
    def flagged_pct(role: str) -> tuple[float, int]:
        items = _items(plan, unavailable, role)
        hits = sum(1 for e in items if (p := _weighted_p(e.label, verdicts, scores)) is not None and p >= FLAG_THRESHOLD)
        return (round(100.0 * hits / len(items), 1) if items else 0.0), len(items)

    caught, n_plants = flagged_pct("plant")
    false_acc, n_controls = flagged_pct("control")
    return Headline(caught, false_acc, n_plants, n_controls)
