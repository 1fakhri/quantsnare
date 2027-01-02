"""Round plan: which anonymised endpoint is a target, control or planted mutation.

"Degraded" means serving below the model's reference grade. Controls are scored as known-clean
(truth 0, weight 3), so they are drawn only from endpoints whose declared quantization is a
reference grade (CLEAN_QUANTS: fp16, bf16, fp8); the reference endpoint is always one of them.
Plant bases come from the same clean pool (the reference included), so every provider that can
be scored can be either a control or a plant: recognising a provider reveals no label. fp4,
unknown and any other quantization appear only as targets (unscored real-provider verdicts),
so a miner that flags them is never charged with a false accusation. The owner can also exclude
named clean providers (QS_EXCLUDED_CLEAN_PROVIDERS, default wafer/fp8, whose fp8 output reads
as degraded): they leave both scored pools and stay eligible as targets, like non-clean ones.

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
from collections.abc import Collection
from typing import Annotated, Literal

from pydantic import BaseModel, Field, StrictInt, StrictStr

from quantsnare.mutations import PARAM_DRAWS, second_provider
from quantsnare.types import MutationFamily, ProviderInfo

MODEL = "qwen/qwen3.8-27b"
N_TARGETS, N_CONTROLS, N_PLANTS = 5, 5, 10
# Declared quantizations at the model's reference grade: the only non-reference controls.
CLEAN_QUANTS = frozenset({"fp16", "bf16", "fp8"})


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
    excluded: Collection[str] = frozenset(),
    alive: Collection[tuple[str, str]] | None = None,
) -> RoundPlan:
    """Draw a plan. Use random.SystemRandom in production, a seeded Random in tests.

    Controls: the reference, then N_CONTROLS - 1 draws (repeats allowed) from the non-reference
    endpoints whose declared_quant is in CLEAN_QUANTS and whose slug is not in `excluded`. Plant
    bases: draws from those same clean endpoints plus the reference. Targets: any non-reference
    endpoint, excluded ones included. `excluded` (the owner's QS_EXCLUDED_CLEAN_PROVIDERS)
    removes an endpoint from both scored pools at once, so its name still says nothing about its
    role. ValueError if no non-reference endpoint is reference-grade and allowed, or if the
    reference itself is excluded.

    `alive`: the (slug, model) second providers that work this round (None: all). A plant that also calls
    a dead one would lose some answers, which miners can see, and only plants do. So its params are
    drawn again; a family without a living second provider gives way to another one. The base is drawn
    first and kept, so how often a provider is a plant doesn't depend on this. ValueError if no family
    is left."""
    refs = [p for p in registry if p.is_reference]
    others = [p for p in registry if not p.is_reference]
    if len(refs) != 1 or not others:
        raise ValueError("registry needs exactly one reference provider and at least one other")
    if not families:
        raise ValueError("at least one mutation family is required")
    if refs[0].slug in excluded:
        raise ValueError(f"the reference {refs[0].slug} is an excluded clean provider; "
                         f"an excluded provider can never be the reference")
    clean = [p for p in others if p.declared_quant in CLEAN_QUANTS and p.slug not in excluded]
    if not clean:
        quants = sorted({p.declared_quant for p in others})
        raise ValueError(
            f"no reference-grade endpoint to draw controls from: controls need a non-reference "
            f"endpoint declaring one of {sorted(CLEAN_QUANTS)} and not excluded "
            f"({sorted(excluded)}), the registry has {quants}")
    ref = refs[0]
    plant_bases = [ref, *clean]  # the scored roles share one pool: identity reveals no label

    def ep(p: ProviderInfo, role: str, fam: MutationFamily | None = None,
           params: dict[str, int | str] | None = None) -> Endpoint:
        return Endpoint(
            label="", provider_slug=p.slug, declared_quant=p.declared_quant, role=role,
            family=fam.name if fam else None, params=params,
        )

    def params_for(fam: MutationFamily, slug: str) -> dict[str, int | str] | None:
        for _ in range(PARAM_DRAWS):
            params = fam.sample_params(rng)
            other = second_provider(fam, slug, params, model)
            if alive is None or other is None or other in alive:
                return params
        return None

    eps = [ep(ref, "control")]
    eps += [ep(rng.choice(clean), "control") for _ in range(N_CONTROLS - 1)]
    eps += [ep(rng.choice(others), "target") for _ in range(N_TARGETS)]
    withheld = [f for f in families if getattr(f, "withheld", False)]
    used_withheld = False
    for i in range(N_PLANTS):
        p = rng.choice(plant_bases)
        fam = rng.choice(families)
        owed = withheld if i == N_PLANTS - 1 and not used_withheld else []
        if owed:
            fam = rng.choice(owed)  # guarantee: at least one withheld plant per round, if one works
        left = [f for f in families if f is not fam]
        while (params := params_for(fam, p.slug)) is None:
            if not left:
                raise ValueError("no mutation family has a working second provider")
            fam = rng.choice([f for f in left if f in owed] or left)
            left.remove(fam)
        used_withheld = used_withheld or fam in withheld
        eps.append(ep(p, "plant", fam, params))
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
