"""Shared types the validator, miners and scoring all build against.

Tasks 3 and 4 implement ProviderInfo registries and MutationFamily against these.
"""

from __future__ import annotations

import random
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, Literal, Protocol


@dataclass(frozen=True)
class ProviderInfo:
    slug: str
    name: str
    # OpenRouter's quantization, "unknown" when absent; only plan.CLEAN_QUANTS (fp16, bf16,
    # fp8) may be drawn as controls or plant bases
    declared_quant: str
    is_reference: bool  # the reference endpoint (Cerebras in production) is always a control
    supports_logprobs: bool = True
    price_in: float = 0.0  # USD per token
    price_out: float = 0.0  # USD per token


@dataclass
class ChatResult:
    text: str
    tokens: list[str]
    logprobs: list[list[tuple[str, float]]]
    cost_usd: float
    status: Literal["ok", "unavailable"] = "ok"
    usage_in: int = 0
    usage_out: int = 0


# chat's signature minus api_key/prices (the validator binds those).
ChatFn = Callable[..., Awaitable[ChatResult]]


class MutationFamily(Protocol):
    """A family that also calls another provider says which (mutations.second_provider): with a method
    `second_provider(provider_slug) -> (slug, model)`, or a param named `*_slug` (same model)."""

    name: str
    withheld: bool  # False for the documented families

    def sample_params(self, rng: random.Random) -> dict[str, int | str]: ...

    async def call(
        self,
        chat_fn: ChatFn,
        provider_slug: str,
        model: str,
        messages: list[dict[str, Any]],
        max_tokens: int,
        params: dict[str, int | str],
        rng: random.Random,
    ) -> ChatResult: ...


@dataclass(frozen=True)
class Neuron:
    """One metagraph row as the validator needs it."""

    uid: int
    hotkey: str
    coldkey: str
    ip: str | None
    port: int | None
    validator_permit: bool
    stake: float  # total stake (subnet alpha units); miners also hold validator_permit locally, so use stake
