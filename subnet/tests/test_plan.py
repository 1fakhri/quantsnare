import hashlib
import json
import random
from pathlib import Path

from quantsnare.plan import Endpoint, RoundPlan, canonical_json, make_plan, plan_hash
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
    assert cer and all(e.role == "control" for e in cer)
    for e in p.endpoints:
        if e.role == "plant":
            assert e.family in {"system_prompt", "sampling"} and e.params is not None
        else:
            assert e.family is None and e.params is None


def test_every_provider_can_be_plant_and_control():
    seen_plant, seen_clean = set(), set()
    for s in range(200):
        for e in _plan(s).endpoints:
            (seen_plant if e.role == "plant" else seen_clean).add(e.provider_slug)
    non_ref = {"together", "fireworks", "deepinfra", "novita"}
    assert non_ref <= seen_plant and non_ref <= seen_clean
    assert "cerebras" not in seen_plant  # the reference is always a control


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


import pytest  # noqa: E402
from pydantic import ValidationError  # noqa: E402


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
