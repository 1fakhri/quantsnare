"""The validator round loop.

One round, in order:
  1. registry     logprob-capable endpoints of the model (OpenRouter, public)
  1b. health      one identical minimal call per registry endpoint (max_tokens 1, temperature 0,
                  QS_HEALTH_TIMEOUT_S, <= 8 at once), before any plan exists: an endpoint that
                  errors, times out or answers malformed sits this round out (re-checked next
                  round). A dead reference hands over to the next fp16/bf16 endpoint; with none,
                  the round fails before the commit (ReferenceUnavailable) and spends nothing
                  more. Health spend is in cost_usd and starts the round's held total.
                  The other providers that mutations call get the same check, plus one of a probe's length:
                  no plant uses one that fails it.
  2. plan         20 anonymised endpoints: targets, controls, planted mutations
  3. commit       sha256 of the canonical plan on chain, before any provider is called
  4. probes       POST /probes to every miner (parallel, 10 s, <= 64 KB reply)
  5. run          every unique probe once per endpoint, through its family wrapper (<= 6 at once),
                  and our own canary calls, which decide which endpoints are available
  6. responses    POST /responses (results only: text, tokens, logprobs); collect the sealed
                  verdicts and publish their sha256 before the reveal round
  7. open         all sealed verdicts concurrently once the drand reveal round is out, with its
                  signature, fetched once from the first good relay (beacon.py)
  8. score  9. set weights  10. publish the reveal (Blob store)
Chain incentive is read at the start of the next round and recorded for the previous one
(commit-reveal weights need a reveal and an epoch before they move incentive).

Between rounds run_forever keeps the validator active: it re-submits the current EMA weights
every max(weights_rate_limit + 5, activity_cutoff // 2) blocks (subnet hyperparameters), so the
chain never drops it as inactive during a long QS_ROUND_SECONDS gap. No Blob writes and no
OpenRouter calls; all-zero EMA means skip; failures are logged, never raised. A keep-alive whose
set_weights keeps failing backs off: retried after 12 s, 24 s, 48 s, ... (doubling from the poll),
capped at the keep-alive interval (a full interval of blocks since the last try always allows one).

Probe dedupe: probes are keyed by the canonical JSON of {messages, max_tokens} plus their
occurrence index within the asking miner's suite. Identical probes from different miners
(the cheap adversaries, the Sybils) run once per endpoint and share the result; a probe a
suite repeats on purpose (the reference's det_repeat pair) still runs twice.

Spend cap (security review L-1): each unique probe set (identical suites in any order, e.g.
Sybil copies, are one set) has a fixed budget, QS_SET_SPEND_CAP_USD (default $0.18). A probe is
admitted or refused whole, on every endpoint at once, against one uniform plan-blind worst case
per call (so a refusal reveals no label); each call then settles to its measured cost, keeps
the reservation when it failed after it may have been sent, and is refunded only if it never
left. A set never overshoots, no probe is refused because of another set's spend, and refused
calls never make an endpoint unavailable (their miners get Unavailable: missing p = 0.5). The
round-level held total is a hard limit at QS_ROUND_SPEND_CAP_USD. At most
floor(QS_ROUND_SPEND_CAP_USD / QS_SET_SPEND_CAP_USD) sets are probed per round, by fair rotation
(oldest last-probed first, random tiebreak; see _pick_sets); miners whose set was not picked are
not scored that round (no score, EMA untouched, `unprobed: true` in the document). The round
document records spend = {per_set_cap, round_cap, sets_total, sets_probed, sets_refused_calls}.
Each round starts again from $0; the pre-round health check spends first (in cost_usd and in the
round-level held total), and the round document records health = {checked, dropped,
reference} (reference: the slug the round actually audited against, the stand-in or the usual one).

Restarts: every round records its start time in the state file before its first paid call, and
run_forever starts the first round when that time + QS_ROUND_SECONDS has passed (see
_first_round_in), never before QS_STARTUP_GRACE_SECONDS. A restart loop therefore pays for at most
one round per interval, also when the round itself kills the process.
A public index that cannot be read (store.load) skips the round before any spend, write or recorded
start: the round stays due and is tried again after INDEX_RETRY_S, doubling to INDEX_RETRY_MAX_S.
So does a drand beacon that no relay can serve (beacon.check), since the round could not be opened,
and a provider registry that cannot be read.

Our own connection lost while asking (steps 4 to 6): that would look like every provider and miner
failing, so it is watched separately (uplink.py), by a check no miner can influence. Two misses in a row
stop the paid calls, and the round is published as "failed" (validator_offline). So does OpenRouter itself
being down while paid calls are made, since all of them go through it (provider_unreachable; no longer once
the provider answers are in), and a reveal too close for miners to seal (too_late_to_seal). EMA, weights and
the probe rotation stay as they were.

Too few plants or controls available (scoring.MIN_PLANTS, MIN_CONTROLS): "all clean" or "all flagged" would be
a winning answer, so the round is "failed" as well (too_few_scorable). Miners could want that, to freeze the
scores, so they have no say in it: our own canary calls alone decide which endpoints are available, a rate limit
is waited out, and every probe set has its own share of the provider calls (_run_probes). A miner whose probes fail at an available
endpoint is scored there like anyone else.

Beacon lost during a round: the signature is asked for again for up to BEACON_WAIT_S. Without it no
verdict can be judged, so nobody is: the round is published as "failed", EMA and weights stay as
they were. Whether the beacon answered never depends on a miner: a signature is checked against our own
canary, and with a good one, a verdict that doesn't open is its miner's 0.

A CreditExhausted anywhere aborts the round unscored, writes status paused_credit and stops
run_forever from starting new rounds (the process stays alive). Any other per-miner or
per-endpoint failure is isolated: that call is Unavailable, the miner scores 0. That holds
whatever a miner sends: text, sizes, encodings and sealed verdicts are checked before use, and log
lines quote them escaped (untrusted.py). Any
other error that escapes the round marks its index entry "failed" (published with the next
index write) and is re-raised to run_forever, which logs it and waits for the next round.
"""

from __future__ import annotations

import asyncio
import dataclasses
import hashlib
import json
import logging
import math
import os
import random
import time
from collections import Counter, deque
from collections.abc import Awaitable, Callable, Collection
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from bittensor import timelock

from . import auth, scoring
from .axon_policy import AxonPolicy
from .beacon import Beacon, BeaconUnreachable, Signature
from .config import Settings
from .mutations import PARAM_DRAWS, second_provider, second_providers
from .openrouter import (
    CreditExhausted,
    EndpointUnavailable,
    NotConnected,
    OpenRouterError,
    RateLimited,
)
from .plan import (
    CLEAN_QUANTS,
    MODEL,
    N_CONTROLS,
    N_PLANTS,
    N_TARGETS,
    Endpoint,
    RoundPlan,
    make_plan,
    plan_hash,
)
from .protocol import (
    EndpointResponses,
    ProbeResult,
    ProbeSuite,
    Unavailable,
    Verdicts,
    decode_verdicts,
)
from .sealing import SealError, open_sealed, reveal_round_after
from .store import (
    BlobBudgetExhausted,
    IndexUnreadable,
    Store,
    StoreError,
    WriteBudget,
    signed_verdict_list,
)
from .types import ChatResult, MutationFamily, Neuron, ProviderInfo
from .untrusted import NO_COMPRESSION, BodyRefused, brief, read_body
from .uplink import Uplink

log = logging.getLogger("quantsnare.validator")

MAX_REPLY_BYTES = 64 * 1024
MINER_TIMEOUT_S = 10.0
PROBE_SLOTS = 6  # provider calls at once for all probe sets, shared equally (_run_probes)
# Our own test calls decide whether an endpoint is available this round; miners' calls never do. Each
# endpoint gets up to CANARIES of them over the probe phase, through the same path as its probes (for a
# plant: its mutation), and a plant that mixes two providers gets as many for each of them. Fixed size, and
# a fresh number each time, so no cache answers.
CANARIES = 5
CANARY_TEXT = "Repeat: {:06d}"
CANARY_MAX_TOKENS = 1
CANARY_SLOTS = 4  # their own, and enough that even 20 endpoints that all hang are settled in time
CANARY_TIMEOUT_S = 15.0
PROBE_BUDGET_S = 240.0  # hard cap on the provider phase; late calls become Unavailable
MARGIN_S = 20.0
PUBLISH_S = 5.0  # of the margin: kept for publishing the sealed hashes before the reveal
EXTRA_DRAND_ROUNDS = 2
MAX_REVEAL_AHEAD_S = 30 * 60
# No signature at the reveal: how long to keep asking, and how often (the gap doubles). Everything is
# paid for by then, so waiting is cheap, and an hour outlasts a relay restart or a short network
# outage. It is at most half the round spacing, so the next round is never late; and with rounds
# every 1,800 blocks, 300 more stay under the 2,500-block keep-alive, which runs during the wait anyway.
BEACON_WAIT_S = 3600.0
BEACON_POLL_S, BEACON_POLL_MAX_S = 3.0, 60.0
WEIGHTS_RATE_LIMIT_BLOCKS = 100
WEIGHTS_ATTEMPTS = 3
STALE_DRAND = "Reveal round is older than the most recently stored DRAND round"
UNAVAILABLE_SHARE = 0.5  # of an endpoint's canaries
KEEPALIVE_POLL_S = 12.0
RATE_LIMIT_WAIT_S = 10.0  # a call answered 429 goes back in its set's queue for this long, doubled each time
RATE_LIMIT_MAX_WAIT_S = 60.0  # and never longer, whatever Retry-After says
FAIL_PACE_S = 1.0  # a failed probe call keeps its slot this long: a short 5xx burst can't burn a whole set
CONNECT_RETRY_S = 1.0  # between tries of a provider call that could not connect
STOP_POLL_S = 0.5  # how soon the provider phase notices that it must stop (uplink.py)
# a round skipped because the public index, the beacon or the registry is unreadable, or a failed round whose
# index write failed: next try, doubling up to the maximum
INDEX_RETRY_S = 300.0
INDEX_RETRY_MAX_S = 3600.0
EXTERNAL = "external"
# why a round was published as "failed" (`reason` in its index entry; the website knows these strings)
BEACON_UNREACHABLE = "beacon_unreachable"
VALIDATOR_OFFLINE = "validator_offline"
PROVIDER_UNREACHABLE = "provider_unreachable"
TOO_LATE_TO_SEAL = "too_late_to_seal"
TOO_FEW_SCORABLE = "too_few_scorable"
# Pre-round provider health check: the same request for every endpoint, before any plan exists.
HEALTH_MESSAGES: tuple[dict[str, str], ...] = ({"role": "user", "content": "Hi"},)
HEALTH_MAX_TOKENS = 1
PROBE_CHECK_MAX_TOKENS = 16  # as the reference miner's shortest probes: some providers refuse one token, or more
HEALTH_CONCURRENCY = 8
# Declared quantizations that may stand in for a reference that failed its health check.
REFERENCE_STAND_IN_QUANTS = ("fp16", "bf16")

Opener = Callable[[str, Signature], Awaitable[bytes]]
ProbeKey = tuple[str, int]  # (canonical {messages, max_tokens}, occurrence within the suite)


Target = tuple[str, str]  # (provider slug, model) a call goes to


def canary_messages(seed: int) -> list[dict[str, str]]:
    return [{"role": "user", "content": CANARY_TEXT.format(seed % 10**6)}]


@dataclass(frozen=True)
class Canary:
    """One test call to `ep`; with this `seed` its family sends it to `target`."""

    ep: Endpoint
    target: Target
    seed: int

    @property
    def messages(self) -> list[dict[str, str]]:
        return canary_messages(self.seed)


@dataclass(frozen=True)
class Later:
    """The provider answered 429 and asked for `seconds` (0: it named no time)."""

    seconds: float


class MinerError(Exception):
    """A miner answered badly (status, size, timeout, shape). Never fatal to the round."""


class RegistryUnreadable(Exception):
    """The provider registry could not be read, before anything was paid."""


class ReferenceUnavailable(ValueError):
    """The reference failed its health check and no fp16/bf16 endpoint can stand in."""


def healthy_pool(registry: list[ProviderInfo], dropped: set[str],
                 excluded: Collection[str] = frozenset()) -> list[ProviderInfo]:
    """The registry minus the endpoints that failed the health check. When every reference is
    among them, the first healthy, non-excluded endpoint (registry order) declaring fp16 or bf16
    becomes the reference for this round; with none, ReferenceUnavailable. An excluded provider
    (QS_EXCLUDED_CLEAN_PROVIDERS) never stands in. An empty clean pool is left to make_plan's
    ValueError."""
    pool = [p for p in registry if p.slug not in dropped]
    refs = [p for p in registry if p.is_reference]
    if refs and all(r.slug in dropped for r in refs):
        stand_in = next((p for p in pool if p.declared_quant in REFERENCE_STAND_IN_QUANTS
                         and p.slug not in excluded), None)
        if stand_in is None:
            raise ReferenceUnavailable(
                f"reference {', '.join(r.slug for r in refs)} failed its health check and no "
                f"healthy {'/'.join(REFERENCE_STAND_IN_QUANTS)} endpoint can stand in")
        pool = [dataclasses.replace(p, is_reference=True) if p is stand_in else p for p in pool]
    return pool


@dataclass
class RoundOutcome:
    round_id: int
    status: str  # revealed | paused_credit | failed (with a published reason); other failures raise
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
    health: dict[str, Any] = field(default_factory=dict)  # {checked, dropped, reference}


def prompt_token_bound(messages: list[dict]) -> int:
    """An upper bound on prompt tokens: byte-level BPE (Qwen) never makes more tokens than
    UTF-8 bytes, plus 8 tokens of chat template per message and 8 for the reply header."""
    return sum(len(str(m.get("content", "")).encode("utf-8")) + 8 for m in messages) + 8


def worst_case_usd(messages: list[dict], max_tokens: int, p_in: float, p_out: float,
                   overhead_tokens: int = 0) -> float:
    """max_tokens x completion price + (prompt token bound + overhead) x prompt price."""
    return max_tokens * p_out + (prompt_token_bound(messages) + overhead_tokens) * p_in


def uniform_prices(registry: list[ProviderInfo], fallback_per_token: float) -> tuple[float, float]:
    """(prompt, completion) USD per token for every reservation of a round: the highest price
    the registry lists, or the fallback when that is higher (the fallback also covers the
    sibling model, which the registry does not list). One price for every endpoint, so a
    reservation never depends on which provider or family sits behind a label."""
    top_in = max((p.price_in for p in registry), default=0.0)
    top_out = max((p.price_out for p in registry), default=0.0)
    return max(top_in, fallback_per_token), max(top_out, fallback_per_token)


def max_family_overhead(families: list[MutationFamily]) -> int:
    """The most prompt tokens any family adds to the miner's messages."""
    return max((int(getattr(f, "max_overhead_tokens", 0)) for f in families), default=0)


REFERENCE_CHECK_SEEDS = 16


def reference_reservations(registry: list[ProviderInfo], fallback_per_token: float,
                           overhead: int, round_id: int, n_endpoints: int = 20,
                           ) -> tuple[float, float]:
    """(largest single probe, largest whole suite) that an honest reference suite reserves at
    these prices: n_endpoints x worst_case_usd per probe, over REFERENCE_CHECK_SEEDS sample
    secrets for this round (the suite's shape is fixed; only filler and codes vary)."""
    from .miner.reference import build_suite

    p_in, p_out = uniform_prices(registry, fallback_per_token)
    single = whole = 0.0
    for i in range(REFERENCE_CHECK_SEEDS):
        secret = hashlib.sha256(b"reference-check|%d" % i).digest()
        probes = build_suite(secret, round_id).probes.probes
        per = [n_endpoints * worst_case_usd([m.model_dump() for m in p.messages], p.max_tokens,
                                            p_in, p_out, overhead) for p in probes]
        single, whole = max(single, *per), max(whole, sum(per))
    return single, whole


Call = tuple[str, ProbeKey]  # (endpoint label, probe)


def canary_worst_case_usd(p_in: float, p_out: float, overhead_tokens: int = 0) -> float:
    """The most one canary call can cost."""
    return worst_case_usd([{"role": "user", "content": CANARY_TEXT.format(0)}], CANARY_MAX_TOKENS,
                          p_in, p_out, overhead_tokens)


def canary_budget_usd(p_in: float, p_out: float, families: list[MutationFamily]) -> float:
    """The most all canaries of a round can cost: every plant may be of the dearest family, which adds a
    hidden prompt or a second provider."""
    def plant(fam: MutationFamily) -> float:
        mixes = second_provider(fam, "", fam.sample_params(random.Random(0)), MODEL) is not None
        return (1 + mixes) * canary_worst_case_usd(p_in, p_out, max_family_overhead([fam]))

    plain = N_TARGETS + N_CONTROLS
    return CANARIES * (plain * canary_worst_case_usd(p_in, p_out)
                       + N_PLANTS * max(map(plant, families), default=0.0))


def canaries_decide(answers: list[bool]) -> bool | None:
    """Is the endpoint available? None while canaries still to come could change that."""
    failed = answers.count(False)
    if failed >= CANARIES * UNAVAILABLE_SHARE:
        return False
    return True if len(answers) - failed > CANARIES * (1 - UNAVAILABLE_SHARE) else None


def _sent(exc: BaseException) -> bool:
    """Whether a failed router call may have reached OpenRouter (and may be billed). Only body
    validation (ValueError), a missing key (a bare OpenRouterError) and a connection that never came
    about (NotConnected) fail before sending."""
    return not (isinstance(exc, (ValueError, NotConnected)) or type(exc) is OpenRouterError)


async def _default_opener(sealed_hex: str, signature: Signature) -> bytes:
    return await asyncio.to_thread(open_sealed, sealed_hex, signature)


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
    """EMA, last round id and start time, last weights block, the Blob write log (rolling 30-day
    budget), the probe-set rotation (hotkey -> round last probed, or first seen - 0.5) and the
    revealed rounds of the last public index seen, persisted as JSON (survives restarts)."""

    def __init__(self, path: Path | None):
        self.path = path
        self.ema: dict[str, float] = {}
        self.last_round_id = 0
        # unix time the last round started to spend; None = never recorded, inf = unreadable
        self.last_round_started_at: float | None = None
        self.published_rounds: list[int] | None = None  # see Store.attach_published
        self.last_weights_block: int | None = None
        self.blob_writes: list[float] = []  # unix times of Blob API calls (WriteBudget)
        self.rotation: dict[str, float] = {}  # fair probe-set rotation (see _pick_sets)
        if path and path.exists():
            try:
                data = json.loads(path.read_text("utf-8"))
                self.ema = {str(k): float(v) for k, v in data.get("ema", {}).items()}
                self.last_round_id = int(data.get("last_round_id", 0))
                self.last_weights_block = data.get("last_weights_block")
                self.blob_writes = [float(t) for t in data.get("blob_writes", [])]
                self.rotation = {str(k): float(v) for k, v in data.get("rotation", {}).items()}
                self.last_round_started_at = _unix_time(data.get("last_round_started_at"))
                # a file from before this field: once a round was committed, an index exists
                published = data.get("published_rounds", [] if self.last_round_id else None)
                self.published_rounds = (None if published is None
                                         else [int(i) for i in published])
            except (ValueError, TypeError, AttributeError):
                log.warning("validator state file unreadable; starting fresh")
                self.last_round_started_at = math.inf
                self.published_rounds = []  # assume an index exists: a 404 is then no first run

    def save(self) -> None:
        if not self.path:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"ema": self.ema, "last_round_id": self.last_round_id,
                                   "last_round_started_at": self.last_round_started_at,
                                   "published_rounds": self.published_rounds,
                                   "last_weights_block": self.last_weights_block,
                                   "blob_writes": self.blob_writes,
                                   "rotation": self.rotation}), "utf-8")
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
        beacon: Beacon | None = None,
        uplink: Uplink | None = None,
        state_path: str | os.PathLike | None = None,
        rng: random.Random | None = None,
        model: str = MODEL,
        miner_timeout_s: float = MINER_TIMEOUT_S,
        probe_budget_s: float = PROBE_BUDGET_S,
        fail_pace_s: float = FAIL_PACE_S,
        margin_s: float = MARGIN_S,
        weights_retry_s: float = 2.0,
        keepalive_poll_s: float = KEEPALIVE_POLL_S,
        clock: Callable[[], float] = time.monotonic,
        wall: Callable[[], float] = time.time,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ):
        self.settings = settings
        self.chain = chain
        self.router = router
        self.families = families
        self.store = store
        self.http = http
        self.axon_policy = AxonPolicy.for_settings(settings)
        self.opener = opener
        self.beacon = beacon or Beacon()
        self.uplink = uplink or Uplink()
        self.rng = rng or random.SystemRandom()
        self.model = model
        self.miner_timeout_s = miner_timeout_s
        self.probe_budget_s = probe_budget_s
        self.fail_pace_s = fail_pace_s
        self.margin_s = margin_s
        self.weights_retry_s = weights_retry_s
        self.keepalive_poll_s = keepalive_poll_s
        self.clock = clock
        self.wall = wall
        self.sleep = sleep
        # keep-alive backoff after failed set_weights: consecutive failures, the earliest clock
        # time of the next try, and the head block of the last failed try (the interval cap)
        self._ka_failures = 0
        self._ka_retry_at = 0.0
        self._ka_failed_block = 0
        self.state = ValidatorState(Path(state_path) if state_path else None)
        self.budget = WriteBudget(settings.blob_max_writes_30d, self.state.blob_writes,
                                  on_change=self.state.save)
        store.attach_budget(self.budget)
        store.attach_published(self.state.published_rounds, self._save_published)
        self.wallet = chain.wallet
        self.self_ss58 = chain.wallet.hotkey.ss58_address
        self.paused = False
        self.plan: RoundPlan | None = None
        self._store_loaded = False
        self._skips = 0  # tries in a row skipped for an unreadable index, beacon or registry
        self._weights_held = False  # the last round's weights hit the chain's rate limit

    # ---- helpers ----------------------------------------------------------------------

    def _save_published(self, ids: list[int]) -> None:
        self.state.published_rounds = ids
        self.state.save()

    async def _load_store(self) -> None:
        """Read the public history once per process; IndexUnreadable if that is not possible."""
        if not self._store_loaded:
            await self.store.load(sleep=self.sleep)
            self._store_loaded = True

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

    def _select_miners(self, neurons: list[Neuron], *, log_skipped: bool = False) -> list[Neuron]:
        """Every neuron serving an axon the policy lets us dial, except ourselves. Stake does not
        decide: on a fast local chain miners earn alpha stake quickly. On a public network a
        private, loopback or link-local axon is never dialled (SSRF guard; QS_AXON_ALLOW admits
        our own demo miners)."""
        serving = [n for n in neurons if has_axon(n) and n.hotkey != self.self_ss58]
        picked = [n for n in serving if self.axon_policy.allows(n.ip, n.port)]
        if log_skipped and len(picked) < len(serving):
            uids = sorted(n.uid for n in serving if n not in picked)
            log.info("skipped %d miners with a non-public axon not in QS_AXON_ALLOW (uids %s)",
                     len(uids), uids)
        return picked

    def _reveal_round(self) -> int:
        seconds = self.miner_timeout_s + self.probe_budget_s + self.miner_timeout_s + self.margin_s
        rr = reveal_round_after(seconds, now=self.wall()) + EXTRA_DRAND_ROUNDS
        if rr > timelock.round_at(self.wall() + MAX_REVEAL_AHEAD_S):
            raise ValueError("reveal round would be more than 30 minutes ahead")
        return rr

    async def _post_miner(self, miner: Neuron, path: str, body: bytes) -> Any:
        ip = self.axon_policy.checked(miner.ip, miner.port)  # defence in depth (SSRF)
        if ip is None:
            raise MinerError("axon address not allowed")
        headers = auth.sign_request(self.wallet, "POST", path, body, miner.hotkey)
        headers |= NO_COMPRESSION | {"content-type": "application/json"}
        host = f"[{ip}]" if ip.version == 6 else str(ip)  # the address the policy checked
        url = f"http://{host}:{miner.port}{path}"
        try:
            async with asyncio.timeout(self.miner_timeout_s):
                async with self.http.stream("POST", url, content=body, headers=headers,
                                            follow_redirects=False,
                                            timeout=self.miner_timeout_s) as resp:
                    if resp.status_code != 200:
                        raise MinerError(f"HTTP {resp.status_code}")
                    reply = await read_body(resp, MAX_REPLY_BYTES)  # never decompressed
        except TimeoutError as exc:
            raise MinerError("timeout") from exc
        except BodyRefused as exc:
            raise MinerError(str(exc)) from exc
        except MinerError:
            raise
        except Exception as exc:  # transport errors of any kind
            raise MinerError(type(exc).__name__) from exc
        try:
            return json.loads(reply)
        except ValueError as exc:
            raise MinerError("reply is not JSON") from exc

    async def _get_suite(self, miner: Neuron, round_id: int, reveal_round: int) -> ProbeSuite | None:
        body = json.dumps({"round_id": round_id, "reveal_round": reveal_round}).encode()
        try:
            return ProbeSuite.model_validate(await self._post_miner(miner, "/probes", body))
        except Exception as exc:  # MinerError or a schema error
            log.warning("miner uid %s: no usable probe suite (%s)", miner.uid, brief(exc))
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
            log.warning("miner uid %s: no usable sealed verdict (%s)", miner.uid, brief(exc))
            return None

    async def _reveal_signature(self, reveal_round: int) -> Signature | None:
        """The beacon signature that opens this round's verdicts, or None after BEACON_WAIT_S
        without one. Keeps the weights alive meanwhile."""
        end, delay, interval = None, BEACON_POLL_S, 0
        while (signature := await self.beacon.signature(reveal_round)) is None:
            now = self.clock()
            if end is None:
                wait = min(BEACON_WAIT_S, self.settings.round_seconds / 2)
                end, interval = now + wait, await self._keepalive_interval()
                log.warning("no drand relay has the signature of round %d; asking again for up to "
                            "%.0f s", reveal_round, wait)
            if now >= end:
                return None
            await self.keep_alive(interval)
            await self.sleep(min(delay, end - now))
            delay = min(delay * 2, BEACON_POLL_MAX_S)
        return signature

    async def _open(self, hotkey: str, sealed: str, round_id: int, signature: Signature):
        try:
            v = decode_verdicts(await self.opener(sealed, signature))
        except (SealError, ValueError) as exc:
            log.warning("verdict of %s unusable (%s)", hotkey[:8], brief(exc))
            return None
        except (asyncio.CancelledError, KeyboardInterrupt, SystemExit):
            raise
        except BaseException as exc:  # a panic in the native code is not an Exception
            log.warning("verdict of %s failed to open (%s)", hotkey[:8], brief(exc))
            return None
        if v.round_id != round_id:
            log.warning("verdict of %s is for round %s, not %s", hotkey[:8], v.round_id, round_id)
            return None
        return v

    # ---- provider phase ---------------------------------------------------------------

    def _check_reference_fits(self, registry: list[ProviderInfo], round_id: int) -> None:
        """Round start: log an ERROR when, at this registry's prices, one honest reference probe
        (20 x w, all endpoints) cannot fit the set cap (every such probe would be refused), and
        a warning when a whole reference suite reserved at once could exceed it (review N1)."""
        single, whole = reference_reservations(
            registry, self.settings.fallback_price_per_1k_usd / 1000,
            max_family_overhead(self.families), round_id)
        cap = self.settings.set_spend_cap_usd
        if single > cap:
            log.error("spend cap: a reference probe reserves $%.4f (20 endpoints x worst case) at "
                      "this registry's prices, above the $%.4f set cap: it would be refused every "
                      "round; raise QS_SET_SPEND_CAP_USD", single, cap)
        elif whole > cap:
            log.warning("spend cap: a whole reference suite reserves up to $%.4f at this "
                        "registry's prices, above the $%.4f set cap: some probes may be "
                        "refused", whole, cap)

    async def _health_check(self, registry: list[ProviderInfo]) -> tuple[set[str], float]:
        """(slugs that failed, spend in USD). One identical minimal call per endpoint
        (HEALTH_MESSAGES, max_tokens 1, temperature 0), HEALTH_CONCURRENCY at once, each cut at
        QS_HEALTH_TIMEOUT_S. It runs before the plan exists and is the same for every
        endpoint, so it carries no label information. An error, a timeout or an empty
        (malformed) reply fails the endpoint for this round.

        Spend: all calls are reserved up front at one uniform worst case (uniform_prices, as
        the probes); if they cannot fit the round cap the check raises ValueError and sends
        nothing. Each call then settles like a probe: measured cost when it returns, the
        reservation when it failed after it may have been sent, nothing when it never left.
        The settled total is returned; the round adds it to cost_usd and starts the round-level
        held total from it. CreditExhausted propagates once every call has finished."""
        p_in, p_out = uniform_prices(registry, self.settings.fallback_price_per_1k_usd / 1000)
        messages = [dict(m) for m in HEALTH_MESSAGES]
        w = worst_case_usd(messages, HEALTH_MAX_TOKENS, p_in, p_out)
        cap = self.settings.round_spend_cap_usd
        later = (canary_budget_usd(p_in, p_out, self.families)
                 + len(self._second_providers(registry))
                 * (w + worst_case_usd(messages, PROBE_CHECK_MAX_TOKENS, p_in, p_out)))
        if w * len(registry) + later > cap:
            raise ValueError(f"health checks of {len(registry)} endpoints and the canaries would reserve "
                             f"${w * len(registry) + later:.6f}, above the ${cap:.4f} round cap")
        outcomes = await self._health_calls(
            [(p.slug, self.model, HEALTH_MAX_TOKENS) for p in registry], registry)
        dropped: set[str] = set()
        cost = 0.0
        for p, (c, why) in zip(registry, outcomes, strict=True):
            cost += c
            if why is not None:
                dropped.add(p.slug)
                log.warning("health check: %s left out of this round (%s)", p.slug, why)
        return dropped, cost

    def _second_providers(self, registry: list[ProviderInfo]) -> set[tuple[str, str]]:
        """Every (slug, model) a plant of this registry may call besides its base."""
        bases = [p.slug for p in registry if p.is_reference or p.declared_quant in CLEAN_QUANTS]
        return second_providers(self.families, bases, self.model)

    async def _check_second_providers(self, registry: list[ProviderInfo], dropped: set[str],
                                      ) -> tuple[set[tuple[str, str]], float]:
        """(the second providers that plants may use this round, spend in USD). One must pass two calls: one
        token, as the canaries and the health check ask, and PROBE_CHECK_MAX_TOKENS, as probes do. For the
        audited model it must also be in the registry and have passed the health check, which was the
        first of the two. Like the health check, this runs before the plan and is the same for every round."""
        listed = {p.slug for p in registry}
        seconds = sorted(s for s in self._second_providers(registry)
                         if s[1] != self.model or (s[0] in listed and s[0] not in dropped))
        asks = [(slug, model, n) for slug, model in seconds
                for n in (HEALTH_MAX_TOKENS, PROBE_CHECK_MAX_TOKENS)
                if not (model == self.model and n == HEALTH_MAX_TOKENS)]
        outcomes = await self._health_calls(asks, registry)
        failed = {ask[:2]: why for ask, (_c, why) in zip(asks, outcomes, strict=True) if why is not None}
        for (slug, model), why in failed.items():
            log.warning("health check: no plant may use %s for %s this round (%s)", slug, model, why)
        return set(seconds) - failed.keys(), sum(c for c, _why in outcomes)

    async def _health_calls(self, asks: list[tuple[str, str, int]], registry: list[ProviderInfo],
                            ) -> list[tuple[float, str | None]]:
        """(settled cost, failure reason or None) for each (slug, model, max_tokens)."""
        p_in, p_out = uniform_prices(registry, self.settings.fallback_price_per_1k_usd / 1000)
        messages = [dict(m) for m in HEALTH_MESSAGES]
        prices = {p.slug: (p.price_in, p.price_out) for p in registry}
        key = self.settings.openrouter_api_key or ""
        timeout = self.settings.health_timeout_s
        sem = asyncio.Semaphore(HEALTH_CONCURRENCY)

        async def check(slug: str, model: str, max_tokens: int) -> tuple[float, str | None]:
            w = worst_case_usd(messages, max_tokens, p_in, p_out)
            async with sem:
                try:
                    async with asyncio.timeout(timeout):
                        res = await self.router.chat(
                            slug, model, [dict(m) for m in messages],
                            max_tokens=max_tokens, temperature=0, api_key=key,
                            prices=prices.get(slug) if model == self.model else None)
                except CreditExhausted:
                    raise
                except Exception as exc:  # timeouts, transport and provider errors
                    return (w if _sent(exc) else 0.0), brief(exc)
            if res.cost_usd > w:
                log.warning("health call to %s cost $%.6f, above its $%.6f reservation", slug,
                            res.cost_usd, w)
            if res.status != "ok" or not (res.text or res.tokens):
                return res.cost_usd, "malformed reply (no content)"
            return res.cost_usd, None

        outcomes = await asyncio.gather(*(check(*ask) for ask in asks), return_exceptions=True)
        for o in outcomes:
            if isinstance(o, BaseException):
                raise o  # CreditExhausted (everything else is caught per endpoint)
        return outcomes

    def _pick_sets(self, members: dict[tuple, list[str]], round_id: int, *,
                   registered: set[str]) -> set[tuple]:
        """Fair rotation over probe sets (review (b)). Each hotkey carries a rotation mark: the
        round it was last probed in, or round_id - 0.5 when it is first seen. A set ranks by
        its members' oldest mark, ties broken by self.rng (SystemRandom in production); the
        first max_probed_sets are probed and their members marked round_id.

        Marks are kept per hotkey, not per suite: an honest suite is round-seeded (the
        reference's changes every round), so a per-suite key would be new every round and
        carry no memory. A newcomer ranks behind every set already waiting (its mark is the
        newest), so neither fresh suites nor fresh UIDs can jump the queue: a waiting set is
        probed within ceil(sets ahead of it / max_probed_sets) rounds, at most
        ceil(sets / max_probed_sets) for the sets present when it arrived. A registered hotkey
        that submits no suite is marked round_id + 0.5 every round: a parked hotkey cannot let
        an old mark age, and on re-entry it queues behind the sets just probed, like a newcomer."""
        rot = self.state.rotation
        for hk in list(rot):
            if hk not in registered:
                del rot[hk]  # deregistered: forget
        submitted = {hk for hks in members.values() for hk in hks}
        for hk in registered - submitted:
            # no suite: waiting counts only rounds it took part in, and it queues behind the sets
            # probed this round (a newcomer's mark next round), never tied with them (N3)
            rot[hk] = round_id + 0.5
        for hk in submitted:
            rot.setdefault(hk, round_id - 0.5)
        if len(members) <= self.settings.max_probed_sets:
            picked = set(members)
        else:
            ranked = sorted(members, key=lambda c: (min(rot[hk] for hk in members[c]),
                                                    self.rng.random()))
            picked = set(ranked[: self.settings.max_probed_sets])
        for canon in picked:
            for hk in members[canon]:
                rot[hk] = float(round_id)
        return picked

    async def _run_probes(
        self, plan: RoundPlan, registry: list[ProviderInfo], unique: dict[ProbeKey, tuple],
        probe_sets: list[list[ProbeKey]] | None = None, *, held_before: float = 0.0,
        stop: asyncio.Event | None = None,
    ) -> tuple[dict[Call, ProbeResult | Unavailable], float, set[Call], int, set[str],
               dict[str, dict[str, int]]]:
        """(results, spend in USD, calls refused for spend, sets with a refused probe, labels of the
        unavailable endpoints, what mixing plants really served: {label: {calls, mixed}}, the answered
        probe calls and how many of them the other provider or model answered).

        Canaries: only our own calls (CANARIES per endpoint) decide which endpoints are unavailable, so
        no prompt can take one out or keep it in. An endpoint is out when at least UNAVAILABLE_SHARE of its
        canaries failed (canaries_decide); one without any finished canary was never seen to work, and is
        out too. They run with the same provider, family and params as the probes of that label: a plant
        whose sibling model or second provider is down gives miners nothing, whatever its base does. Wave k
        starts once k/CANARIES of the calls of the slowest set, or of the time budget, is used up, so canaries
        see the conditions the probes see. Their results stay here: nothing about them is sent or published
        but the unavailable labels, at the reveal. They have slots, a timeout and a reservation of their own.

        Mixing plants: a family that sends a share of its calls elsewhere decides with an rng. Each call has
        its seed, drawn from self.rng when it is first made and kept in memory only, so that making it
        again asks the same provider. With a new draw each time, calls would drift to the provider that
        answers, and the plant would be milder than its committed params say. Such a plant needs both of its
        providers: each gets canaries of its own, and the plant is out if either one is. Miners' calls
        have no say in this either.

        Rate limits: a 429 is no answer yet, neither a failure nor a vote, since miners add to the load. The
        call gives up its slot and goes back to the end of its queue, for RATE_LIMIT_WAIT_S (doubled each time)
        or the reply's Retry-After if that is longer, at most RATE_LIMIT_MAX_WAIT_S, on the same
        reservation (a 429 is not billed). When there is no time
        left for that, or the endpoint is out already, it stays Unavailable. A provider that answers 429 for
        the whole phase has no finished canary, so it is out for everybody; the other endpoints lose nothing
        by it. A limit that is reported as a 5xx still counts as a failure.

        Fair shares: PROBE_SLOTS are divided equally among the sets that still have calls to make. Slow
        calls fill only their own set's slots; a set that is done leaves its slots to the others.

        A miner's failed probe call is Unavailable for the miners that asked it, and changes nothing else.
        So are calls we never made (a spend refusal, the end of the time budget): a label without data
        is best left out of the verdict, which counts as p = 0.5.

        `held_before` is what the round already holds before any probe (the settled health
        check): the round-level held total starts from it and the canaries' reservation, so the hard
        round cap covers all three.

        Once `stop` is set no call starts, and the running ones are cancelled, like calls past the
        time budget.

        Spend cap (security review L-1). Each probe set has a fixed budget, set_spend_cap_usd.
        A probe is admitted or refused WHOLE, on all endpoints at once, when its first call is
        dispatched: it reserves len(endpoints) x one uniform per-call worst case, from the
        miner's original messages + max_tokens + the largest family overhead, at
        uniform_prices (the top listed price or the fallback, whichever is higher). Nothing in
        it depends on a label's provider, family or mutated messages, so refusals carry no
        label information (review C1). The reservation goes to one asking set that has room
        (the one with the most left) and must also fit the round-level held total
        (round_spend_cap_usd, a hard limit); otherwise the probe is refused on every endpoint
        and never sent. No probe is refused because of another set's spend.

        Each call then settles its share of the reservation: to the measured cost when it
        returns, kept at the reservation when it fails after it may have been sent (timeouts,
        transport and provider errors, cancellation: OpenRouter may still bill it), refunded
        only when it never left (body validation, missing key, no connection, never dispatched). Measured
        cost <= the uniform worst case, so a set never passes its budget.

        A call that could not connect is made again every CONNECT_RETRY_S, in its slot and on the same
        reservation, until `stop` or the time budget. In a drop of a few seconds every call fails at once,
        and the rest of the round's calls would be gone before the connection is back. No prompt can cause
        it, and only these calls are repeated: any other may have reached OpenRouter.

        Dispatch order within a set: probe-major (one probe on every endpoint before the next). A probe
        that several sets ask runs once, for whichever gets to it first."""
        prices = {p.slug: (p.price_in, p.price_out) for p in registry}
        fams = {f.name: f for f in self.families}
        key = self.settings.openrouter_api_key or ""
        budget = self.settings.set_spend_cap_usd
        round_cap = self.settings.round_spend_cap_usd
        p_in, p_out = uniform_prices(registry, self.settings.fallback_price_per_1k_usd / 1000)
        overhead = max_family_overhead(self.families)
        n_eps = len(plan.endpoints)
        sets = probe_sets if probe_sets is not None else [list(unique)]
        askers: dict[ProbeKey, list[int]] = {}
        for i, pks in enumerate(sets):
            for pk in dict.fromkeys(pks):
                askers.setdefault(pk, []).append(i)
        canary_w = {ep.label: canary_worst_case_usd(p_in, p_out, int(getattr(
            fams.get(ep.family), "max_overhead_tokens", 0))) for ep in plan.endpoints}
        own = len(sets)  # the canaries' entry in `held`
        waves = await self._canary_waves(plan, fams) if any(sets) else deque()
        # settled spend + outstanding reservations, per set and for the canaries
        held = [0.0] * len(sets) + [sum(canary_w[c.ep.label] for _wave, c in waves)]
        round_held = held_before + held[own]  # the health check's settled spend comes first
        cost = 0.0
        per_call: dict[ProbeKey, float] = {}
        payer_of: dict[ProbeKey, int | None] = {}  # admitted probe -> paying set; None = refused
        refused: set[Call] = set()
        refused_sets: set[int] = set()

        def admit(pk: ProbeKey) -> int | None:
            """Decide a whole probe once (synchronous: no await between check and reserve)."""
            nonlocal round_held
            if pk in payer_of:
                return payer_of[pk]
            messages, max_tokens = unique[pk]
            w = worst_case_usd(messages, max_tokens, p_in, p_out, overhead)
            total = w * n_eps
            who = askers[pk]
            can = [i for i in who if held[i] + total <= budget]
            if not can or round_held + total > round_cap:
                payer_of[pk] = None
                refused_sets.update(who)
                return None
            payer = max(can, key=lambda i: budget - held[i])
            held[payer] += total
            round_held += total
            per_call[pk], payer_of[pk] = w, payer
            return payer

        def settle(payer: int, delta: float) -> None:
            nonlocal round_held
            held[payer] += delta
            round_held += delta

        loop = asyncio.get_running_loop()
        end = loop.time() + self.probe_budget_s
        stopped = lambda: stop is not None and stop.is_set()

        async def call(ep, messages: list[dict], max_tokens: int, payer: int, w: float, seed: int,
                       timeout: float | None = None, went: list[Target] | None = None,
                       ) -> ProbeResult | Unavailable | Later:
            """One call to an endpoint, as its role demands, paid from held[payer], where `w` is reserved.
            `seed` decides what a mixing family does with it; `went` gets where it was sent."""
            nonlocal cost
            # open: this call's share of the reservation is unsettled; waiting: to connect again
            state = {"open": True, "waiting": False}

            async def chat_fn(slug, model, messages, *, max_tokens, temperature=0,
                              top_p=None, extra=None) -> ChatResult:
                nonlocal cost
                if went is not None:
                    went.append((slug, model))
                try:
                    while True:
                        try:
                            async with asyncio.timeout(timeout):
                                res = await self.router.chat(
                                    slug, model, messages, max_tokens=max_tokens,
                                    temperature=temperature, top_p=top_p, extra=extra, api_key=key,
                                    prices=prices.get(slug) if model == plan.model else None,
                                    retry=False)
                            break
                        except NotConnected:
                            state["waiting"] = True
                            if not stopped():
                                await asyncio.sleep(CONNECT_RETRY_S)
                            if stopped():
                                raise
                            state["waiting"] = False
                except RateLimited:
                    state["open"] = False  # not billed, and the share stays reserved for the next try
                    raise
                except BaseException as exc:
                    if state["open"] and not state["waiting"] and _sent(exc):
                        state["open"] = False  # may be billed: keep the reservation
                        cost += w
                    raise
                if state["open"]:
                    state["open"] = False
                    settle(payer, res.cost_usd - w)
                else:  # a family made a second call (none does): charge it as measured
                    settle(payer, res.cost_usd)
                    log.error("%s: a family made more than one provider call", ep.label)
                cost += res.cost_usd
                if res.cost_usd > w:
                    log.warning("call to %s cost $%.6f, above its $%.6f reservation", slug,
                                res.cost_usd, w)
                return res

            try:
                if ep.role == "plant":
                    res = await fams[ep.family].call(chat_fn, ep.provider_slug, plan.model,
                                                     messages, max_tokens, ep.params or {},
                                                     random.Random(seed))
                else:
                    res = await chat_fn(ep.provider_slug, plan.model, messages,
                                        max_tokens=max_tokens, temperature=0)
                if res.status != "ok":
                    return Unavailable()
                # Read back as a miner will: an answer that can't be sent (bad text, an infinite
                # logprob) fails here, for this call, and not at every miner.
                sent = ProbeResult(text=res.text, tokens=res.tokens, logprobs=res.logprobs)
                return ProbeResult.model_validate_json(sent.model_dump_json())
            except RateLimited as exc:
                return Later(exc.retry_after or 0.0)
            except EndpointUnavailable as exc:
                log.info("%s unavailable for one call (%s)", ep.label, type(exc).__name__)
                return Unavailable()
            except CreditExhausted:
                raise
            except Exception as exc:
                log.warning("%s: a call failed (%s)", ep.label, brief(exc))
                return Unavailable()
            finally:
                if state["open"]:  # never sent: refund this call's share
                    state["open"] = False
                    settle(payer, -w)

        async def probe(ep, pk: ProbeKey, seconds: list[float]) -> ProbeResult | Unavailable | Later:
            began = loop.time()
            try:
                payer = admit(pk)
            except Exception as exc:  # before anything is reserved: refuse this probe only
                log.warning("a probe was refused, it can't be priced (%s)", brief(exc))
                payer = payer_of[pk] = None
            if payer is None:
                refused.add((ep.label, pk))  # the asking sets' own budgets; never sent
                return Unavailable()
            if (seed := seeds.get((ep.label, pk))) is None:
                seed = seeds[(ep.label, pk)] = self.rng.getrandbits(128)
            went: list[Target] = []
            result = await call(ep, *unique[pk], payer, per_call[pk], seed, went=went)
            seconds.append(loop.time() - began)
            if isinstance(result, ProbeResult) and ep.label in served:
                served[ep.label]["calls"] += 1
                served[ep.label]["mixed"] += went[-1] != (ep.provider_slug, plan.model)
            if isinstance(result, Unavailable):
                await asyncio.sleep(max(0.0, began + self.fail_pace_s - loop.time()))
            return result

        async def canary(c: Canary) -> bool | Later:
            result = await call(c.ep, c.messages, CANARY_MAX_TOKENS, own, canary_w[c.ep.label], c.seed,
                                CANARY_TIMEOUT_S)
            if isinstance(result, Later):
                return result
            return isinstance(result, ProbeResult) and bool(result.text or result.tokens)

        queues = [deque((ep, pk) for pk in dict.fromkeys(pks) for ep in plan.endpoints)
                  for pks in sets]
        total = len({(ep.label, pk) for q in queues for ep, pk in q})
        # every call starts as not made, and stays so unless its task finishes
        results: dict[Call, ProbeResult | Unavailable] = {
            (ep.label, pk): Unavailable() for q in queues for ep, pk in q}
        answers: dict[tuple[str, Target], list[bool]] = {(c.ep.label, c.target): [] for _wave, c in waves}
        groups: dict[str, list[list[bool]]] = {}  # label -> the answers of each of its providers
        for (label, _target), seen in answers.items():
            groups.setdefault(label, []).append(seen)
        served = {label: {"calls": 0, "mixed": 0} for label, g in groups.items() if len(g) > 1}
        seeds: dict[Call, int] = {}
        limited: Counter = Counter()  # how often each call was answered 429

        def is_out(label: str) -> bool:
            return any(canaries_decide(seen) is False for seen in groups[label])

        started: set[Call] = set()
        final: set[Call] = set()
        sizes = [len(q) for q in queues]
        seconds: list[list[float]] = [[] for _ in sets]  # how long each call took, for the log
        # (not before, set or own, endpoint, probe or canary)
        later: list[tuple[float, int, Any, ProbeKey | Canary]] = []
        running: dict[asyncio.Task, tuple[int, Any, ProbeKey | Canary]] = {}  # the same without the time

        def launch() -> None:
            """Fill every free slot that has a call for it."""
            busy, waiting = [0] * (own + 1), [0] * (own + 1)
            for lane, _ep, _what in running.values():
                busy[lane] += 1
            for item in list(later):
                ready, lane, ep, what = item
                if ready > loop.time():
                    waiting[lane] += 1
                    continue
                later.remove(item)
                if lane == own:
                    waves.appendleft((0, what))
                else:
                    started.discard((ep.label, what))
                    queues[lane].append((ep, what))
            for q in queues:
                while q and (q[0][0].label, q[0][1]) in started:
                    q.popleft()
            active = [i for i, q in enumerate(queues) if q or busy[i]]
            share = max(1, PROBE_SLOTS // max(1, len(active)))
            for i in active:
                while queues[i] and busy[i] < share:
                    ep, pk = queues[i].popleft()
                    if (ep.label, pk) in started:
                        continue
                    started.add((ep.label, pk))
                    running[asyncio.create_task(probe(ep, pk, seconds[i]))] = (i, ep, pk)
                    busy[i] += 1
            left = [(len(queues[i]) + busy[i] + waiting[i]) / sizes[i] for i in range(own) if sizes[i]]
            slowest = 1 - max(left, default=0.0)
            used = max(slowest, 1 - (end - loop.time()) / self.probe_budget_s)
            while waves and busy[own] < CANARY_SLOTS:
                wave, c = waves[0]
                if is_out(c.ep.label) or canaries_decide(answers[(c.ep.label, c.target)]) is not None:
                    settle(own, -canary_w[c.ep.label])  # not needed any more
                elif wave / CANARIES <= used:
                    running[asyncio.create_task(canary(c))] = (own, c.ep, c)
                    busy[own] += 1
                else:
                    break
                waves.popleft()

        def settle_result(lane: int, ep, what: ProbeKey | Canary, result) -> None:
            if isinstance(result, Later):
                call = (ep.label, what.seed if isinstance(what, Canary) else what)
                wait = min(RATE_LIMIT_MAX_WAIT_S,
                           max(RATE_LIMIT_WAIT_S * 2 ** limited[call], result.seconds))
                limited[call] += 1
                if wait < end - loop.time() and not is_out(ep.label):
                    later.append((loop.time() + wait, lane, ep, what))
                elif lane == own:  # no time left, or no use: it won't be made, so its share is free
                    settle(own, -canary_w[ep.label])
                else:
                    settle(payer_of[what], -per_call[what])
            elif lane == own:
                answers[(ep.label, what.target)].append(result)
            else:
                results[(ep.label, what)] = result
                final.add((ep.label, what))

        try:
            while (remaining := end - loop.time()) > 0 and not stopped():
                launch()
                if not running:
                    if not later:
                        break
                    soonest = min(ready for ready, *_ in later) - loop.time()
                    await asyncio.sleep(min(max(soonest, 0.0), remaining, STOP_POLL_S))
                    continue
                done, _ = await asyncio.wait(running, timeout=min(remaining, STOP_POLL_S),
                                             return_when=asyncio.FIRST_COMPLETED)
                failed: BaseException | None = None
                for t in done:  # retrieve every outcome, so no exception goes unobserved
                    job = running.pop(t)
                    exc = t.exception()
                    if exc is not None:
                        failed = failed or exc
                    else:
                        settle_result(*job, t.result())
                if failed is not None:
                    raise failed
        finally:
            for t in running:
                t.cancel()
            if running:  # let cancelled calls run their spend accounting (kept reservations)
                await asyncio.wait(running, timeout=5.0)
        if len(final) < total:
            log.warning("probes cut short (%s): %d calls not made or not finished",
                        "stopped" if stopped() else f"{self.probe_budget_s:.0f} s budget",
                        total - len(final))

        def cut_short(pks: list[ProbeKey]) -> int:
            return sum(any((ep.label, pk) not in final for ep in plan.endpoints) for pk in set(pks))

        # Per set by number only: no prompts, labels or miners.
        log.info("round %d, provider calls per set: %s", plan.round_id, "; ".join(
            f"set {i + 1}: {len(s)} calls, mean {sum(s) / len(s) if s else 0:.1f} s, worst "
            f"{max(s, default=0):.1f} s, {cut_short(sets[i])} probes cut short"
            for i, s in enumerate(seconds)))
        unavailable = {label for (label, _target), seen in answers.items()
                       if not seen or seen.count(False) >= UNAVAILABLE_SHARE * len(seen)}
        if refused:
            log.warning("spend cap: %d of %d probe sets hit their $%.4f budget; %d calls not "
                        "sent ($%.4f measured)", len(refused_sets), len(sets), budget,
                        len(refused), cost)
        if held_before + cost > round_cap + 1e-9:  # cannot happen: every probe fits round_held
            log.error("round spend $%.4f passed the $%.4f round cap", held_before + cost,
                      round_cap)
        return results, cost, refused, len(refused_sets), unavailable, served

    async def _canary_waves(self, plan: RoundPlan, fams: dict[str, MutationFamily],
                            ) -> deque[tuple[int, Canary]]:
        """(wave, canary), in the order to send them: CANARIES for each provider of each endpoint. Where a
        mixing family sends a call depends on the seed, which a dry run tells (nothing is sent)."""
        async def target(ep, seed: int) -> Target:
            if ep.role != "plant":
                return ep.provider_slug, plan.model
            to: list[Target] = []

            async def note(slug, model, _messages, **_kw) -> ChatResult:
                to.append((slug, model))
                return ChatResult(text="", tokens=[], logprobs=[], cost_usd=0.0)

            await fams[ep.family].call(note, ep.provider_slug, plan.model, canary_messages(seed),
                                       CANARY_MAX_TOKENS, ep.params or {}, random.Random(seed))
            return to[0]

        found: dict[int, dict[Target, list[int]]] = {}
        for i, ep in enumerate(plan.endpoints):
            found[i] = {}
            for _ in range(PARAM_DRAWS if ep.role == "plant" else CANARIES):  # shows both sides of a mix
                seed = self.rng.getrandbits(128)
                found[i].setdefault(await target(ep, seed), []).append(seed)
            for to, have in found[i].items():
                while len(have) < CANARIES:
                    seed = self.rng.getrandbits(128)
                    if await target(ep, seed) == to:
                        have.append(seed)
        return deque((wave, Canary(ep, to, have[wave])) for wave in range(CANARIES)
                     for i, ep in enumerate(plan.endpoints) for to, have in found[i].items())

    # ---- the round --------------------------------------------------------------------

    async def run_round(self) -> RoundOutcome:
        netuid = self.settings.netuid
        await self._load_store()
        previous = max(self.state.last_round_id, self.store.last_round_id)
        if self.state.last_round_id < max(1, self.store.last_round_id):
            await self.store.ensure_unpublished(previous + 1)  # new or lost local state
        await self.beacon.check()  # before anything is paid: could this round be opened?
        if previous and previous > self.store.foreign_last_round_id:
            await self._record_incentive(previous)
        try:
            listed = await self.router.fetch_registry(self.model)
        except Exception as exc:
            raise RegistryUnreadable(f"OpenRouter's registry is unreadable ({brief(exc)})") from exc
        self._skips = 0
        registry = [p for p in listed if p.supports_logprobs]
        round_id = previous + 1
        self._check_reference_fits(registry, round_id)
        # On disk before the first paid call, so a round that dies midway is not paid for again on
        # restart. If it can't be written, this raises and nothing is spent.
        self.state.last_round_started_at = self.wall()
        self.state.save()
        try:
            dropped, health_cost = await self._health_check(registry)
            alive, second_cost = await self._check_second_providers(registry, dropped)
            health_cost += second_cost
        except CreditExhausted:
            log.error("round %d: OpenRouter credit exhausted in the health check; pausing (no "
                      "new rounds)", round_id)
            self.paused = True
            await self._publish("paused status", self.store.set_status("paused_credit"))
            return RoundOutcome(round_id, "paused_credit")
        health = {"checked": len(registry), "dropped": sorted(dropped)}
        if dropped:
            log.warning("round %d: health check left %d of %d endpoints out of the draw: %s",
                        round_id, len(dropped), len(registry), health["dropped"])
        try:
            pool = healthy_pool(registry, dropped, self.settings.excluded_clean_slugs)
        except ReferenceUnavailable as exc:
            log.error("round %d skipped before the commit: %s; nothing more is spent this round "
                      "($%.6f on health checks)", round_id, exc, health_cost)
            raise
        reference = next((p.slug for p in pool if p.is_reference), None)
        if [p.slug for p in pool if p.is_reference] != [p.slug for p in registry
                                                         if p.is_reference]:
            log.warning("round %d: reference failed its health check; %s stands in", round_id,
                        reference)
        if reference is not None:
            # published with the reveal only (store.reveal_round), like the rest of health
            health["reference"] = reference
        plan = make_plan(round_id, pool, self.rng, self.families, model=self.model,
                         excluded=self.settings.excluded_clean_slugs, alive=alive)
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
            return await self._finish_round(plan, registry, digest, reveal_round,
                                            health=health, health_cost=health_cost)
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
            log.warning("could not read incentive (%s)", brief(exc))

    async def _finish_round(self, plan: RoundPlan, registry: list[ProviderInfo], digest: str,
                            reveal_round: int, *, health: dict[str, Any] | None = None,
                            health_cost: float = 0.0) -> RoundOutcome:
        netuid = self.settings.netuid
        round_id = plan.round_id
        neurons = await self.chain.miners(netuid)
        self.store.set_registered_hotkeys([n.hotkey for n in neurons])  # web API callers
        miners = self._select_miners(neurons, log_skipped=True)
        kinds = self._kinds()
        meta = {n.hotkey: (n.uid, kinds.get(n.hotkey, EXTERNAL)) for n in miners}

        rotation = dict(self.state.rotation)
        async with self.uplink.watch() as net:  # until the last reply is in
            suites = await asyncio.gather(*(self._get_suite(n, round_id, reveal_round)
                                            for n in miners))
            asked = {n.hotkey: (n, s) for n, s in zip(miners, suites, strict=True) if s is not None}
            keys_of = {hk: probe_keys(suite) for hk, (_n, suite) in asked.items()}

            # Probe sets: identical suites (Sybil copies) are one set with one budget, whatever the
            # probe order (keys sorted). At most max_probed_sets are probed, by fair rotation; the
            # miners of the others are not scored this round (no score, EMA untouched).
            members: dict[tuple, list[str]] = {}
            order_of: dict[tuple, list[ProbeKey]] = {}  # dispatch order: the first member's own
            for hk, keys in keys_of.items():
                canon = tuple(sorted(keys))
                members.setdefault(canon, []).append(hk)
                order_of.setdefault(canon, list(keys))
            picked = self._pick_sets(members, round_id, registered=set(meta))
            unprobed = {hk for canon, hks in members.items() if canon not in picked for hk in hks}
            if unprobed:
                log.warning("round %d: %d probe sets, only %d probed; %d miners not scored this round",
                            round_id, len(members), len(picked), len(unprobed))
            probed = {hk: v for hk, v in asked.items() if hk not in unprobed}
            unique: dict[ProbeKey, tuple] = {}
            for hk, (_n, suite) in probed.items():
                for pk, probe in zip(keys_of[hk], suite.probes, strict=True):
                    unique.setdefault(pk, ([m.model_dump() for m in probe.messages], probe.max_tokens))
            probe_sets = [order_of[canon] for canon in members if canon in picked]
            net.start_paid_calls()
            results, probe_cost, refused, refused_sets, unavailable, served = await self._run_probes(
                plan, registry, unique, probe_sets, held_before=health_cost, stop=net.stop)
            await net.end_paid_calls(confirm=bool(unavailable) or any(
                isinstance(r, Unavailable) and call not in refused for call, r in results.items()))
            cost = health_cost + probe_cost
            spend = {"per_set_cap": self.settings.set_spend_cap_usd,
                     "round_cap": self.settings.round_spend_cap_usd, "sets_total": len(members),
                     "sets_probed": len(probe_sets), "sets_refused_calls": refused_sets}
            log.info("round %d: %d unique probes, %d calls, $%.4f, unavailable %s", round_id,
                     len(unique), len(results), cost, sorted(unavailable))

            async def respond(hk):
                n, _suite = probed[hk]
                er = EndpointResponses(round_id=round_id, reveal_round=reveal_round, results={
                    e.label: [results[(e.label, pk)] for pk in keys_of[hk]] for e in plan.endpoints})
                return hk, await self._get_sealed(n, er)

            # Miners need their whole time to seal before the reveal round is out, and then the hashes
            # must be published before it too. Their phases have fixed limits, so only a stall on our side (a slow chain read, a suspended PC) is late.
            left = timelock.reveal_time(reveal_round).timestamp() - self.wall()
            late = left < self.miner_timeout_s + PUBLISH_S
            sealed: dict[str, str] = {}
            scorable = scoring.can_tell_detectors(plan, unavailable)
            if scorable and not late and not net.stop.is_set():
                sealed = {hk: s for hk, s in await asyncio.gather(*(respond(hk) for hk in probed))
                          if s is not None}
            reason = (VALIDATOR_OFFLINE if await net.settle()
                      else PROVIDER_UNREACHABLE if net.provider_lost
                      else TOO_LATE_TO_SEAL if late
                      else TOO_FEW_SCORABLE if not scorable else None)

        async def fail(reason: str, why: str) -> RoundOutcome:
            log.error("round %d failed: %s. No miner is scored; EMA and weights stay as they were "
                      "($%.4f spent)", round_id, why, cost)
            await self._publish("failed status", self.store.fail_round(reason))
            return RoundOutcome(round_id, "failed", reveal_round, digest, ema=dict(self.state.ema),
                                cost_usd=cost, unavailable=unavailable, spend=spend,
                                unprobed=unprobed, health=dict(health or {}),
                                kinds={hk: kind for hk, (_uid, kind) in meta.items()})

        if reason is not None:
            # Nobody was scored, so nobody used up their turn. Not for too_few_scorable: miners should not be
            # able to cause it, but if some ever can, others must come first in the next round.
            if reason != TOO_FEW_SCORABLE:
                self.state.rotation = rotation
            self.state.save()
            return await fail(reason, {
                VALIDATOR_OFFLINE: "our own connection was lost while asking miners and providers",
                PROVIDER_UNREACHABLE: "OpenRouter was down while the probes ran",
                TOO_LATE_TO_SEAL: f"{left:.0f} s left before the reveal, too late to seal",
                TOO_FEW_SCORABLE: f"too few plants or controls available ({len(unavailable)} endpoints "
                                  "out) to tell a detector from a constant answer"}[reason])
        await self._publish("sealed hashes", self.store.record_sealed(
            {hk: hashlib.sha256(bytes.fromhex(s)).hexdigest() for hk, s in sealed.items()}))

        opened: list[Verdicts | None] = []
        if sealed:
            signature = await self._reveal_signature(reveal_round)
            if signature is None:
                return await fail(BEACON_UNREACHABLE, "the drand beacon is unreachable, so no verdict "
                                                      "can be opened")
            opened = await asyncio.gather(*(self._open(hk, s, round_id, signature)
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
            spend=spend, unprobed=unprobed, health=health, served=served))
        if head is None:
            log.warning("round %d revealed with no valid verdicts (none opened), $%.4f",
                        round_id, cost)
        else:
            log.info("round %d revealed: caught %.1f%%, false accusations %.1f%%, $%.4f",
                     round_id, head.caught_pct, head.false_accusation_pct, cost)
        return RoundOutcome(round_id, "revealed", reveal_round, digest, scores, dict(self.state.ema),
                            weights, weights_set, head, cost, unavailable, verdicts,
                            {hk: kind for hk, (_uid, kind) in meta.items()}, spend, unprobed,
                            dict(health or {}))

    async def _refresh_registered(self, netuid: int) -> None:
        """Re-read the metagraph for the reveal-time index (best effort: on failure the
        seal-time list stands)."""
        try:
            neurons = await self.chain.miners(netuid)
        except Exception as exc:
            log.warning("could not refresh registered hotkeys (%s)", brief(exc))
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
                self._weights_held = True  # the keep-alive sends them as soon as the limit allows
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
            log.warning("set_weights failed (%s); continuing", brief(exc))
            return False
        self._weights_held = False
        self.state.last_weights_block = head
        self.state.save()
        return True

    async def keep_alive(self, interval: int) -> bool:
        """Re-submit the current EMA weights if `interval` blocks passed since the last set, or as
        soon as the rate limit allows when it refused the last round's own weights.
        Returns whether weights were set. Never raises.

        Backoff: after k consecutive failed submissions the next try waits keepalive_poll_s x
        2^(k-1) seconds (12 s, 24 s, 48 s, ...), capped at the keep-alive interval: once
        `interval` blocks have passed since the last failed try, it is tried again whatever
        the time. A successful set resets it."""
        if self._weights_held:
            interval = min(interval, WEIGHTS_RATE_LIMIT_BLOCKS + 5)
        try:
            head = await self.chain.block()
            last = self.state.last_weights_block
            if last is not None and 0 <= head - last < interval:
                return False
            if (self._ka_failures and self.clock() < self._ka_retry_at
                    and 0 <= head - self._ka_failed_block < interval):
                return False  # backing off after failed submissions
            neurons = await self.chain.miners(self.settings.netuid)
            uid_of = {n.hotkey: n.uid for n in neurons if n.hotkey != self.self_ss58}
            weights = scoring.to_weights(self.state.ema, uid_of)
            if not weights:
                return False
            log.info("weights keep-alive at block %d (last set %s, interval %d)",
                     head, last, interval)
            # past the interval gate the rate limit can't refuse it: False is a failed submission
            if await self._set_weights(weights):
                self._ka_failures = 0
                return True
            self._ka_failures += 1
            delay = self.keepalive_poll_s * 2 ** min(self._ka_failures - 1, 20)
            self._ka_retry_at = self.clock() + delay
            self._ka_failed_block = head
            log.warning("weights keep-alive failed %d time(s) in a row; next try in %.0f s or %d "
                        "blocks, whichever comes first", self._ka_failures, delay, interval)
            return False
        except Exception as exc:
            log.warning("weights keep-alive failed (%s); continuing", brief(exc))
            return False

    async def _keepalive_interval(self) -> int:
        try:
            hp = await self.chain.hyperparameters(self.settings.netuid) or {}
            return keepalive_interval(hp)
        except Exception as exc:
            log.warning("could not read hyperparameters (%s); keep-alive every %d blocks",
                        brief(exc), WEIGHTS_RATE_LIMIT_BLOCKS + 5)
            return WEIGHTS_RATE_LIMIT_BLOCKS + 5

    async def between_rounds(self, until: float) -> None:
        """Wait until self.clock() reaches `until`, keeping the weights alive. A failed round whose
        index write failed (our outage takes Blob with it) is published here: tries after
        INDEX_RETRY_S, doubling up to INDEX_RETRY_MAX_S. Each needs the connection to be back, as
        every Blob attempt counts against the write budget."""
        delay = INDEX_RETRY_S
        publish_at = self.clock() + delay
        interval = await self._keepalive_interval()
        log.info("weights keep-alive every %d blocks until the next round", interval)
        while (left := until - self.clock()) > 0:
            await self.keep_alive(interval)
            if self.store.failure_unpublished and self.clock() >= publish_at:
                if await self.uplink.check():
                    await self._publish("failed status", self.store.publish_failure())
                delay = min(delay * 2, INDEX_RETRY_MAX_S)
                publish_at = self.clock() + delay
            await self.sleep(min(left, self.keepalive_poll_s))

    async def _first_round_in(self) -> float:
        """Seconds from a process start until the next round is due (<= 0: due or overdue): the last
        round's recorded start + QS_ROUND_SECONDS. A state file without a start time (written before
        it was recorded) falls back to the public index. An unreadable or future time, or a
        known round whose time is nowhere, counts as a round started now; that is saved, so
        restarts neither spend nor push the round back again. No round ever: due."""
        started, now = self.state.last_round_started_at, self.wall()
        if started is None:
            await self._load_store()
            if self.store.last_round_id < self.state.last_round_id:
                started = math.inf  # the index never got the last round
            else:
                started = self.store.last_started_at
            if started is None:
                return 0.0
        if not 0 <= started <= now:  # also false for nan
            log.warning("the last round's start time is unusable; waiting one full interval")
            self.state.last_round_started_at = started = now
            self.state.save()
        return started + self.settings.round_seconds - now

    async def _wait_to_retry(self, exc: IndexUnreadable | BeaconUnreachable | RegistryUnreadable,
                             ) -> None:
        """After a skipped round: keep the weights alive until the next try."""
        if isinstance(exc, IndexUnreadable):
            self._store_loaded = False  # what was read is not trusted either: read it again
        delay = min(INDEX_RETRY_S * 2 ** min(self._skips, 20), INDEX_RETRY_MAX_S,
                    self.settings.round_seconds)
        self._skips += 1
        log.error("round skipped, nothing spent or written: %s. It stays due; next try in %.0f s",
                  exc, delay)
        await self.between_rounds(self.clock() + delay)

    async def run_forever(self) -> None:
        while True:
            try:
                due_in = await self._first_round_in()
                break
            except IndexUnreadable as exc:
                await self._wait_to_retry(exc)
        grace = self.settings.startup_grace_s
        log.info("first round in %.0f s", max(due_in, grace))
        if due_in > grace:
            await self.between_rounds(self.clock() + due_in)
        else:
            # No keep-alive here: the round sets the weights itself, and weights set just before it
            # would hold its fresh ones back (chain rate limit). If it fails, the keep-alive follows.
            await self.sleep(grace)
        announced = False
        while True:
            started = self.clock()
            if self.paused:
                if not announced:
                    log.error("paused: OpenRouter credit exhausted. Top up and restart; "
                              "the next round then starts when it is due.")
                    announced = True
            else:
                try:
                    await self.run_round()
                except asyncio.CancelledError:
                    raise
                except (IndexUnreadable, BeaconUnreachable, RegistryUnreadable) as exc:
                    await self._wait_to_retry(exc)
                    continue
                except Exception:
                    log.exception("round failed; next round after the usual spacing")
            await self.between_rounds(started + self.settings.round_seconds)


def _unix_time(value: Any) -> float | None:
    """A saved timestamp as a float; None stays None, anything unreadable is inf."""
    try:
        return None if value is None else float(value)
    except (TypeError, ValueError):
        return math.inf
