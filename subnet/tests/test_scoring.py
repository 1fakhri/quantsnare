import math

import pytest

from quantsnare import scoring
from quantsnare.plan import N_CONTROLS, N_PLANTS, Endpoint, RoundPlan
from quantsnare.protocol import Verdicts
from quantsnare.scoring import (
    Headline,
    ema,
    headline,
    real_target_verdicts,
    round_scores,
    to_weights,
)


def _plan():
    eps = []
    n = 0
    for role, count in (("target", 5), ("control", 5), ("plant", 10)):
        for _ in range(count):
            n += 1
            eps.append(Endpoint(
                label=f"ep-{n:02d}", provider_slug=f"prov{n}", declared_quant="fp8", role=role,
                family="sampling" if role == "plant" else None,
                params={"k": 1} if role == "plant" else None,
            ))
    return RoundPlan(round_id=1, model="m", endpoints=eps, nonce_hex="00")


PLAN = _plan()
TARGETS = [e.label for e in PLAN.endpoints if e.role == "target"]
CONTROLS = [e.label for e in PLAN.endpoints if e.role == "control"]
PLANTS = [e.label for e in PLAN.endpoints if e.role == "plant"]


def V(p):
    return Verdicts(round_id=1, p=p)


def vec(plant_p, control_p, target_p=0.5):
    p = {l: plant_p for l in PLANTS}
    p.update({l: control_p for l in CONTROLS})
    p.update({l: target_p for l in TARGETS})
    return V(p)


def brier_success(p, unavailable=frozenset()):
    """S = 1 - mean[w (p - y)^2] over available plants/controls, computed independently."""
    terms = []
    for e in PLAN.endpoints:
        if e.role == "target" or e.label in unavailable:
            continue
        y, w = (1.0, 1.0) if e.role == "plant" else (0.0, 3.0)
        terms.append(w * (p.get(e.label, 0.5) - y) ** 2)
    return (1 - sum(terms) / len(terms)) if terms else None


def expected(p, unavailable=frozenset()):
    """Skill score max(0, (S - S0) / (1 - S0)), S0 = S with every p = 0.5."""
    s = brier_success(p, unavailable)
    if s is None:
        return 0.0
    s0 = brier_success({}, unavailable)
    return max(0.0, (s - s0) / (1 - s0))


def test_perfect_miner_scores_one():
    assert round_scores(PLAN, {"a": vec(1.0, 0.0)}, set())["a"] == pytest.approx(1.0)


def test_false_accusation_costs_triple():
    # same error size (0.4) on one control vs one plant
    base = {l: 1.0 for l in PLANTS} | {l: 0.0 for l in CONTROLS}
    fa = dict(base, **{CONTROLS[0]: 0.4})
    miss = dict(base, **{PLANTS[0]: 0.6})
    s = round_scores(PLAN, {"fa": V(fa), "miss": V(miss)}, set())
    assert s["fa"] == pytest.approx(expected(fa))
    assert s["miss"] == pytest.approx(expected(miss))
    assert (1 - s["fa"]) == pytest.approx(3 * (1 - s["miss"]))


def test_missing_miner_scores_zero():
    s = round_scores(PLAN, {"a": vec(1.0, 0.0), "off": None}, set())
    assert s["off"] == 0.0
    assert s["a"] > 0.9


def test_empty_verdicts_score_zero_and_are_not_grouped():
    empty = V({})
    s = round_scores(PLAN, {"e1": empty, "e2": empty, "a": vec(1.0, 0.0), "b": vec(0.9, 0.1)}, set())
    assert s["e1"] == s["e2"] == 0.0
    # empties do not dilute honest miners
    assert s["a"] == pytest.approx(expected(vec(1.0, 0.0).p))
    assert s["b"] == pytest.approx(expected(vec(0.9, 0.1).p))


def test_unavailable_endpoints_excluded():
    un = {PLANTS[0], CONTROLS[0], "ep-99"}
    p = {l: 1.0 for l in PLANTS} | {l: 0.0 for l in CONTROLS}
    p[PLANTS[0]] = 0.0  # catastrophic on an unavailable label: must not matter
    p[CONTROLS[0]] = 1.0
    s = round_scores(PLAN, {"a": V(p)}, un)["a"]
    assert s == pytest.approx(expected(p, un))
    assert s == pytest.approx(1.0)


def test_all_unavailable_scores_zero():
    un = set(PLANTS) | set(CONTROLS)
    assert round_scores(PLAN, {"a": vec(1.0, 0.0), "b": None}, un) == {"a": 0.0, "b": 0.0}


def test_omitted_label_counts_as_half():
    p = {l: 1.0 for l in PLANTS} | {l: 0.0 for l in CONTROLS}
    del p[PLANTS[3]]
    del p[CONTROLS[2]]
    s = round_scores(PLAN, {"a": V(p)}, set())["a"]
    assert s == pytest.approx(expected(p))
    full = dict(p, **{PLANTS[3]: 0.5, CONTROLS[2]: 0.5})
    assert s == pytest.approx(expected(full))


def test_extra_labels_ignored():
    p = vec(0.9, 0.1).p
    s0 = round_scores(PLAN, {"a": V(p)}, set())["a"]
    s1 = round_scores(PLAN, {"a": V(dict(p, **{"ep-77": 1.0}))}, set())["a"]
    assert s0 == s1


def test_score_clipped_at_zero():
    assert round_scores(PLAN, {"a": vec(0.0, 1.0)}, set())["a"] == 0.0


def test_identical_vectors_split_score():
    one = round_scores(PLAN, {"x": vec(0.9, 0.1)}, set())["x"]
    s = round_scores(PLAN, {f"s{i}": vec(0.9, 0.1) for i in range(5)}, set())
    for v in s.values():
        assert v == pytest.approx(one / 5)
    # distinct vector alongside is unaffected
    s2 = round_scores(PLAN, {"s0": vec(0.9, 0.1), "s1": vec(0.9, 0.1), "d": vec(0.8, 0.2)}, set())
    assert s2["s0"] == pytest.approx(one / 2)
    assert s2["d"] == pytest.approx(expected(vec(0.8, 0.2).p))


def test_identical_means_same_at_three_decimals():
    a = V({l: 0.9001 for l in PLANTS} | {l: 0.1 for l in CONTROLS})
    b = V({l: 0.9004 for l in PLANTS} | {l: 0.1 for l in CONTROLS})
    s = round_scores(PLAN, {"a": a, "b": b}, set())
    assert s["a"] == pytest.approx(s["b"])
    assert s["a"] == pytest.approx(expected({k: round(x, 3) for k, x in a.p.items()}) / 2)


def test_always_clean_scores_below_reference():
    ref = round_scores(PLAN, {"ref": vec(0.9, 0.1), "clean": vec(0.05, 0.05)}, set())
    assert ref["ref"] > ref["clean"]
    assert ref["ref"] == pytest.approx(expected(vec(0.9, 0.1).p))
    assert ref["ref"] > 0.8
    assert ref["clean"] == 0.0


def test_zero_effort_miners_score_zero():
    s0 = brier_success({})
    assert s0 == pytest.approx(1 - (10 * 0.25 + 5 * 0.75) / 15)
    got = round_scores(PLAN, {
        "const": V({l: 0.5 for l in PLANTS + CONTROLS + TARGETS}),
        "junk": V({"zz": 0.5}),
        "junk2": V({"zz": 0.9, "yy": 0.1}),
        "clean": vec(0.05, 0.05),
    }, set())
    assert got == {"const": 0.0, "junk": 0.0, "junk2": 0.0, "clean": 0.0}


def test_reference_like_skill_value():
    p = vec(0.9, 0.1).p
    s = 1 - (10 * 0.1**2 + 5 * 3 * 0.1**2) / 15
    s0 = 1 - (10 * 0.25 + 5 * 3 * 0.25) / 15
    assert round_scores(PLAN, {"r": V(p)}, set())["r"] == pytest.approx((s - s0) / (1 - s0))
    assert round_scores(PLAN, {"r": V(p)}, set())["r"] == pytest.approx(expected(p))


def test_sybil_digest_ignores_targets_and_extra_keys():
    base = vec(0.9, 0.1).p
    a = V(dict(base))
    b = V(dict(base, **{TARGETS[0]: 0.99, "zz": 0.3}))
    c = V({k: v for k, v in base.items() if k not in TARGETS})
    one = round_scores(PLAN, {"x": a}, set())["x"]
    s = round_scores(PLAN, {"a": a, "b": b, "c": c}, set())
    for v in s.values():
        assert v == pytest.approx(one / 3)


def test_sybil_digest_omitted_equals_half():
    base = vec(0.9, 0.1).p
    half = dict(base, **{PLANTS[0]: 0.5})
    omitted = {k: v for k, v in base.items() if k != PLANTS[0]}
    s = round_scores(PLAN, {"a": V(half), "b": V(omitted)}, set())
    assert s["a"] == s["b"] == pytest.approx(expected(half) / 2)


def test_targets_never_scored():
    a = round_scores(PLAN, {"m": vec(0.9, 0.1, target_p=0.0)}, set())
    b = round_scores(PLAN, {"m": vec(0.9, 0.1, target_p=1.0)}, set())
    assert a == b


def test_defensive_clamp():
    p = vec(0.9, 0.1).model_copy(update={"p": {**vec(0.9, 0.1).p, PLANTS[0]: 7.0, CONTROLS[0]: -3.0}})
    s = round_scores(PLAN, {"a": p}, set())["a"]
    clamped = dict(p.p, **{PLANTS[0]: 1.0, CONTROLS[0]: 0.0})
    assert s == pytest.approx(expected(clamped))
    nan = vec(0.9, 0.1).model_copy(update={"p": {**vec(0.9, 0.1).p, PLANTS[0]: math.nan}})
    assert 0.0 <= round_scores(PLAN, {"a": nan}, set())["a"] <= 1.0


def test_ema_ramp_and_decay():
    out = ema({"old": 0.8, "both": 0.5}, {"new": 1.0, "both": 1.0})
    assert out["new"] == pytest.approx(0.3 * 1.0)
    assert out["old"] == pytest.approx(0.7 * 0.8)
    assert out["both"] == pytest.approx(0.3 * 1.0 + 0.7 * 0.5)
    assert list(out) == ["old", "both", "new"]
    assert ema({"a": 1.0}, {"a": 0.0}, alpha=0.5)["a"] == pytest.approx(0.5)


def test_to_weights_normalises_and_filters():
    w = to_weights({"a": 0.3, "b": 0.1, "val": 9.0}, {"a": 1, "b": 2})
    assert w == {1: pytest.approx(0.75), 2: pytest.approx(0.25)}


def test_to_weights_zero_sum_empty():
    assert to_weights({"a": 0.0, "b": 0.0}, {"a": 1, "b": 2}) == {}
    assert to_weights({"x": 1.0}, {"a": 1}) == {}
    assert to_weights({}, {}) == {}


def test_real_target_verdicts_weighting():
    t0, t1 = TARGETS[0], TARGETS[1]
    verdicts = {
        "a": V({t0: 1.0, t1: 0.2}),
        "b": V({t0: 0.0}),
        "zero": V({t0: 1.0, t1: 1.0}),  # weight 0: ignored
        "off": None,
        "unknown": V({t0: 1.0}),  # not in plant_accuracy: ignored
    }
    acc = {"a": 0.75, "b": 0.25, "zero": 0.0, "off": 0.9}
    out = real_target_verdicts(PLAN, verdicts, acc)
    slug = {e.label: e.provider_slug for e in PLAN.endpoints}
    assert out[slug[t0]] == pytest.approx((0.75 * 1.0 + 0.25 * 0.0) / 1.0)
    assert out[slug[t1]] == pytest.approx(0.2)
    assert set(out) == {slug[t0], slug[t1]}  # no contributors: omitted


def test_headline_thresholds_and_counts():
    # label thresholds at exactly 0.6 count; 0.59 does not
    p = {l: 0.6 for l in PLANTS[:4]} | {l: 0.59 for l in PLANTS[4:]}
    p |= {CONTROLS[0]: 0.6} | {l: 0.1 for l in CONTROLS[1:]}
    h = headline(PLAN, {"a": V(p)}, {"a": 1.0})
    assert h == Headline(caught_pct=40.0, false_accusation_pct=20.0, n_plants=10, n_controls=5)


def test_headline_score_weighted_and_excludes_zero_scores():
    l = PLANTS[0]
    verdicts = {"good": V({l: 1.0}), "meh": V({l: 0.0}), "bad": V({l: 0.0})}
    h = headline(PLAN, verdicts, {"good": 0.75, "meh": 0.25, "bad": 0.0})
    assert h.caught_pct == 10.0  # 0.75 >= 0.6 on 1 of 10 plants
    h2 = headline(PLAN, verdicts, {"good": 0.25, "meh": 0.75, "bad": 0.0})
    assert h2.caught_pct == 0.0


def test_headline_rounding_and_no_scorers():
    h = headline(PLAN, {"a": V({})}, {"a": 0.0})
    assert h == Headline(0.0, 0.0, 10, 5)


def test_headline_respects_unavailable_counts():
    un = set(PLANTS[3:]) | {CONTROLS[0]}
    p = {PLANTS[0]: 1.0}
    h = headline(PLAN, {"a": V(p)}, {"a": 1.0}, un)
    assert h == Headline(caught_pct=33.3, false_accusation_pct=0.0, n_plants=3, n_controls=4)


def test_real_target_verdicts_pools_shared_slug():
    t0, t1, t2 = TARGETS[:3]
    plan = PLAN.model_copy(deep=True)
    for e in plan.endpoints:
        if e.label in (t0, t1):
            e.provider_slug = "shared"
    out = real_target_verdicts(plan, {"a": V({t0: 1.0, t1: 0.0}), "b": V({t1: 0.5})}, {"a": 0.5, "b": 0.5})
    # pooled over both labels and both miners: (0.5*1 + 0.5*0 + 0.5*0.5) / 1.5
    assert out["shared"] == pytest.approx(0.75 / 1.5)
    assert t2 not in out and len(out) == 1


def test_headline_counts_five_sybils_as_one_miner():
    one = round_scores(PLAN, {"x": vec(0.9, 0.1)}, set())["x"]
    sy = {f"s{i}": vec(0.9, 0.1) for i in range(5)}
    scores = round_scores(PLAN, {**sy, "honest": vec(0.0, 1.0, 0.5)}, set())
    scores["honest"] = one  # equal-weight single rival, opposite opinion
    verdicts = {**sy, "honest": vec(0.1, 0.9)}
    assert sum(scores[k] for k in sy) == pytest.approx(one)
    h = headline(PLAN, verdicts, scores)
    # sybils (total weight one) tie the lone rival: network p = 0.5 -> nothing flagged
    assert h.caught_pct == 0.0 and h.false_accusation_pct == 0.0


# ---- can this round tell a detector from a constant answer? ----------------------------------------

def sized_plan(plants: int, controls: int) -> RoundPlan:
    roles = ["plant"] * plants + ["control"] * controls + ["target"] * 5
    return RoundPlan(round_id=1, model="m", nonce_hex="00", endpoints=[
        Endpoint(label=f"ep-{i:02d}", provider_slug="x", declared_quant="fp8", role=role,
                 family="f" if role == "plant" else None, params=None)
        for i, role in enumerate(roles, 1)])


def constant(plan, p):
    v = Verdicts(round_id=1, p={e.label: p for e in plan.endpoints})
    return scoring.round_scores(plan, {"m": v}, set())["m"]


def test_the_minimums_are_where_a_constant_answer_stops_paying():
    """"All clean" (0 to 0.1; the demo miner says 0.05) and "all flagged" earn 0 in every round that
    counts, and something just below."""
    for plants in range(scoring.MIN_PLANTS, N_PLANTS + 1):
        for controls in range(scoring.MIN_CONTROLS, N_CONTROLS + 1):
            plan = sized_plan(plants, controls)
            assert scoring.can_tell_detectors(plan, set())
            assert [constant(plan, p) for p in (0, 0.05, 0.1, 0.9, 0.95, 1)] == [0] * 6
    fewer = sized_plan(scoring.MIN_PLANTS - 1, N_CONTROLS)
    assert constant(fewer, 0.1) > 0 and not scoring.can_tell_detectors(fewer, set())
    fewer = sized_plan(N_PLANTS, scoring.MIN_CONTROLS - 1)
    assert constant(fewer, 1) > 0 and not scoring.can_tell_detectors(fewer, set())


def test_only_available_endpoints_count_toward_the_minimums():
    plan = sized_plan(N_PLANTS, N_CONTROLS)
    plants = [e.label for e in plan.endpoints if e.role == "plant"]
    targets = [e.label for e in plan.endpoints if e.role == "target"]
    spare = N_PLANTS - scoring.MIN_PLANTS
    assert scoring.can_tell_detectors(plan, {*plants[:spare], *targets})
    assert not scoring.can_tell_detectors(plan, plants[:spare + 1])
