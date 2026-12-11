"""Round plan: which anonymised endpoint is a target, control or planted mutation.

Canonical encoding (the TypeScript web verifier must match it byte for byte):
    json.dumps(plan.model_dump(mode="json"), sort_keys=True, separators=(",", ":"))
    encoded as UTF-8, with Python's default ensure_ascii=True (non-ASCII becomes \\uXXXX).
The plan hash is the lowercase hex sha256 of those bytes. Plain types only: strings,
ints, null, lists, objects. Family params are enforced as ints (|x| <= 2^53-1, no bools) or strings, hashed as given:
so number formatting cannot differ between Python and JavaScript.
"""

from __future__ import annotations

import hashlib
import json
import random
from typing import Annotated, Literal

from pydantic import BaseModel, Field, StrictInt, StrictStr

from quantsnare.types import MutationFamily, ProviderInfo

MODEL = "qwen/qwen3.8-27b"
N_TARGETS, N_CONTROLS, N_PLANTS = 5, 5, 10


JS_MAX_SAFE = 2**53 - 1
# Ints within the JS safe range, or strings: nothing whose JSON form differs across languages.
ParamValue = Annotated[StrictInt, Field(ge=-JS_MAX_SAFE, le=JS_MAX_SAFE)] | StrictStr


class Endpoint(BaseModel):
    label: str
    provider_slug: str
    declared_quant: str
    role: Literal["target", "control", "plant"]
    family: str | None
    params: dict[str, ParamValue] | None


class RoundPlan(BaseModel):
    round_id: int
    model: str
    endpoints: list[Endpoint]
    nonce_hex: str


def make_plan(
    round_id: int,
    registry: list[ProviderInfo],
    rng: random.Random,
    families: list[MutationFamily],
    *,
    model: str = MODEL,
    nonce_hex: str | None = None,
) -> RoundPlan:
    """Draw a plan. Use random.SystemRandom in production, a seeded Random in tests."""
    refs = [p for p in registry if p.is_reference]
    others = [p for p in registry if not p.is_reference]
    if len(refs) != 1 or not others:
        raise ValueError("registry needs exactly one reference provider and at least one other")
    if not families:
        raise ValueError("at least one mutation family is required")
    ref = refs[0]

    def ep(p: ProviderInfo, role: str, fam: MutationFamily | None = None) -> Endpoint:
        return Endpoint(
            label="", provider_slug=p.slug, declared_quant=p.declared_quant, role=role,
            family=fam.name if fam else None,
            params=fam.sample_params(rng) if fam else None,
        )

    eps = [ep(ref, "control")]
    eps += [ep(rng.choice(others), "control") for _ in range(N_CONTROLS - 1)]
    eps += [ep(rng.choice(others), "target") for _ in range(N_TARGETS)]
    withheld = [f for f in families if getattr(f, "withheld", False)]
    used_withheld = False
    for i in range(N_PLANTS):
        p = rng.choice(others)
        fam = rng.choice(families)
        if withheld and i == N_PLANTS - 1 and not used_withheld:
            fam = rng.choice(withheld)  # guarantee: at least one withheld plant per round
        used_withheld = used_withheld or fam in withheld
        eps.append(ep(p, "plant", fam))
    rng.shuffle(eps)
    for i, e in enumerate(eps, 1):
        e.label = f"ep-{i:02d}"
    nonce = nonce_hex if nonce_hex is not None else rng.randbytes(32).hex()
    return RoundPlan(round_id=round_id, model=model, endpoints=eps, nonce_hex=nonce)


def canonical_json(plan: RoundPlan) -> bytes:
    obj = plan.model_dump(mode="json")
    return json.dumps(obj, sort_keys=True, separators=(",", ":")).encode("utf-8")


def plan_hash(plan: RoundPlan) -> str:
    return hashlib.sha256(canonical_json(plan)).hexdigest()
