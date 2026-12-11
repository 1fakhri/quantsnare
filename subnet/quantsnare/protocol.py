"""Wire models shared by validator and miners, plus the compact verdict encoding."""

from __future__ import annotations

import json
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StrictInt, StrictStr, model_validator

MAX_PROBES = 8
MAX_PROBE_CHARS = 4000
MAX_PROBE_TOKENS = 64
MAX_MESSAGES = 16
MAX_VERDICT_BYTES = 512


class Message(BaseModel):
    model_config = ConfigDict(extra="forbid")
    role: Literal["system", "user", "assistant"]
    content: StrictStr


class Probe(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str
    messages: list[Message] = Field(min_length=1, max_length=MAX_MESSAGES)
    max_tokens: StrictInt = Field(ge=1, le=MAX_PROBE_TOKENS)

    @model_validator(mode="after")
    def _size(self) -> "Probe":
        total = len(json.dumps([m.model_dump() for m in self.messages]))
        if total > MAX_PROBE_CHARS:
            raise ValueError(f"probe serializes to {total} chars, limit {MAX_PROBE_CHARS}")
        return self


class ProbeSuite(BaseModel):
    model_config = ConfigDict(extra="forbid")
    probes: list[Probe] = Field(max_length=MAX_PROBES)


class ProbeResult(BaseModel):
    status: Literal["ok"] = "ok"
    text: str
    tokens: list[str]
    logprobs: list[list[tuple[str, float]]]


class Unavailable(BaseModel):
    status: Literal["unavailable"] = "unavailable"


class EndpointResponses(BaseModel):
    round_id: int
    reveal_round: int
    results: dict[str, list[Annotated[ProbeResult | Unavailable, Field(discriminator="status")]]]


class Verdicts(BaseModel):
    round_id: int
    p: dict[str, Annotated[float, Field(ge=0.0, le=1.0, allow_inf_nan=False)]]


def encode_verdicts(v: Verdicts) -> bytes:
    """Compact JSON, probabilities rounded to 3 decimals; must fit in 512 bytes."""
    obj = {"r": v.round_id, "p": {k: round(x, 3) for k, x in sorted(v.p.items())}}
    b = json.dumps(obj, separators=(",", ":")).encode("utf-8")
    if len(b) > MAX_VERDICT_BYTES:
        raise ValueError(f"encoded verdicts are {len(b)} bytes, limit {MAX_VERDICT_BYTES}")
    return b


def decode_verdicts(b: bytes) -> Verdicts:
    if len(b) > MAX_VERDICT_BYTES:
        raise ValueError("verdict payload too large")
    try:
        obj = json.loads(b)
        return Verdicts(round_id=obj["r"], p=obj["p"])
    except (ValueError, KeyError, TypeError) as e:  # ValidationError is a ValueError
        raise ValueError(f"malformed verdicts: {e}") from e
