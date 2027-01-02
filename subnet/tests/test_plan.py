import hashlib
import json
import random
from pathlib import Path

import pytest

from quantsnare.plan import (
    CLEAN_QUANTS,
    Endpoint,
    RoundPlan,
    canonical_json,
    make_plan,
    plan_hash,
)
from quantsnare.types import ProviderInfo

FIX = Path(__file__).parent / "fixtures"

REGISTRY = [
    ProviderInfo("cerebras", "Cerebras", "fp16", True),
    ProviderInfo("together", "Together", "fp8", False),
    ProviderInfo("fireworks", "Fireworks", "fp8", False),
    ProviderInfo("deepinfra", "DeepInfra", "fp4", False),
    ProviderInfo("novita", "Novita", "fp8", False),
]


class Fam:
    def __init__(self, name):
        self.name = name

    def sample_params(self, rng):
        return {"k": rng.randint(0, 9)}

    def apply(self, request, params):
        return request


FAMILIES = [Fam("system_prompt"), Fam("sampling")]


def _plan(seed=1, round_id=1):
    return make_plan(round_id, REGISTRY, random.Random(seed), FAMILIES)


def test_plan_composition():
    p = _plan()
    assert len(p.endpoints) == 20
    roles = [e.role for e in p.endpoints]
    assert (roles.count("target"), roles.count("control"), roles.count("plant")) == (5, 5, 10)
    assert sorted(e.label for e in p.endpoints) == [f"ep-{i:02d}" for i in range(1, 21)]
    cer = [e for e in p.endpoints if e.provider_slug == "cerebras"]
    assert any(e.role == "control" for e in cer)  # the reference is always a control
    assert all(e.role != "target" for e in cer)
    for e in p.endpoints:
        if e.role == "plant":
            assert e.family in {"system_prompt", "sampling"} and e.params is not None
        else:
            assert e.family is None and e.params is None


def test_roles_by_provider():
    seen = {"plant": set(), "target": set(), "control": set()}
    for s in range(200):
        for e in _plan(s).endpoints:
            seen[e.role].add(e.provider_slug)
    clean = {"cerebras", "together", "fireworks", "novita"}  # deepinfra is fp4
    assert seen["control"] == clean and seen["plant"] == clean
    assert seen["target"] == {"together", "fireworks", "deepinfra", "novita"}


# fp4 and an unknown quant (OpenRouter's missing quantization becomes "unknown") next to the
# reference-grade fp16 / bf16 / fp8 endpoints.
MIXED = [
    ProviderInfo("cerebras/fp16", "Cerebras", "fp16", True),
    ProviderInfo("together/fp8", "Together", "fp8", False),
    ProviderInfo("parasail/bf16", "Parasail", "bf16", False),
    ProviderInfo("nebius/fp4", "Nebius", "fp4", False),
    ProviderInfo("deepinfra/fp4", "DeepInfra", "fp4", False),
    ProviderInfo("alibaba", "Alibaba", "unknown", False),
    ProviderInfo("odd/int4", "Odd", "int4", False),
]


def test_clean_quants_are_the_reference_grades():
    assert CLEAN_QUANTS == frozenset({"fp16", "bf16", "fp8"})


def test_controls_are_only_reference_grade_endpoints():
    for s in range(300):
        plan = make_plan(1, MIXED, random.Random(s), FAMILIES)
        controls = [e for e in plan.endpoints if e.role == "control"]
        assert len(controls) == 5
        assert all(e.declared_quant in CLEAN_QUANTS for e in controls), s
        assert any(e.provider_slug == "cerebras/fp16" for e in controls), s  # reference always


def test_no_plant_has_a_non_clean_base():
    for s in range(300):
        plan = make_plan(1, MIXED, random.Random(s), FAMILIES)
        plants = [e for e in plan.endpoints if e.role == "plant"]
        assert len(plants) == 10
        assert all(e.declared_quant in CLEAN_QUANTS for e in plants), s


def _seen_by_role(registry, seeds=300):
    seen = {"plant": set(), "target": set(), "control": set()}
    for s in range(seeds):
        for e in make_plan(1, registry, random.Random(s), FAMILIES).endpoints:
            seen[e.role].add(e.provider_slug)
    return seen


def test_provider_identity_reveals_no_label():
    """Scoring oracle: every provider that can be scored (control or plant) can be either, so
    recognising the provider says nothing about its truth. Non-clean providers are targets only
    (unscored)."""
    seen = _seen_by_role(MIXED)
    clean = {p.slug for p in MIXED if p.declared_quant in CLEAN_QUANTS}
    assert clean == {"cerebras/fp16", "together/fp8", "parasail/bf16"}
    assert seen["control"] == clean
    assert seen["plant"] == clean  # the reference included
    scored = seen["control"] | seen["plant"]
    assert all(p.declared_quant in CLEAN_QUANTS for p in MIXED if p.slug in scored)


def test_targets_may_be_any_non_reference_provider():
    seen = _seen_by_role(MIXED)
    assert seen["target"] == {p.slug for p in MIXED if not p.is_reference}
    assert {"nebius/fp4", "deepinfra/fp4", "alibaba", "odd/int4"} <= seen["target"]


def test_empty_clean_pool_raises():
    dirty = [p for p in MIXED if p.is_reference or p.declared_quant not in CLEAN_QUANTS]
    with pytest.raises(ValueError, match="no reference-grade"):
        make_plan(1, dirty, random.Random(0), FAMILIES)


def test_single_clean_endpoint_may_repeat_as_control():
    one = [p for p in MIXED if p.is_reference or p.declared_quant not in CLEAN_QUANTS]
    one.append(ProviderInfo("only/fp8", "Only", "fp8", False))
    plan = make_plan(1, one, random.Random(0), FAMILIES)
    slugs = sorted(e.provider_slug for e in plan.endpoints if e.role == "control")
    assert slugs == ["cerebras/fp16"] + ["only/fp8"] * 4


def test_plan_hash_stable():
    p = _plan()
    assert plan_hash(p) == plan_hash(p)
    assert len(plan_hash(p)) == 64
    assert plan_hash(p) == hashlib.sha256(canonical_json(p)).hexdigest()
    assert len(bytes.fromhex(p.nonce_hex)) == 32
    assert _plan(1).nonce_hex != _plan(2).nonce_hex
    q = p.model_copy(deep=True)
    plant = next(e for e in q.endpoints if e.role == "plant")
    plant.params = {**plant.params, "k": plant.params["k"] + 1}
    assert plan_hash(q) != plan_hash(p)


def test_canonical_fixture_matches_code():
    plan = RoundPlan.model_validate_json((FIX / "plan_canonical.json").read_text("utf-8"))
    raw = (FIX / "plan_canonical.bytes.txt").read_bytes()
    assert canonical_json(plan) == raw
    assert raw == json.dumps(
        json.loads(raw), sort_keys=True, separators=(",", ":")
    ).encode("utf-8")
    assert plan_hash(plan) == (FIX / "plan_canonical.sha256").read_text("utf-8").strip()
    assert plan == make_plan(7, REGISTRY, random.Random(2027), FAMILIES, nonce_hex=plan.nonce_hex)


def test_endpoint_model():
    e = Endpoint(label="ep-01", provider_slug="x", declared_quant="fp8", role="target",
                 family=None, params=None)
    assert e.role == "target"


from pydantic import ValidationError


def _ep(params):
    return Endpoint(label="ep-01", provider_slug="x", declared_quant="fp8", role="plant",
                    family="f", params=params)


@pytest.mark.parametrize("params", [
    {"a": 1.5}, {"a": 1.0}, {"a": True}, {"a": {"b": 1}}, {"a": [1]}, {"a": None},
    {"a": 2**53}, {"a": -(2**53)},
])
def test_params_reject_non_int_str(params):
    with pytest.raises(ValidationError):
        _ep(params)


def test_params_accept_safe_ints_and_strs():
    assert _ep({"a": 2**53 - 1, "b": -(2**53 - 1), "c": "x"}).params["a"] == 2**53 - 1


class WFam(Fam):
    withheld = True


def test_withheld_guarantee():
    base = [Fam("system_prompt"), Fam("sampling")]
    for f in base:
        f.withheld = False
    for seed in range(50):
        with_w = make_plan(1, REGISTRY, random.Random(seed), base + [WFam("hidden")])
        assert any(e.family == "hidden" for e in with_w.endpoints if e.role == "plant")
        without = make_plan(1, REGISTRY, random.Random(seed), base)
        assert not any(e.family == "hidden" for e in without.endpoints)


# --- owner-excluded clean providers (QS_EXCLUDED_CLEAN_PROVIDERS) ------------------------------------

WITH_WAFER = [*MIXED, ProviderInfo("wafer/fp8", "Wafer", "fp8", False)]
EXCLUDED = frozenset({"wafer/fp8"})


def test_excluded_provider_is_never_a_control_or_a_plant_base():
    """Excluded from both scored pools at once: excluding it from only one would let its
    provider name hint at the role it can take."""
    seen = {"plant": set(), "target": set(), "control": set()}
    for s in range(400):
        for e in make_plan(1, WITH_WAFER, random.Random(s), FAMILIES, excluded=EXCLUDED).endpoints:
            seen[e.role].add(e.provider_slug)
    assert "wafer/fp8" not in seen["control"] | seen["plant"]
    assert seen["control"] == seen["plant"] == {"cerebras/fp16", "together/fp8", "parasail/bf16"}


def test_excluded_provider_can_still_be_a_target():
    seen = set()
    for s in range(200):
        seen |= {e.provider_slug for e in make_plan(1, WITH_WAFER, random.Random(s), FAMILIES,
                                                    excluded=EXCLUDED).endpoints
                 if e.role == "target"}
    assert "wafer/fp8" in seen


def test_without_exclusions_the_provider_is_clean_as_before():
    seen = _seen_by_role(WITH_WAFER)
    assert "wafer/fp8" in seen["control"] and "wafer/fp8" in seen["plant"]


def test_exclusions_that_empty_the_clean_pool_raise():
    only = [p for p in WITH_WAFER if p.is_reference or p.declared_quant not in CLEAN_QUANTS]
    only.append(ProviderInfo("wafer/fp8", "Wafer", "fp8", False))
    make_plan(1, only, random.Random(0), FAMILIES)  # fine while wafer is allowed
    with pytest.raises(ValueError, match="no reference-grade"):
        make_plan(1, only, random.Random(0), FAMILIES, excluded=EXCLUDED)


def test_an_excluded_provider_can_never_be_the_reference():
    with pytest.raises(ValueError, match="excluded"):
        make_plan(1, WITH_WAFER, random.Random(0), FAMILIES, excluded={"cerebras/fp16"})


# ---- second providers (mutations.second_provider) ----------------------------------------------------

class Diluting(Fam):
    """Also calls the provider named by its `other_slug` param."""
    withheld = True

    def __init__(self, name, slugs):
        super().__init__(name)
        self.slugs = slugs

    def sample_params(self, rng):
        return {"k": rng.randint(0, 9), "other_slug": rng.choice(self.slugs)}


class Swapping(Fam):
    """Calls another model, where the base provider does not matter."""
    def second_provider(self, provider_slug):
        return "elsewhere", "other-model"


UP, GONE, SWAP = ("up/fp4", "m"), ("gone/fp4", "m"), ("elsewhere", "other-model")
MIX = [*FAMILIES, Diluting("diluting", ["up/fp4", "gone/fp4"]), Swapping("swapping")]


def plants(seed, alive, families=MIX):
    plan = make_plan(1, MIXED, random.Random(seed), families, model="m", alive=alive)
    return [e for e in plan.endpoints if e.role == "plant"]


def test_no_plant_uses_a_dead_second_provider():
    seen = [e for s in range(200) for e in plants(s, {UP, SWAP})]
    assert {e.params["other_slug"] for e in seen if e.family == "diluting"} == {"up/fp4"}
    assert {e.family for e in seen} == {f.name for f in MIX}
    assert {e.params["k"] for e in seen if e.family == "diluting"} == set(range(10))  # the rest as before
    seen = [e for s in range(200) for e in plants(s, {UP})]
    assert {e.family for e in seen} == {f.name for f in MIX} - {"swapping"}


def test_a_withheld_plant_is_still_drawn_when_one_can_work():
    for s in range(200):
        assert any(e.family == "diluting" for e in plants(s, {UP}))
        drawn = plants(s, {SWAP})
        assert len(drawn) == 10 and not any(e.family == "diluting" for e in drawn)
    two = [*MIX, Diluting("other-withheld", ["up/fp4"])]
    only_first_dead = [Diluting("dead-withheld", ["gone/fp4"]), *two[:2], two[-1]]
    assert all(any(e.family == "other-withheld" for e in plants(s, {UP}, only_first_dead))
               for s in range(200))


def test_dead_second_providers_do_not_change_which_bases_are_plants():
    """Else a provider's name would say more about its role while one is down."""
    def share(alive):
        bases = [e.provider_slug for s in range(1500) for e in plants(s, alive)]
        return {b: bases.count(b) / len(bases) for b in set(bases)}

    healthy, down = share(None), share(set())
    assert healthy.keys() == down.keys()
    assert all(abs(healthy[b] - down[b]) < 0.02 for b in healthy)


def test_with_everything_alive_the_draw_is_the_same_as_before():
    for s in range(50):
        assert plants(s, None) == plants(s, {UP, GONE, SWAP})


def test_no_usable_family_at_all_is_an_error():
    with pytest.raises(ValueError, match="second provider"):
        plants(1, set(), [Swapping("swapping")])
