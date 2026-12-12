"""The validator round loop.

One round, in order:
  1. registry     logprob-capable endpoints of the model (OpenRouter, public)
  2. plan         20 anonymised endpoints: targets, controls, planted mutations
  3. commit       sha256 of the canonical plan on chain, before any provider is called
  4. probes       POST /probes to every miner (parallel, 10 s, <= 64 KB reply)
  5. run          every unique probe once per endpoint, through its family wrapper (<= 6 at once)
  6. responses    POST /responses (results only: text, tokens, logprobs); collect the sealed
                  verdicts and publish their sha256 before the reveal round
  7. open         all sealed verdicts concurrently once the drand reveal round is out
  8. score  9. set weights  10. publish the reveal (Blob store)
Chain incentive is read at the start of the next round and recorded for the previous one
(commit-reveal weights need a reveal and an epoch before they move incentive).

Between rounds run_forever keeps the validator active: it re-submits the current EMA weights
every max(weights_rate_limit + 5, activity_cutoff // 2) blocks (subnet hyperparameters), so the
chain never drops it as inactive during a long QS_ROUND_SECONDS gap. No Blob writes and no
OpenRouter calls; all-zero EMA means skip; failures are logged, never raised.

Probe dedupe: probes are keyed by the canonical JSON of {messages, max_tokens} plus their
occurrence index within the asking miner's suite. Identical probes from different miners
(the cheap adversaries, the Sybils) run once per endpoint and share the result; a probe a
suite repeats on purpose (the reference's det_repeat pair) still runs twice.

Spend cap (security review L-1): each unique probe set (identical suites, e.g. Sybil copies, are
one set) has a fixed budget, QS_SET_SPEND_CAP_USD (default $0.02). Every call reserves its worst
case (worst_case_usd) against an asking set's budget before it is sent and settles to the
measured cost after, so a set never overshoots; a call that fits no asking set's budget is
refused, and its miners get Unavailable for it (verdicts scored as given: missing p = 0.5). No
call is refused because of another set's spend, and refused calls never make an endpoint
unavailable. At most floor(QS_ROUND_SPEND_CAP_USD / QS_SET_SPEND_CAP_USD) sets are probed per
round, picked uniformly at random (self.rng) when there are more; miners whose set was not
picked are not scored that round (no score, EMA untouched, `unprobed: true` in the document).
So the round total never passes QS_ROUND_SPEND_CAP_USD (logged as an error if it ever did).
The round document records spend = {per_set_cap, round_cap, sets_total, sets_probed,
sets_refused_calls}. Each round starts again from $0.

A CreditExhausted anywhere aborts the round unscored, writes status paused_credit and stops
run_forever from starting new rounds (the process stays alive). Any other per-miner or
per-endpoint failure is isolated: the endpoint becomes unavailable, the miner scores 0. Any
other error that escapes the round marks its index entry "failed" (published with the next
index write) and is re-raised to run_forever, which logs it and waits for the next round.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import random
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from bittensor import timelock

from . import auth, scoring
from .config import Settings
from .openrouter import CreditExhausted, EndpointUnavailable, RateLimited
from .plan import MODEL, RoundPlan, make_plan, plan_hash
from .protocol import (
    EndpointResponses,
    ProbeResult,
    ProbeSuite,
    Unavailable,
    Verdicts,
    decode_verdicts,
)
from .sealing import NotYetRevealed, SealError, open_when_ready, reveal_round_after
from .store import BlobBudgetExhausted, Store, StoreError, WriteBudget, signed_verdict_list
from .types import ChatResult, MutationFamily, Neuron, ProviderInfo

log = logging.getLogger("quantsnare.validator")

MAX_REPLY_BYTES = 64 * 1024
MINER_TIMEOUT_S = 10.0
OPENROUTER_CONCURRENCY = 6
PROBE_BUDGET_S = 240.0  # hard cap on the provider phase; late calls become Unavailable
MARGIN_S = 15.0
EXTRA_DRAND_ROUNDS = 2
MAX_REVEAL_AHEAD_S = 30 * 60
OPEN_GRACE_S = 60.0
WEIGHTS_RATE_LIMIT_BLOCKS = 100
WEIGHTS_ATTEMPTS = 3
STALE_DRAND = "Reveal round is older than the most recently stored DRAND round"
UNAVAILABLE_SHARE = 0.5
KEEPALIVE_POLL_S = 12.0
EXTERNAL = "external"

Opener = Callable[[str, float], Awaitable[bytes]]
ProbeKey = tuple[str, int]  # (canonical {messages, max_tokens}, occurrence within the suite)


class MinerError(Exception):
    """A miner answered badly (status, size, timeout, shape). Never fatal to the round."""


@dataclass
class RoundOutcome:
    round_id: int
    status: str  # revealed | paused_credit (other failures raise)
    reveal_round: int = 0
    plan_hash: str = ""
    scores: dict[str, float] = field(default_factory=dict)
    ema: dict[str, float] = field(default_factory=dict)
    weights: dict[int, float] = field(default_factory=dict)
    weights_set: bool = False
    headline: scoring.Headline | None = None
    cost_usd: float = 0.0
    unavailable: set[str] = field(default_factory=set)
    verdicts: dict[str, Verdicts | None] = field(default_factory=dict)
    kinds: dict[str, str] = field(default_factory=dict)  # miner hotkey -> kind
    # {per_set_cap, round_cap, sets_total, sets_probed, sets_refused_calls}
    spend: dict[str, float | int] = field(default_factory=dict)
    unprobed: set[str] = field(default_factory=set)  # miners whose probe set was not picked


class SpendRefused(Exception):
    """A call's reservation fits no asking probe set's remaining budget; it is never sent."""


def prompt_token_bound(messages: list[dict]) -> int:
    """An upper bound on prompt tokens: byte-level BPE (Qwen) never makes more tokens than
    UTF-8 bytes, plus 8 tokens of chat template per message and 8 for the reply header."""
    return sum(len(str(m.get("content", "")).encode("utf-8")) + 8 for m in messages) + 8


def worst_case_usd(messages: list[dict], max_tokens: int,
                   listed: tuple[float, float] | None, fallback_per_token: float) -> float:
    """max_tokens x completion price + prompt token bound x prompt price, at the endpoint's
    OpenRouter price (USD per token) when the registry lists it, else at the fallback."""
    p_in, p_out = listed or (0.0, 0.0)
    p_in = p_in if p_in > 0 else fallback_per_token
    p_out = p_out if p_out > 0 else fallback_per_token
    return max_tokens * p_out + prompt_token_bound(messages) * p_in


async def _default_opener(sealed_hex: str, deadline_s: float) -> bytes:
    return await open_when_ready(sealed_hex, deadline_s)


def has_axon(n: Neuron) -> bool:
    return bool(n.ip) and n.ip != "0.0.0.0" and bool(n.port)


def activity_cutoff(hp: dict) -> int:
    """Effective activity cutoff in blocks: activity_cutoff_factor (per-mille of tempo) x tempo
    / 1000 when the chain has the factor, else the legacy activity_cutoff."""
    factor, tempo = hp.get("activity_cutoff_factor"), hp.get("tempo")
    if factor and tempo:
        return int(factor) * int(tempo) // 1000
    return int(hp.get("activity_cutoff") or 0)


def keepalive_interval(hp: dict) -> int:
    """Blocks between keep-alive weight submissions."""
    rate = int(hp.get("weights_rate_limit") or WEIGHTS_RATE_LIMIT_BLOCKS)
    return max(rate + 5, activity_cutoff(hp) // 2)


def probe_keys(suite: ProbeSuite) -> list[ProbeKey]:
    seen: dict[str, int] = {}
    keys = []
    for p in suite.probes:
        canon = json.dumps({"messages": [m.model_dump() for m in p.messages],
                            "max_tokens": p.max_tokens}, sort_keys=True, separators=(",", ":"))
        keys.append((canon, seen.get(canon, 0)))
        seen[canon] = seen.get(canon, 0) + 1
    return keys


class ValidatorState:
    """EMA, last round id, last weights block and the Blob write log (rolling 30-day budget),
    persisted as JSON (survives restarts)."""

    def __init__(self, path: Path | None):
        self.path = path
        self.ema: dict[str, float] = {}
        self.last_round_id = 0
        self.last_weights_block: int | None = None
        self.blob_writes: list[float] = []  # unix times of Blob API calls (WriteBudget)
        if path and path.exists():
            try:
                data = json.loads(path.read_text("utf-8"))
                self.ema = {str(k): float(v) for k, v in data.get("ema", {}).items()}
                self.last_round_id = int(data.get("last_round_id", 0))
                self.last_weights_block = data.get("last_weights_block")
                self.blob_writes = [float(t) for t in data.get("blob_writes", [])]
            except (ValueError, TypeError, AttributeError):
                log.warning("validator state file unreadable; starting fresh")

    def save(self) -> None:
        if not self.path:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"ema": self.ema, "last_round_id": self.last_round_id,
                                   "last_weights_block": self.last_weights_block,
                                   "blob_writes": self.blob_writes}), "utf-8")
        os.replace(tmp, self.path)


class Validator:
    def __init__(
        self,
        settings: Settings,
        chain,
        router,
        families: list[MutationFamily],
        store: Store,
        http,
        *,
        opener: Opener = _default_opener,
        state_path: str | os.PathLike | None = None,
        rng: random.Random | None = None,
        model: str = MODEL,
        miner_timeout_s: float = MINER_TIMEOUT_S,
        probe_budget_s: float = PROBE_BUDGET_S,
        margin_s: float = MARGIN_S,
        weights_retry_s: float = 2.0,
        keepalive_poll_s: float = KEEPALIVE_POLL_S,
    ):
        self.settings = settings
        self.chain = chain
        self.router = router
        self.families = families
        self.store = store
        self.http = http
        self.opener = opener
        self.rng = rng or random.SystemRandom()
        self.model = model
        self.miner_timeout_s = miner_timeout_s
        self.probe_budget_s = probe_budget_s
        self.margin_s = margin_s
        self.weights_retry_s = weights_retry_s
        self.keepalive_poll_s = keepalive_poll_s
        self.state = ValidatorState(Path(state_path) if state_path else None)
        self.budget = WriteBudget(settings.blob_max_writes_30d, self.state.blob_writes,
                                  on_change=self.state.save)
        store.attach_budget(self.budget)
        self.wallet = chain.wallet
        self.self_ss58 = chain.wallet.hotkey.ss58_address
        self.paused = False
        self.plan: RoundPlan | None = None
        self._store_loaded = False

    # ---- helpers ----------------------------------------------------------------------

    async def _publish(self, what: str, coro) -> None:
        """Blob writes are best effort: a failed write is logged, the round goes on."""
        try:
            await coro
        except BlobBudgetExhausted as exc:
            log.error("BLOB WRITE BUDGET EXHAUSTED, %s NOT PUBLISHED: %s. The round loop keeps "
                      "running; raise QS_BLOB_MAX_WRITES_30D only if the plan allows it.", what, exc)
        except StoreError as exc:
            log.error("store: %s failed: %s", what, exc)

    def _kinds(self) -> dict[str, str]:
        try:
            data = json.loads(Path(self.settings.miner_kinds_path).read_text("utf-8"))
            return {str(k): str(v) for k, v in data.items()}
        except (OSError, ValueError, AttributeError):
            return {}

    def _select_miners(self, neurons: list[Neuron]) -> list[Neuron]:
        """Every neuron serving an axon, except ourselves. Stake does not decide: on a fast local
        chain miners earn alpha stake quickly."""
        return [n for n in neurons if has_axon(n) and n.hotkey != self.self_ss58]

    def _reveal_round(self) -> int:
        seconds = self.miner_timeout_s + self.probe_budget_s + self.miner_timeout_s + self.margin_s
        rr = reveal_round_after(seconds) + EXTRA_DRAND_ROUNDS
        if rr > timelock.round_at(time.time() + MAX_REVEAL_AHEAD_S):
            raise ValueError("reveal round would be more than 30 minutes ahead")
        return rr

    async def _post_miner(self, miner: Neuron, path: str, body: bytes) -> Any:
        headers = auth.sign_request(self.wallet, "POST", path, body, miner.hotkey)
        headers["content-type"] = "application/json"
        host = f"[{miner.ip}]" if ":" in (miner.ip or "") else miner.ip
        url = f"http://{host}:{miner.port}{path}"
        buf = bytearray()
        try:
            async with asyncio.timeout(self.miner_timeout_s):
                async with self.http.stream("POST", url, content=body, headers=headers) as resp:
                    if resp.status_code != 200:
                        raise MinerError(f"HTTP {resp.status_code}")
                    async for chunk in resp.aiter_bytes():
                        buf += chunk
                        if len(buf) > MAX_REPLY_BYTES:
                            raise MinerError("reply over 64 KB")
        except TimeoutError as exc:
            raise MinerError("timeout") from exc
        except MinerError:
            raise
        except Exception as exc:  # transport errors of any kind
            raise MinerError(type(exc).__name__) from exc
        try:
            return json.loads(bytes(buf))
        except ValueError as exc:
            raise MinerError("reply is not JSON") from exc

    async def _get_suite(self, miner: Neuron, round_id: int, reveal_round: int) -> ProbeSuite | None:
        body = json.dumps({"round_id": round_id, "reveal_round": reveal_round}).encode()
        try:
            return ProbeSuite.model_validate(await self._post_miner(miner, "/probes", body))
        except Exception as exc:  # MinerError or a schema error
            log.warning("miner uid %s: no usable probe suite (%s)", miner.uid, _brief(exc))
            return None

    async def _get_sealed(self, miner: Neuron, responses: EndpointResponses) -> str | None:
        try:
            reply = await self._post_miner(miner, "/responses",
                                           responses.model_dump_json().encode())
            sealed = reply["sealed"]
            if not isinstance(sealed, str):
                raise MinerError("sealed is not a string")
            bytes.fromhex(sealed)
            return sealed
        except Exception as exc:
            log.warning("miner uid %s: no usable sealed verdict (%s)", miner.uid, _brief(exc))
            return None

    async def _open(self, hotkey: str, sealed: str, round_id: int, deadline_s: float):
        try:
            v = decode_verdicts(await self.opener(sealed, deadline_s))
        except (NotYetRevealed, SealError, ValueError) as exc:
            log.warning("verdict of %s unusable (%s)", hotkey[:8], _brief(exc))
            return None
        except Exception as exc:
            log.warning("verdict of %s failed to open (%s)", hotkey[:8], _brief(exc))
            return None
        if v.round_id != round_id:
            log.warning("verdict of %s is for round %s, not %s", hotkey[:8], v.round_id, round_id)
            return None
        return v

    # ---- provider phase ---------------------------------------------------------------

    async def _run_probes(
        self, plan: RoundPlan, registry: list[ProviderInfo], unique: dict[ProbeKey, tuple],
        probe_sets: list[list[ProbeKey]] | None = None,
    ) -> tuple[dict[tuple[str, ProbeKey], ProbeResult | Unavailable], float,
               set[tuple[str, ProbeKey]], int]:
        """(results, measured spend in USD, calls refused for spend, sets with a refused call).

        Spend cap (security review L-1): each probe set has a fixed budget, set_spend_cap_usd.
        Before every provider call its worst case (worst_case_usd) is reserved against the
        budget of one set that asked for the probe (the one with the most budget left); if no
        asking set can cover it the call is refused and never sent. After the call the
        reservation is settled to the measured cost. So a set never passes its budget (as long
        as OpenRouter charges no more than its listed prices), and a call is never refused
        because of another set's spend. Refused calls reach the miners as Unavailable and never
        count toward an endpoint's unavailable share.

        Dispatch order: probe-major within each set (one probe on every endpoint before the
        next probe), round-robin across sets, so a set that runs out loses its last probes on
        every endpoint, never whole endpoints."""
        prices = {p.slug: (p.price_in, p.price_out) for p in registry}
        fams = {f.name: f for f in self.families}
        sem = asyncio.Semaphore(OPENROUTER_CONCURRENCY)
        key = self.settings.openrouter_api_key or ""
        budget = self.settings.set_spend_cap_usd
        fallback = self.settings.fallback_price_per_1k_usd / 1000
        sets = probe_sets if probe_sets is not None else [list(unique)]
        askers: dict[ProbeKey, list[int]] = {}
        for i, pks in enumerate(sets):
            for pk in dict.fromkeys(pks):
                askers.setdefault(pk, []).append(i)
        held = [0.0] * len(sets)  # settled spend + outstanding reservations, per set
        cost = 0.0
        refused: set[tuple[str, ProbeKey]] = set()
        refused_sets: set[int] = set()

        def bound_chat(who: list[int]):
            async def chat_fn(slug, model, messages, *, max_tokens, temperature=0, top_p=None,
                              extra=None) -> ChatResult:
                nonlocal cost
                listed = prices.get(slug) if model == plan.model else None
                need = worst_case_usd(messages, max_tokens, listed, fallback)
                can = [i for i in who if held[i] + need <= budget]
                if not can:
                    raise SpendRefused(need)
                payer = max(can, key=lambda i: budget - held[i])
                held[payer] += need  # reserved before sending: in-flight calls never overshoot
                try:
                    res = await self.router.chat(
                        slug, model, messages, max_tokens=max_tokens, temperature=temperature,
                        top_p=top_p, extra=extra, api_key=key, prices=listed)
                except BaseException:
                    held[payer] -= need  # a failed call has no measured cost
                    raise
                held[payer] += res.cost_usd - need  # settle to the measured cost
                cost += res.cost_usd
                if res.cost_usd > need:
                    log.warning("call to %s cost $%.6f, above its $%.6f reservation", slug,
                                res.cost_usd, need)
                return res
            return chat_fn

        async def one(ep, pk: ProbeKey):
            messages, max_tokens = unique[pk]
            who = askers.get(pk) or list(range(len(sets)))
            chat_fn = bound_chat(who)
            async with sem:
                try:
                    if ep.role == "plant":
                        res = await fams[ep.family].call(chat_fn, ep.provider_slug, plan.model,
                                                         messages, max_tokens, ep.params or {},
                                                         self.rng)
                    else:
                        res = await chat_fn(ep.provider_slug, plan.model, messages,
                                            max_tokens=max_tokens, temperature=0)
                except SpendRefused:
                    refused.add((ep.label, pk))  # the asking sets' own budgets; never sent
                    refused_sets.update(who)
                    return Unavailable()
                except (EndpointUnavailable, RateLimited) as exc:
                    log.info("%s unavailable for one probe (%s)", ep.label, type(exc).__name__)
                    return Unavailable()
                except CreditExhausted:
                    raise
                except Exception as exc:
                    log.warning("%s probe failed (%s)", ep.label, _brief(exc))
                    return Unavailable()
            if res.status != "ok":
                return Unavailable()
            return ProbeResult(text=res.text, tokens=res.tokens, logprobs=res.logprobs)

        queues = [[(ep, pk) for pk in dict.fromkeys(pks) for ep in plan.endpoints]
                  for pks in sets]
        order: dict[tuple[str, ProbeKey], tuple] = {}
        for i in range(max((len(q) for q in queues), default=0)):
            for q in queues:  # round-robin across sets
                if i < len(q):
                    order.setdefault((q[i][0].label, q[i][1]), q[i])
        for ep in plan.endpoints:  # any probe no set listed (never in the round loop)
            for pk in unique:
                order.setdefault((ep.label, pk), (ep, pk))
        tasks = {asyncio.create_task(one(ep, pk)): call for call, (ep, pk) in order.items()}
        results: dict[tuple[str, ProbeKey], ProbeResult | Unavailable] = {}
        loop = asyncio.get_running_loop()
        end = loop.time() + self.probe_budget_s
        pending = set(tasks)
        try:
            while pending:
                remaining = end - loop.time()
                if remaining <= 0:
                    break
                done, pending = await asyncio.wait(pending, timeout=remaining,
                                                   return_when=asyncio.FIRST_EXCEPTION)
                failed: BaseException | None = None
                for t in done:  # retrieve every outcome, so no exception goes unobserved
                    exc = t.exception()
                    if exc is not None:
                        failed = failed or exc
                    else:
                        results[tasks[t]] = t.result()
                if failed is not None:
                    raise failed
        finally:
            for t in pending:
                t.cancel()
        if pending:
            log.warning("probe budget of %.0f s ran out: %d calls marked unavailable",
                        self.probe_budget_s, len(pending))
        for t in pending:
            results[tasks[t]] = Unavailable()
        if refused:
            log.warning("spend cap: %d of %d probe sets hit their $%.4f budget; %d calls not "
                        "sent ($%.4f measured)", len(refused_sets), len(sets), budget,
                        len(refused), cost)
        if cost > self.settings.round_spend_cap_usd:  # guard only: the set bound prevents it
            log.error("round spend $%.4f passed the $%.4f round cap", cost,
                      self.settings.round_spend_cap_usd)
        return results, cost, refused, len(refused_sets)

    # ---- the round --------------------------------------------------------------------

    async def run_round(self) -> RoundOutcome:
        netuid = self.settings.netuid
        if not self._store_loaded:
            await self.store.load()
            self._store_loaded = True
        previous = max(self.state.last_round_id, self.store.last_round_id)
        if previous:
            await self._record_incentive(previous)
        registry = [p for p in await self.router.fetch_registry(self.model) if p.supports_logprobs]
        round_id = previous + 1
        plan = make_plan(round_id, registry, self.rng, self.families, model=self.model)
        self.plan = plan
        digest = plan_hash(plan)
        block = await self.chain.commit_plan_hash(netuid, digest)
        self.state.last_round_id = round_id
        self.state.save()
        reveal_round = self._reveal_round()
        labels = [e.label for e in plan.endpoints]
        self.store.start_round(round_id, labels, reveal_round)
        self.store.record_plan_commit(digest, block)  # published with the sealed hashes
        log.info("round %d: plan %s committed at block %d, reveal drand round %d",
                 round_id, digest[:12], block, reveal_round)
        try:
            return await self._finish_round(plan, registry, digest, reveal_round)
        except CreditExhausted:
            log.error("round %d: OpenRouter credit exhausted; pausing (no new rounds)", round_id)
            self.paused = True
            await self._publish("paused status", self.store.set_status("paused_credit"))
            return RoundOutcome(round_id, "paused_credit", reveal_round, digest)
        except BaseException:
            self.store.abort_round()  # entry -> "failed", carried by the next index write
            raise

    async def _record_incentive(self, round_id: int) -> None:
        """Chain incentive per miner kind, recorded for `round_id` (the previous round)."""
        try:
            neurons = await self.chain.miners(self.settings.netuid)
            inc = await self.chain.incentive(self.settings.netuid)
            kinds = self._kinds()
            by_kind: dict[str, float] = {}
            for n in self._select_miners(neurons):
                kind = kinds.get(n.hotkey, EXTERNAL)
                by_kind[kind] = by_kind.get(kind, 0.0) + float(inc.get(n.uid, 0.0))
            self.store.record_incentive(round_id, by_kind)
            log.info("incentive after round %d: %s", round_id,
                     {k: round(v, 4) for k, v in sorted(by_kind.items())})
        except Exception as exc:
            log.warning("could not read incentive (%s)", _brief(exc))

    async def _finish_round(self, plan: RoundPlan, registry: list[ProviderInfo], digest: str,
                            reveal_round: int) -> RoundOutcome:
        netuid = self.settings.netuid
        round_id = plan.round_id
        neurons = await self.chain.miners(netuid)
        self.store.set_registered_hotkeys([n.hotkey for n in neurons])  # web API callers
        miners = self._select_miners(neurons)
        kinds = self._kinds()
        meta = {n.hotkey: (n.uid, kinds.get(n.hotkey, EXTERNAL)) for n in miners}

        suites = await asyncio.gather(*(self._get_suite(n, round_id, reveal_round)
                                        for n in miners))
        asked = {n.hotkey: (n, s) for n, s in zip(miners, suites, strict=True) if s is not None}
        keys_of = {hk: probe_keys(suite) for hk, (_n, suite) in asked.items()}

        # Probe sets: identical suites (Sybil copies) are one set with one budget. At most
        # max_probed_sets are probed, picked uniformly at random when there are more; the
        # miners of the others are not scored this round (no score, EMA untouched).
        all_sets = list(dict.fromkeys(tuple(keys) for keys in keys_of.values()))
        picked = set(all_sets)
        if len(all_sets) > self.settings.max_probed_sets:
            picked = set(self.rng.sample(all_sets, self.settings.max_probed_sets))
        unprobed = {hk for hk, keys in keys_of.items() if tuple(keys) not in picked}
        if unprobed:
            log.warning("round %d: %d probe sets, only %d probed; %d miners not scored this round",
                        round_id, len(all_sets), len(picked), len(unprobed))
        probed = {hk: v for hk, v in asked.items() if hk not in unprobed}
        unique: dict[ProbeKey, tuple] = {}
        for hk, (_n, suite) in probed.items():
            for pk, probe in zip(keys_of[hk], suite.probes, strict=True):
                unique.setdefault(pk, ([m.model_dump() for m in probe.messages], probe.max_tokens))
        probe_sets = [list(keys) for keys in all_sets if keys in picked]
        results, cost, refused, refused_sets = await self._run_probes(
            plan, registry, unique, probe_sets)
        spend = {"per_set_cap": self.settings.set_spend_cap_usd,
                 "round_cap": self.settings.round_spend_cap_usd, "sets_total": len(all_sets),
                 "sets_probed": len(probe_sets), "sets_refused_calls": refused_sets}
        unavailable = set()
        for lb in [e.label for e in plan.endpoints]:
            # calls refused for spend never count: spend never makes an endpoint unavailable
            mine = [r for call, r in results.items() if call[0] == lb and call not in refused]
            if mine and sum(isinstance(r, Unavailable) for r in mine) >= UNAVAILABLE_SHARE * len(mine):
                unavailable.add(lb)
        log.info("round %d: %d unique probes, %d calls, $%.4f, unavailable %s", round_id,
                 len(unique), len(results), cost, sorted(unavailable))

        async def respond(hk):
            n, _suite = probed[hk]
            er = EndpointResponses(round_id=round_id, reveal_round=reveal_round, results={
                e.label: [results[(e.label, pk)] for pk in keys_of[hk]] for e in plan.endpoints})
            return hk, await self._get_sealed(n, er)

        sealed = {hk: s for hk, s in await asyncio.gather(*(respond(hk) for hk in probed))
                  if s is not None}
        await self._publish("sealed hashes", self.store.record_sealed(
            {hk: hashlib.sha256(bytes.fromhex(s)).hexdigest() for hk, s in sealed.items()}))

        deadline = max(0.0, timelock.reveal_time(reveal_round).timestamp() - time.time())
        deadline += OPEN_GRACE_S
        opened = await asyncio.gather(*(self._open(hk, s, round_id, deadline)
                                        for hk, s in sealed.items()))
        # unprobed miners are left out of scoring entirely (not zeroed)
        verdicts: dict[str, Verdicts | None] = {hk: None for hk in meta if hk not in unprobed}
        verdicts.update(zip(sealed, opened, strict=True))

        scores = scoring.round_scores(plan, verdicts, unavailable)
        ema = scoring.ema({hk: v for hk, v in self.state.ema.items() if hk not in unprobed},
                          scores)
        ema.update({hk: v for hk, v in self.state.ema.items() if hk in unprobed})  # untouched
        self.state.ema = {hk: v for hk, v in ema.items() if hk in meta}
        self.state.save()
        uid_of = {hk: uid for hk, (uid, _k) in meta.items()}
        weights = scoring.to_weights(self.state.ema, uid_of)
        weights_set = await self._set_weights(weights)

        available = plan.model_copy(update={
            "endpoints": [e for e in plan.endpoints if e.label not in unavailable]})
        real = scoring.real_target_verdicts(available, verdicts, scores)
        valid = any(v is not None for v in verdicts.values())
        head = scoring.headline(plan, verdicts, scores, unavailable) if valid else None
        signed = signed_verdict_list(self.wallet, model=plan.model, round_id=round_id,
                                     real_verdicts=real)
        await self._refresh_registered(netuid)
        await self._publish("reveal", self.store.reveal_round(
            plan, scores, verdicts, real, head, cost, signed, unavailable=unavailable,
            miners=meta, ema=self.state.ema, weights=weights if weights_set else {},
            spend=spend, unprobed=unprobed))
        if head is None:
            log.warning("round %d revealed with no valid verdicts (none opened), $%.4f",
                        round_id, cost)
        else:
            log.info("round %d revealed: caught %.1f%%, false accusations %.1f%%, $%.4f",
                     round_id, head.caught_pct, head.false_accusation_pct, cost)
        return RoundOutcome(round_id, "revealed", reveal_round, digest, scores, dict(self.state.ema),
                            weights, weights_set, head, cost, unavailable, verdicts,
                            {hk: kind for hk, (_uid, kind) in meta.items()}, spend, unprobed)

    async def _refresh_registered(self, netuid: int) -> None:
        """Re-read the metagraph for the reveal-time index (best effort: on failure the
        seal-time list stands)."""
        try:
            neurons = await self.chain.miners(netuid)
        except Exception as exc:
            log.warning("could not refresh registered hotkeys (%s)", _brief(exc))
            return
        self.store.set_registered_hotkeys([n.hotkey for n in neurons])

    async def _set_weights(self, weights: dict[int, float]) -> bool:
        if not weights:
            log.info("all EMA scores are zero; not setting weights")
            return False
        try:
            head = await self.chain.block()
            last = self.state.last_weights_block
            if last is not None and 0 <= head - last < WEIGHTS_RATE_LIMIT_BLOCKS:
                log.info("weights rate limit: %d blocks since the last set; skipping",
                         head - last)
                return False
            for attempt in range(WEIGHTS_ATTEMPTS):
                try:
                    await self.chain.set_weights(self.settings.netuid, weights)
                    break
                except Exception as exc:
                    # Commit-reveal weights carry a drand reveal round the SDK estimates from
                    # block time; on 0.25 s blocks it can land on an already stored round.
                    if STALE_DRAND not in str(exc) or attempt == WEIGHTS_ATTEMPTS - 1:
                        raise
                    await asyncio.sleep(self.weights_retry_s)
        except Exception as exc:
            log.warning("set_weights failed (%s); continuing", _brief(exc))
            return False
        self.state.last_weights_block = head
        self.state.save()
        return True

    async def keep_alive(self, interval: int) -> bool:
        """Re-submit the current EMA weights if `interval` blocks passed since the last set.
        Returns whether weights were set. Never raises."""
        try:
            head = await self.chain.block()
            last = self.state.last_weights_block
            if last is not None and 0 <= head - last < interval:
                return False
            neurons = await self.chain.miners(self.settings.netuid)
            uid_of = {n.hotkey: n.uid for n in neurons if n.hotkey != self.self_ss58}
            weights = scoring.to_weights(self.state.ema, uid_of)
            if not weights:
                return False
            log.info("weights keep-alive at block %d (last set %s, interval %d)",
                     head, last, interval)
            return await self._set_weights(weights)
        except Exception as exc:
            log.warning("weights keep-alive failed (%s); continuing", _brief(exc))
            return False

    async def _keepalive_interval(self) -> int:
        try:
            hp = await self.chain.hyperparameters(self.settings.netuid) or {}
            return keepalive_interval(hp)
        except Exception as exc:
            log.warning("could not read hyperparameters (%s); keep-alive every %d blocks",
                        _brief(exc), WEIGHTS_RATE_LIMIT_BLOCKS + 5)
            return WEIGHTS_RATE_LIMIT_BLOCKS + 5

    async def between_rounds(self, until: float) -> None:
        """Wait until monotonic time `until`, keeping the weights alive."""
        interval = await self._keepalive_interval()
        log.info("weights keep-alive every %d blocks until the next round", interval)
        while (left := until - time.monotonic()) > 0:
            await self.keep_alive(interval)
            await asyncio.sleep(min(left, self.keepalive_poll_s))

    async def run_forever(self) -> None:
        announced = False
        while True:
            started = time.monotonic()
            if self.paused:
                if not announced:
                    log.error("paused: OpenRouter credit exhausted. Top up and restart.")
                    announced = True
            else:
                try:
                    await self.run_round()
                except asyncio.CancelledError:
                    raise
                except Exception:
                    log.exception("round failed; next round after the usual spacing")
            await self.between_rounds(started + self.settings.round_seconds)


def _brief(exc: BaseException) -> str:
    return f"{type(exc).__name__}: {str(exc)[:160]}"
