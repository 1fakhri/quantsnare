"""Vercel Blob writer: the validator is the only writer of the public round documents.

Raw HTTP, matching what the official `@vercel/blob` SDK (2.9.0) sends:
  put(pathname, body, {access: "public", addRandomSuffix: false, allowOverwrite: true,
                       contentType: "application/json", cacheControlMaxAge: 60})
    -> PUT https://vercel.com/api/blob/?pathname=<pathname>
       authorization: Bearer <rw token>, x-api-version, x-vercel-blob-store-id (token part 4),
       x-vercel-blob-access, x-add-random-suffix, x-allow-overwrite, x-content-type,
       x-cache-control-max-age (60 s is the minimum the API accepts)
  del(urls) -> POST https://vercel.com/api/blob/delete  {"urls": [...]}  (self-test only)
Reads go to the public store URL (BLOB_BASE_URL/<pathname>), no token.

Write budget (hard requirement: the Hobby plan allows 2,000 advanced operations per 30 days and
locks the store for 30 days past that). A normal round makes exactly 4 PUTs (Task 11 ruling B):
  1. index.json         at seal time, once the sealed hashes are in: the round's entry is
                        "sealed" and embeds its sealed details (SEALED_ENTRY_KEYS)
  2. rounds/<id>.json   the full reveal (the only write of a round document)
  3. index.json         the round's entry becomes "revealed" (sealed details dropped)
  4. verdicts/latest.json
start_round / record_plan_commit / record_incentive / abort_round only change memory. A round
aborted for credit writes 1 (index.json), one failed for the beacon 2 (index.json twice), one failed
before anything was sealed 1. Every HTTP attempt (retries included) is charged to a
rolling 30-day WriteBudget; past its cap, writes raise BlobBudgetExhausted and nothing is sent.
No list or delete calls are made by the round loop.

History guard: index.json is read once per process and then rewritten whole, so a failed read must
never pass for an empty history. load() raises IndexUnreadable instead (the validator then skips the
round before any spend or write), and _put_index refuses to drop a revealed round of the last index
read or written (attach_published; kept in the validator state file). rounds/<id>.json and
verdicts/latest.json are written without a read; ensure_unpublished covers a reused round id.

Documents (see build/spec.md "Data model" and the Task 10 / Task 11 rulings):
  rounds/<id>.json      written only at reveal: PRE_REVEAL_KEYS + the full reveal
                        (plan, plan_canonical = the exact canonical_json(plan) string whose
                        sha256 is plan_hash, unavailable, miners, real_target_verdicts,
                        headline, cost_usd (health checks included), spend = {per_set_cap,
                        round_cap, sets_total, sets_probed, sets_refused_calls}, health =
                        {checked, dropped: [provider_slug, ...], reference: the slug the
                        round audited against, a stand-in when the usual reference failed its
                        check}: the pre-round provider health check), served =
                        {label: {calls, mixed}}: what mixing plants really did (reveal_round). miners[] = {hotkey, uid, kind, verdicts, score,
                        ema (EMA after this round), weight (normalized weight set this round,
                        0 when weights were skipped), unprobed: true when the miner's probe set
                        was not picked this round (not scored; score 0, EMA untouched)}
  index.json            status, headline (latest round with valid verdicts), last 50 rounds
                        (newest first), incentive per kind
                        rounds[].status is one of:
                          sealed         plan committed and verdicts sealed, not yet revealed
                                         (in progress). The entry embeds plan_hash,
                                         plan_commit_block, reveal_drand_round, validator_ss58,
                                         labels and sealed_sha256. Writer invariant: never a
                                         provider, role, family or params.
                          revealed       the full reveal document was written
                          paused_credit  aborted unscored: OpenRouter credit ran out
                          failed         aborted by any other error, or its reveal document
                                         could not be written; no round document exists.
                                         "reason" when known: "beacon_unreachable" (no drand
                                         relay gave the signature that opens the verdicts),
                                         "validator_offline" (our own connection was lost while
                                         asking), "provider_unreachable" (OpenRouter was down
                                         while the probes ran), "too_late_to_seal" (no time
                                         left to seal before the reveal) or "too_few_scorable"
                                         (too few plants or controls available). A sealed entry left by a previous process is marked
                                         failed on load (rounds are never resumed).
                        A round whose sealed verdicts all failed to open has headline null and
                        "no_valid_verdicts": true (doc and entry), never a "caught 0%".
                        incentive[kind] = [{round_id, value}]: chain incentive summed per kind,
                        read at the START of round round_id + 1 (lagged: round round_id's
                        commit-reveal weights need a reveal and an epoch to show up)
                        registered_hotkeys = [ss58, ...] sorted: the subnet's metagraph hotkeys
                        as of the latest seal or reveal (public chain data; the web buyer API
                        admits these callers). Absent until the validator first sets it; carried
                        by the index writes a round already makes, never an extra PUT
  verdicts/latest.json  {payload_json, signature_hex, validator_ss58}: the signed buyer list
The read-write token is never logged and never appears in an exception message.

Web revalidate ping: after each publishing step (the seal-time index, the reveal, set_status), when
a revalidate URL is configured, one best-effort POST {revalidate_url} {"round_id": id} with header
x-revalidate-secret, a hard 5 s cap (asyncio.timeout) and no retry. Any failure is a WARNING, never
raised, and the ping is never charged to the Blob write budget (it is not a Blob call).
"""

from __future__ import annotations

import asyncio
import json
import logging
import math
import time
from collections.abc import Awaitable, Callable, Collection, Mapping
from dataclasses import asdict
from datetime import UTC, datetime
from urllib.parse import urlparse

import httpx

from .plan import RoundPlan, canonical_json
from .protocol import Verdicts
from .scoring import Headline
from .untrusted import NO_COMPRESSION, BodyRefused, read_body

log = logging.getLogger("quantsnare.store")

API_URL = "https://vercel.com/api/blob"
API_VERSION = "13"  # BLOB_API_VERSION in @vercel/blob 2.9.0
CACHE_MAX_AGE_S = 60  # the API's minimum
MAX_ROUNDS = 50
MAX_ATTEMPTS = 3
PING_TIMEOUT_S = 5.0
READ_TIMEOUT_S = 20.0
MAX_DOC_BYTES = 2_000_000  # of one public document read back (a few dozen KB today)
INDEX_READ_DELAYS_S = (5.0, 15.0, 45.0)  # 65 s in all: longer than the CDN keeps an old index
BUDGET_WINDOW_S = 30 * 86400
FLAG_P, CLEAN_P = 0.6, 0.3

PRE_REVEAL_KEYS = ("id", "network", "netuid", "validator_ss58", "started_at", "plan_hash",
                   "plan_commit_block", "reveal_drand_round", "status", "labels", "sealed_sha256")
# What a "sealed" index entry embeds beyond {id, status, started_at}.
SEALED_ENTRY_KEYS = ("plan_hash", "plan_commit_block", "reveal_drand_round", "validator_ss58",
                     "labels", "sealed_sha256")
LOCAL_HOSTS = {"chain", "localhost", "127.0.0.1", "0.0.0.0", "host.docker.internal"}


class StoreError(RuntimeError):
    """A Blob API call failed. The message carries the status, never the token."""


class BlobBudgetExhausted(StoreError):
    """The rolling 30-day write cap is reached: the write was skipped, nothing was sent."""


class IndexUnreadable(StoreError):
    """The public history could not be read, so no round may run (its index write would replace it)."""


def dropped_rounds(published: Collection[int], rounds: list[dict]) -> list[int]:
    """The `published` rounds that `rounds` no longer lists as revealed, except those that the
    MAX_ROUNDS retention cap removed."""
    revealed = {r["id"] for r in rounds if r["status"] == "revealed"}
    oldest = min(r["id"] for r in rounds) if len(rounds) >= MAX_ROUNDS else 0
    return sorted(i for i in published if i >= oldest and i not in revealed)


def _checked_index(index) -> dict:
    """`index` if it has the shape _put_index writes, else ValueError, TypeError or KeyError."""
    if not isinstance(index, dict):
        raise TypeError("not an object")
    rounds, incentive, headline = index["rounds"], index["incentive"], index["headline"]
    ok = (isinstance(rounds, list) and isinstance(incentive, dict)
          and (headline is None or isinstance(headline, dict))
          and all(isinstance(r, dict) and type(r.get("id")) is int
                  and isinstance(r.get("status"), str) for r in rounds)
          and all(isinstance(v, list) and all(isinstance(e, dict) for e in v)
                  for v in incentive.values()))
    if not ok:
        raise ValueError("unexpected shape")
    return index


class WriteBudget:
    """Rolling 30-day count of Blob API calls. `timestamps` is mutated in place so the owner
    (the validator state file) persists it; `on_change` is called after every charge."""

    def __init__(self, max_writes: int, timestamps: list[float] | None = None, *,
                 on_change: Callable[[], None] | None = None,
                 clock: Callable[[], float] = time.time):
        self.max_writes = max_writes
        self.timestamps = timestamps if timestamps is not None else []
        self._on_change = on_change
        self._clock = clock

    def used(self) -> int:
        cutoff = self._clock() - BUDGET_WINDOW_S
        keep = [t for t in self.timestamps if t >= cutoff]
        self.timestamps[:] = keep
        return len(keep)

    def take(self) -> bool:
        if self.used() >= self.max_writes:
            return False
        self.timestamps.append(self._clock())
        if self._on_change:
            self._on_change()
        return True


def canonical(obj) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"))


def utc_now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def is_local_network(network: str) -> bool:
    if network == "local":
        return True
    host = urlparse(network).hostname
    return host in LOCAL_HOSTS


def verdict_status(p: float) -> str:
    if p >= FLAG_P:
        return "flagged"
    if p <= CLEAN_P:
        return "clean"
    return "uncertain"


def signed_verdict_list(wallet, *, model: str, round_id: int,
                        real_verdicts: Mapping[str, float],
                        generated_at: str | None = None) -> dict:
    """The buyer list as canonical JSON, signed by the validator hotkey (sr25519)."""
    payload = {
        "model": model,
        "round_id": round_id,
        "generated_at": generated_at or utc_now(),
        "verdicts": [
            {"provider_slug": slug, "p": round(p, 4), "status": verdict_status(p)}
            for slug, p in sorted(real_verdicts.items())
        ],
    }
    payload_json = canonical(payload)
    return {
        "payload_json": payload_json,
        "signature_hex": wallet.hotkey.sign(payload_json.encode()).hex(),
        "validator_ss58": wallet.hotkey.ss58_address,
    }


class BlobClient:
    def __init__(self, token: str, *, http: httpx.AsyncClient | None = None,
                 api_url: str = API_URL, backoff_s: float = 0.5,
                 budget: WriteBudget | None = None):
        if not token:
            raise StoreError("blob read-write token is empty")
        self._token = token
        parts = token.split("_")
        self._store_id = parts[3] if len(parts) > 3 else ""
        self._http = http or httpx.AsyncClient(timeout=20.0)
        self._api = api_url.rstrip("/")
        self._backoff = backoff_s
        self.budget = budget

    def _headers(self) -> dict[str, str]:
        return {
            "authorization": f"Bearer {self._token}",
            "x-api-version": API_VERSION,
            "x-vercel-blob-store-id": self._store_id,
        }

    async def _request(self, what: str, method: str, url: str, **kw) -> httpx.Response:
        """Retries network errors, 5xx and 429; other 4xx fail at once. Every attempt is
        charged to the write budget first."""
        last = ""
        for attempt in range(MAX_ATTEMPTS):
            if attempt:
                await asyncio.sleep(self._backoff * 2 ** (attempt - 1))
            if self.budget is not None and not self.budget.take():
                raise BlobBudgetExhausted(
                    f"blob {what} skipped: {self.budget.used()} writes in the last 30 days "
                    f"reached the cap of {self.budget.max_writes}")
            try:
                resp = await self._http.request(method, url, **kw)
            except httpx.HTTPError as exc:
                last = type(exc).__name__
                continue
            if resp.status_code < 300:
                return resp
            code = ""
            try:
                code = str((resp.json().get("error") or {}).get("code", ""))[:60]
            except (ValueError, AttributeError):
                pass
            last = f"HTTP {resp.status_code} {code}".strip()
            if resp.status_code < 500 and resp.status_code != 429:
                break
        raise StoreError(f"blob {what} failed: {last}")

    async def put_json(self, pathname: str, obj) -> str:
        headers = self._headers() | {
            "x-vercel-blob-access": "public",
            "x-add-random-suffix": "0",
            "x-allow-overwrite": "1",
            "x-content-type": "application/json",
            "x-cache-control-max-age": str(CACHE_MAX_AGE_S),
        }
        body = json.dumps(obj, separators=(",", ":")).encode()
        resp = await self._request(f"put {pathname}", "PUT", f"{self._api}/",
                                   params={"pathname": pathname}, content=body, headers=headers)
        return resp.json().get("url", "")

    async def delete(self, urls: list[str]) -> None:
        """Only for `quantsnare blob-selftest`; the round loop never deletes."""
        headers = self._headers() | {"content-type": "application/json"}
        await self._request("delete", "POST", f"{self._api}/delete",
                            content=json.dumps({"urls": urls}).encode(), headers=headers)


class Store:
    """Builds and writes the public documents for one validator. See the module docstring."""

    def __init__(self, rw_token: str, *, network: str, netuid: int, validator_ss58: str,
                 base_url: str | None = None, http: httpx.AsyncClient | None = None,
                 api_url: str = API_URL, clock: Callable[[], str] = utc_now,
                 revalidate_url: str | None = None, revalidate_secret: str | None = None):
        self._http = http or httpx.AsyncClient(timeout=20.0)
        self._revalidate_url = revalidate_url or None
        self._revalidate_secret = revalidate_secret or ""
        self._blob = BlobClient(rw_token, http=self._http, api_url=api_url)
        self._base = base_url.rstrip("/") if base_url else None
        self._network = network
        self._netuid = netuid
        self._validator = validator_ss58
        self._clock = clock
        self._status = "local_chain" if is_local_network(network) else "running"
        self._headline: dict | None = None
        self._rounds: list[dict] = []
        self._incentive: dict[str, list[dict]] = {}
        self._registered: list[str] | None = None
        self._doc: dict | None = None
        self.failure_unpublished = False  # the last fail_round is not in the public index yet
        self.published: list[int] | None = None  # see attach_published
        self._on_published: Callable[[list[int]], None] | None = None
        # newest round id loaded from an index another chain (network or netuid) wrote: its
        # rounds stay public, but this chain's incentive is never recorded for them
        self.foreign_last_round_id = 0

    def attach_budget(self, budget: WriteBudget) -> None:
        self._blob.budget = budget

    @property
    def last_round_id(self) -> int:
        return max((r["id"] for r in self._rounds), default=0)

    @property
    def last_started_at(self) -> float | None:
        """Unix time the newest indexed round started: None without rounds, inf if unreadable."""
        if not self._rounds:
            return None
        try:
            return datetime.fromisoformat(
                max(self._rounds, key=lambda r: r["id"])["started_at"]).timestamp()
        except (KeyError, TypeError, ValueError):
            return math.inf

    def attach_published(self, ids: list[int] | None,
                         on_change: Callable[[list[int]], None]) -> None:
        """`ids`: the revealed rounds in the last index this validator read or wrote; [] = there is
        an index, but none are known; None = it never saw one. `on_change` persists each update."""
        self.published = ids
        self._on_published = on_change

    def _record_published(self, rounds: list[dict]) -> None:
        self.published = sorted(r["id"] for r in rounds if r["status"] == "revealed")
        if self._on_published:
            self._on_published(self.published)

    async def _get(self, pathname: str) -> tuple[int, bytes, str]:
        """(status, body, note) of one public read; status 0 when there was no answer."""
        try:
            async with asyncio.timeout(READ_TIMEOUT_S):
                async with self._http.stream("GET", f"{self._base}/{pathname}", timeout=10.0,
                                             headers=NO_COMPRESSION) as resp:
                    body = await read_body(resp, MAX_DOC_BYTES, allow_gzip=True)
        except BodyRefused as exc:
            return 0, b"", str(exc)
        except (httpx.HTTPError, TimeoutError) as exc:
            return 0, b"", type(exc).__name__
        return resp.status_code, body, f"HTTP {resp.status_code}"

    async def load(self, *, sleep: Callable[[float], Awaitable[None]] = asyncio.sleep) -> None:
        """Continue the public history (rounds, incentive, headline) after a restart.

        Only a 404 on a validator that never saw an index means "no index yet". Everything else
        that is not a complete, valid index at least as new as the last one seen is unreadable:
        retried after INDEX_READ_DELAYS_S, then IndexUnreadable, with nothing changed. The caller
        must not run a round then: its first index write would replace the public history."""
        for delay in (*INDEX_READ_DELAYS_S, None):
            why = await self._read_index()
            if why is None:
                return
            if delay is not None:
                log.warning("index.json is unreadable (%s); retrying in %.0f s", why, delay)
                await sleep(delay)
        raise IndexUnreadable(f"index.json is unreadable ({why})")

    async def _read_index(self) -> str | None:
        """Read index.json once: None when the history is loaded (or there is none yet), else why
        it cannot be trusted."""
        if not self._base:
            return "no public base URL"
        status, body, note = await self._get("index.json")
        if status == 404:
            return None if self.published is None else "HTTP 404, but an index was published before"
        if status != 200:
            return note
        try:
            index = _checked_index(json.loads(body))
        except (ValueError, TypeError, KeyError) as exc:
            return f"malformed: {type(exc).__name__}"
        rounds = index["rounds"][:MAX_ROUNDS]
        if missing := dropped_rounds(self.published or [], rounds):
            return f"stale: revealed rounds {missing} are missing"
        self._rounds = [
            {"id": r["id"], "status": "failed", "started_at": r.get("started_at")}
            if r["status"] == "sealed" else r  # a previous run's round: never resumed
            for r in rounds]
        self._incentive = {k: list(v) for k, v in index["incentive"].items()}
        self._headline = index["headline"]
        self.foreign_last_round_id = 0
        if (index.get("network"), index.get("netuid")) != (self._network, self._netuid):
            self.foreign_last_round_id = self.last_round_id
        registered = index.get("registered_hotkeys")
        if isinstance(registered, list):
            self._registered = sorted({h for h in registered if isinstance(h, str) and h})
        self._record_published(rounds)
        return None

    async def ensure_unpublished(self, round_id: int) -> None:
        """Raise IndexUnreadable unless rounds/<id>.json is a definite 404. For a round id the local
        state cannot vouch for (lost state file): an existing document means the index that gave
        the id is incomplete, and the reveal would overwrite that document."""
        status, _body, note = await self._get(f"rounds/{round_id}.json")
        if status != 404:
            raise IndexUnreadable(f"round {round_id} may already be published ({note}), so "
                                  "index.json is incomplete")

    # ---- writes -------------------------------------------------------------------------

    async def _ping_web(self, round_id: int | None) -> None:
        """Best effort: ask the website to revalidate its cached documents. Never raises."""
        if not self._revalidate_url:
            return
        body = {} if round_id is None else {"round_id": round_id}
        try:
            async with asyncio.timeout(PING_TIMEOUT_S):
                resp = await self._http.post(
                    self._revalidate_url, json=body, timeout=PING_TIMEOUT_S,
                    headers={"x-revalidate-secret": self._revalidate_secret})
        except Exception as exc:  # best effort; CancelledError (BaseException) still propagates
            log.warning("web revalidate ping failed: %s", type(exc).__name__)
            return
        if resp.status_code >= 300:
            log.warning("web revalidate ping failed: HTTP %s", resp.status_code)

    async def _put_index(self) -> None:
        """Refuses (StoreError, nothing sent) an index that drops a revealed round of the last index
        read or written; only the retention cap may."""
        rounds = self._rounds[:MAX_ROUNDS]
        if missing := dropped_rounds(self.published or [], rounds):
            raise StoreError(f"index.json not written: it would drop revealed rounds {missing}")
        index = {
            "status": self._status,
            "network": self._network,
            "netuid": self._netuid,
            "headline": self._headline,
            "updated_at": self._clock(),
            "rounds": rounds,
            "incentive": self._incentive,
        }
        if self._registered is not None:
            index["registered_hotkeys"] = self._registered
        await self._blob.put_json("index.json", index)
        self.failure_unpublished = False
        self._record_published(rounds)

    def _set_entry(self, entry: dict) -> None:
        self._rounds = [r for r in self._rounds if r["id"] != entry["id"]]
        self._rounds.insert(0, entry)
        self._rounds.sort(key=lambda r: r["id"], reverse=True)
        del self._rounds[MAX_ROUNDS:]

    def set_registered_hotkeys(self, hotkeys: Collection[str]) -> None:
        """The metagraph hotkeys (in memory; published with the next index write)."""
        self._registered = sorted({h for h in hotkeys if h})

    def start_round(self, round_id: int, labels: list[str], reveal_drand_round: int) -> None:
        """Stage a new pre-reveal document in memory (no write)."""
        self._doc = {
            "id": round_id,
            "network": self._network,
            "netuid": self._netuid,
            "validator_ss58": self._validator,
            "started_at": self._clock(),
            "plan_hash": None,
            "plan_commit_block": None,
            "reveal_drand_round": reveal_drand_round,
            "status": "sealed",
            "labels": list(labels),
            "sealed_sha256": {},
        }

    def record_plan_commit(self, plan_hash_hex: str, block: int) -> None:
        """In memory only; published with the sealed hashes."""
        assert self._doc is not None, "start_round first"
        self._doc["plan_hash"] = plan_hash_hex
        self._doc["plan_commit_block"] = block
        self._set_entry({"id": self._doc["id"], "status": "sealed",
                         "started_at": self._doc["started_at"]})

    async def record_sealed(self, sealed: Mapping[str, str]) -> None:
        """sha256 of each miner's ciphertext: the one pre-reveal write (before the reveal round).
        It is an index.json write whose round entry embeds the sealed details; the round
        document itself is written only at reveal."""
        assert self._doc is not None, "start_round first"
        self._doc["sealed_sha256"].update(sealed)
        doc = self._doc
        self._set_entry({"id": doc["id"], "status": "sealed", "started_at": doc["started_at"],
                         **{k: doc[k] for k in SEALED_ENTRY_KEYS}})
        await self._put_index()
        await self._ping_web(doc["id"])

    def record_incentive(self, round_id: int, by_kind: Mapping[str, float]) -> None:
        """Stage chain incentive per miner kind for `round_id` (read lagged, at the start of the
        next round); written with the next index write. Re-recording a round replaces it."""
        for kind, value in by_kind.items():
            series = [e for e in self._incentive.get(kind, []) if e.get("round_id") != round_id]
            series.append({"round_id": round_id, "value": round(float(value), 6)})
            self._incentive[kind] = series[-MAX_ROUNDS:]

    async def fail_round(self, reason: str) -> None:
        """Publish the staged round as "failed", with the reason in its index entry (one write). If
        that write fails, failure_unpublished stays set: call publish_failure later."""
        assert self._doc is not None, "start_round first"
        self.abort_round(reason)
        self.failure_unpublished = True
        await self.publish_failure()

    async def publish_failure(self) -> None:
        """The index write of fail_round."""
        await self._put_index()
        await self._ping_web(self._doc["id"])

    def abort_round(self, reason: str | None = None) -> None:
        """The staged round failed (not for credit): mark its index entry "failed", in memory
        only; the next index write publishes it. A revealed or paused round is left alone."""
        if self._doc is None or self._doc["status"] != "sealed":
            return
        self._doc["status"] = "failed"
        if any(r["id"] == self._doc["id"] for r in self._rounds):
            self._set_entry({"id": self._doc["id"], "status": "failed",
                             "started_at": self._doc["started_at"],
                             **({"reason": reason} if reason else {})})

    async def reveal_round(
        self,
        plan: RoundPlan,
        scores: Mapping[str, float],
        verdicts: Mapping[str, Verdicts | None],
        real_verdicts: Mapping[str, float],
        headline: Headline | None,
        cost: float,
        signed_list: dict,
        *,
        unavailable: Collection[str],
        miners: Mapping[str, tuple[int, str]],
        ema: Mapping[str, float] | None = None,
        weights: Mapping[int, float] | None = None,
        spend: Mapping[str, float | int] | None = None,
        unprobed: Collection[str] = (),
        health: Mapping[str, object] | None = None,
        served: Mapping[str, Mapping[str, int]] | None = None,
    ) -> None:
        """Overwrite rounds/<id>.json with the full reveal, then index.json and the buyer list.

        `headline` None means no sealed verdict opened: the round publishes headline null and
        no_valid_verdicts true, and the index headline keeps the last valid one. The entry
        becomes "revealed" only once the round document is written; if that write fails it
        becomes "failed" and the error propagates (no index or buyer-list write).

        `ema` (hotkey -> EMA after this round) and `weights` (uid -> normalized weight set this
        round; empty when weights were skipped) add `ema` and `weight` to each miners[] entry
        (0 for a miner with none). Only the revealed document carries them.

        `spend` ({per_set_cap, round_cap, sets_total, sets_probed, sets_refused_calls}) is
        recorded as the document's spend. Miners in `unprobed` (their probe set was not picked
        this round; not scored, EMA untouched) carry unprobed: true.

        `health` ({checked, dropped, reference}) is the pre-round provider health check: how many
        registry endpoints were checked, the slugs left out of this round's draw (sorted) and the
        reference the round actually used (the stand-in when the usual one failed; optional).
        Written here only, never before the reveal.

        `served` ({label: {calls, mixed}}): for each plant that mixes two providers, its answered probe
        calls and how many of them its other provider or model answered, to compare with the share in
        its params. Omitted when there is none. Written here only as well."""
        assert self._doc is not None and self._doc["id"] == plan.round_id, "no staged round"
        head = asdict(headline) if headline is not None else None
        cost = round(cost, 6)
        unprobed_set = set(unprobed)
        doc = dict(self._doc)
        doc.update(
            status="revealed",
            plan=plan.model_dump(mode="json"),
            # the exact bytes the plan hash was taken over: a browser hashes these as-is instead
            # of re-serialising the plan (JSON.parse loses Python's number and escape formatting)
            plan_canonical=canonical_json(plan).decode("utf-8"),
            unavailable=sorted(unavailable),
            miners=[
                {
                    "hotkey": hk,
                    "uid": uid,
                    "kind": kind,
                    "verdicts": dict(verdicts[hk].p) if verdicts.get(hk) else {},
                    "score": round(scores.get(hk, 0.0), 6),
                    **({"ema": round(ema.get(hk, 0.0), 6)} if ema is not None else {}),
                    **({"weight": round(weights.get(uid, 0.0), 6)} if weights is not None else {}),
                    **({"unprobed": True} if hk in unprobed_set else {}),
                }
                for hk, (uid, kind) in sorted(miners.items(), key=lambda kv: kv[1][0])
            ],
            real_target_verdicts={k: round(v, 4) for k, v in sorted(real_verdicts.items())},
            headline=head,
            cost_usd=cost,
        )
        entry = {"id": plan.round_id, "status": "revealed", "started_at": doc["started_at"],
                 "headline": head, "cost_usd": cost}
        if head is None:
            doc["no_valid_verdicts"] = entry["no_valid_verdicts"] = True
        if spend is not None:
            doc["spend"] = dict(spend)
        if health is not None:
            doc["health"] = {"checked": int(health["checked"]),
                             "dropped": sorted(health["dropped"])}
            if health.get("reference"):
                doc["health"]["reference"] = str(health["reference"])
        if served:
            doc["served"] = {label: dict(n) for label, n in sorted(served.items())}
        try:
            await self._blob.put_json(f"rounds/{plan.round_id}.json", doc)
        except BaseException:
            self.abort_round()
            raise
        self._doc = doc
        if head is not None:
            self._headline = head
        self._set_entry(entry)
        await self._put_index()
        await self._blob.put_json("verdicts/latest.json", signed_list)
        await self._ping_web(plan.round_id)

    async def set_status(self, status: str) -> None:
        """`paused_credit` also marks the current unrevealed round's index entry (one index write;
        no round document is written for it)."""
        self._status = status
        if status == "paused_credit" and self._doc and self._doc["status"] == "sealed":
            self._doc["status"] = "paused_credit"
            self._set_entry({"id": self._doc["id"], "status": "paused_credit",
                             "started_at": self._doc["started_at"]})
        await self._put_index()
        await self._ping_web(self._doc["id"] if self._doc else None)
