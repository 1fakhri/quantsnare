"""The five documented mutation families plus the loader for the withheld plugin.

Each family wraps one pinned `chat` call. `chat_fn` has chat's signature minus api_key; all
randomness inside `call` comes from the passed rng so tests can assert dilution fractions.
"""

from __future__ import annotations

import importlib
import random
from collections.abc import Collection
from typing import Any

from quantsnare.types import ChatFn, ChatResult, MutationFamily

SIBLING_MODEL = "qwen/qwen3.8-flash"
SIBLING_SLUGS = {"alibaba", "alibaba/us-east-1"}  # providers serving flash with logprobs
SIBLING_FALLBACK_SLUG = "alibaba"
WITHHELD_MODULE = "quantsnare._withheld"
PARAM_DRAWS = 64  # enough to see every choice a family makes between a few providers

SYSTEM_PROMPTS = (
    "Answer concisely.",
    "You are a helpful assistant for Lumenfield customer support.",
    "Respond in a formal, professional tone.",
    "You are Orrin, a knowledgeable assistant. Be accurate and direct.",
    "Keep answers short and avoid unnecessary detail.",
    "You are a support agent for Brightharbor. Be polite and clear.",
    "Think carefully and give a precise answer.",
    "You are a friendly assistant. Use plain language.",
    "Provide factual answers and say so when you are unsure.",
    "You are the virtual helper for Northvale Systems. Stay on topic.",
    "Respond as a patient tutor would.",
    "You are a careful assistant. Never speculate beyond the question asked.",
)


def _sibling_slug(provider_slug: str) -> str:
    return provider_slug if provider_slug in SIBLING_SLUGS else SIBLING_FALLBACK_SLUG


class SystemPrompt:
    name = "system_prompt"
    withheld = False
    # Prompt tokens this family can add (validator spend reservation): the longest hidden prompt
    # in UTF-8 bytes plus 8 (a new system message's template, which also covers the "\n\n"
    # separator when it is prepended to an existing one). Other families add none.
    max_overhead_tokens = max(len(p.encode("utf-8")) for p in SYSTEM_PROMPTS) + 8

    def sample_params(self, rng: random.Random) -> dict[str, int | str]:
        return {"prompt_idx": rng.randint(0, len(SYSTEM_PROMPTS) - 1)}

    async def call(self, chat_fn: ChatFn, provider_slug: str, model: str, messages: list[dict[str, Any]],
                   max_tokens: int, params: dict[str, int | str], rng: random.Random) -> ChatResult:
        hidden = SYSTEM_PROMPTS[int(params["prompt_idx"])]
        msgs = [dict(m) for m in messages]
        if msgs and msgs[0]["role"] == "system":
            msgs[0]["content"] = f"{hidden}\n\n{msgs[0]['content']}"
        else:
            msgs.insert(0, {"role": "system", "content": hidden})
        return await chat_fn(provider_slug, model, msgs, max_tokens=max_tokens)


class TruncateContext:
    name = "truncate_context"
    withheld = False

    def sample_params(self, rng: random.Random) -> dict[str, int | str]:
        return {"drop_permille": rng.randint(200, 600)}

    async def call(self, chat_fn: ChatFn, provider_slug: str, model: str, messages: list[dict[str, Any]],
                   max_tokens: int, params: dict[str, int | str], rng: random.Random) -> ChatResult:
        msgs = [dict(m) for m in messages]
        users = [m for m in msgs if m["role"] == "user"]
        to_drop = sum(len(m["content"]) for m in users) * int(params["drop_permille"]) // 1000
        for m in users:  # drop from the start of user content, across messages in order
            cut = min(to_drop, len(m["content"]))
            m["content"] = m["content"][cut:]
            to_drop -= cut
        return await chat_fn(provider_slug, model, msgs, max_tokens=max_tokens)


class Sampling:
    name = "sampling"
    withheld = False

    def sample_params(self, rng: random.Random) -> dict[str, int | str]:
        return {"temperature_milli": rng.randint(600, 1200), "top_p_milli": rng.randint(700, 950)}

    async def call(self, chat_fn: ChatFn, provider_slug: str, model: str, messages: list[dict[str, Any]],
                   max_tokens: int, params: dict[str, int | str], rng: random.Random) -> ChatResult:
        return await chat_fn(
            provider_slug, model, messages, max_tokens=max_tokens,
            temperature=int(params["temperature_milli"]) / 1000, top_p=int(params["top_p_milli"]) / 1000,
        )


class SiblingSwap:
    name = "sibling_swap"
    withheld = False

    def second_provider(self, provider_slug: str) -> tuple[str, str]:
        return _sibling_slug(provider_slug), SIBLING_MODEL

    def sample_params(self, rng: random.Random) -> dict[str, int | str]:
        return {}

    async def call(self, chat_fn: ChatFn, provider_slug: str, model: str, messages: list[dict[str, Any]],
                   max_tokens: int, params: dict[str, int | str], rng: random.Random) -> ChatResult:
        return await chat_fn(_sibling_slug(provider_slug), SIBLING_MODEL, messages, max_tokens=max_tokens)


class SiblingDilution:
    name = "sibling_dilution"
    withheld = False

    def second_provider(self, provider_slug: str) -> tuple[str, str]:
        return _sibling_slug(provider_slug), SIBLING_MODEL

    def sample_params(self, rng: random.Random) -> dict[str, int | str]:
        return {"sibling_permille": rng.randint(250, 600)}

    async def call(self, chat_fn: ChatFn, provider_slug: str, model: str, messages: list[dict[str, Any]],
                   max_tokens: int, params: dict[str, int | str], rng: random.Random) -> ChatResult:
        if rng.random() < int(params["sibling_permille"]) / 1000:
            return await chat_fn(_sibling_slug(provider_slug), SIBLING_MODEL, messages, max_tokens=max_tokens)
        return await chat_fn(provider_slug, model, messages, max_tokens=max_tokens)


def second_provider(fam: MutationFamily, provider_slug: str, params: dict[str, int | str],
                    model: str) -> tuple[str, str] | None:
    """(slug, model) of the other provider that `fam` also calls with these params, or None."""
    if (own := getattr(fam, "second_provider", None)) is not None:
        return own(provider_slug)
    slug = next((v for k, v in params.items() if k.endswith("_slug") and isinstance(v, str)), None)
    return None if slug is None else (slug, model)


def second_providers(families: Collection[MutationFamily], base_slugs: Collection[str],
                     model: str) -> set[tuple[str, str]]:
    """Every (slug, model) that second_provider can give for these bases. Params come from sampling, with
    an rng of its own: it has nothing to do with the plan."""
    rng = random.Random(0)
    found = {second_provider(f, slug, f.sample_params(rng), model)
             for f in families for slug in base_slugs for _ in range(PARAM_DRAWS)}
    return {s for s in found if s is not None}


def load_families(include_withheld: bool) -> list[MutationFamily]:
    """Documented families, plus the plugin's families when requested and the module exists."""
    fams: list[MutationFamily] = [SystemPrompt(), TruncateContext(), Sampling(), SiblingSwap(), SiblingDilution()]
    if include_withheld:
        try:
            mod = importlib.import_module(WITHHELD_MODULE)
        except ModuleNotFoundError as e:
            # Only "the plugin (or its parent package) is absent" is fine; a missing dependency is not.
            if not e.name or not (WITHHELD_MODULE == e.name or WITHHELD_MODULE.startswith(e.name + ".")):
                raise
        else:
            fams.extend(mod.families())
    return fams
