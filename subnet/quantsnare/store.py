"""Vercel Blob writer: the validator is the only writer of the public round documents.

Raw HTTP, matching what the official `@vercel/blob` SDK (2.9.0) sends:
  put(pathname, body, {access: "public", addRandomSuffix: false, allowOverwrite: true,
                       contentType: "application/json", cacheControlMaxAge: 60})
    -> PUT https://vercel.com/api/blob/?pathname=<pathname>
       authorization: Bearer <rw token>, x-api-version, x-vercel-blob-store-id (token part 4),
       x-vercel-blob-access, x-add-random-suffix, x-allow-overwrite, x-content-type,
       x-cache-control-max-age (60 s is the minimum the API accepts)
  del(urls) -> POST https://vercel.com/api/blob/delete  {"urls": [...]}
Reads go to the public store URL (BLOB_BASE_URL/<pathname>), no token.

Documents (see build/spec.md "Data model" and the Task 10 rulings):
  rounds/<id>.json      before reveal: exactly PRE_REVEAL_KEYS (writer invariant: no provider,
                        role, family or params); at reveal overwritten with the full reveal
  index.json            status, headline, last 50 rounds (newest first), incentive per kind
  verdicts/latest.json  {payload_json, signature_hex, validator_ss58}: the signed buyer list
The read-write token is never logged and never appears in an exception message.
"""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Callable, Collection, Mapping
from dataclasses import asdict
from datetime import UTC, datetime
from urllib.parse import urlparse

import httpx

from .plan import RoundPlan
from .protocol import Verdicts
from .scoring import Headline

log = logging.getLogger("quantsnare.store")

API_URL = "https://vercel.com/api/blob"
API_VERSION = "13"  # BLOB_API_VERSION in @vercel/blob 2.9.0
CACHE_MAX_AGE_S = 60  # the API's minimum
MAX_ROUNDS = 50
MAX_ATTEMPTS = 4
FLAG_P, CLEAN_P = 0.6, 0.3

PRE_REVEAL_KEYS = ("id", "network", "netuid", "validator_ss58", "started_at", "plan_hash",
                   "plan_commit_block", "reveal_drand_round", "status", "labels", "sealed_sha256")
LOCAL_HOSTS = {"chain", "localhost", "127.0.0.1", "0.0.0.0", "host.docker.internal"}


class StoreError(RuntimeError):
    """A Blob API call failed. The message carries the status, never the token."""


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
                 api_url: str = API_URL, backoff_s: float = 0.5):
        if not token:
            raise StoreError("blob read-write token is empty")
        self._token = token
        parts = token.split("_")
        self._store_id = parts[3] if len(parts) > 3 else ""
        self._http = http or httpx.AsyncClient(timeout=20.0)
        self._api = api_url.rstrip("/")
        self._backoff = backoff_s

    def _headers(self) -> dict[str, str]:
        return {
            "authorization": f"Bearer {self._token}",
            "x-api-version": API_VERSION,
            "x-vercel-blob-store-id": self._store_id,
        }

    async def _request(self, what: str, method: str, url: str, **kw) -> httpx.Response:
        """Retries network errors and 5xx (as the SDK does); 4xx fails at once."""
        last = ""
        for attempt in range(MAX_ATTEMPTS):
            if attempt:
                await asyncio.sleep(self._backoff * 2 ** (attempt - 1))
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
        headers = self._headers() | {"content-type": "application/json"}
        await self._request("delete", "POST", f"{self._api}/delete",
                            content=json.dumps({"urls": urls}).encode(), headers=headers)


class Store:
    """Builds and writes the public documents for one validator. See the module docstring."""

    def __init__(self, rw_token: str, *, network: str, netuid: int, validator_ss58: str,
                 base_url: str | None = None, http: httpx.AsyncClient | None = None,
                 api_url: str = API_URL, clock: Callable[[], str] = utc_now):
        self._http = http or httpx.AsyncClient(timeout=20.0)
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
        self._doc: dict | None = None

    @property
    def last_round_id(self) -> int:
        return max((r["id"] for r in self._rounds), default=0)

    async def load(self) -> None:
        """Continue the public history (rounds, incentive, headline) after a restart."""
        if not self._base:
            return
        try:
            resp = await self._http.get(f"{self._base}/index.json", timeout=10.0)
        except httpx.HTTPError as exc:
            log.warning("could not read index.json (%s); starting a fresh index",
                        type(exc).__name__)
            return
        if resp.status_code != 200:
            return
        try:
            index = resp.json()
            self._rounds = [r for r in index.get("rounds", [])
                            if isinstance(r, dict) and type(r.get("id")) is int][:MAX_ROUNDS]
            self._incentive = {k: list(v) for k, v in (index.get("incentive") or {}).items()
                               if isinstance(v, list)}
            self._headline = index.get("headline")
        except (ValueError, AttributeError, TypeError):
            log.warning("index.json is malformed; starting a fresh index")

    # ---- writes -------------------------------------------------------------------------

    async def _put_round(self) -> None:
        assert self._doc is not None
        await self._blob.put_json(f"rounds/{self._doc['id']}.json", self._doc)

    async def _put_index(self) -> None:
        index = {
            "status": self._status,
            "network": self._network,
            "netuid": self._netuid,
            "headline": self._headline,
            "updated_at": self._clock(),
            "rounds": self._rounds[:MAX_ROUNDS],
            "incentive": self._incentive,
        }
        await self._blob.put_json("index.json", index)

    def _set_entry(self, entry: dict) -> None:
        self._rounds = [r for r in self._rounds if r["id"] != entry["id"]]
        self._rounds.insert(0, entry)
        self._rounds.sort(key=lambda r: r["id"], reverse=True)
        del self._rounds[MAX_ROUNDS:]

    def start_round(self, round_id: int, labels: list[str], reveal_drand_round: int) -> None:
        """Stage a new pre-reveal document (written by record_plan_commit)."""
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

    async def record_plan_commit(self, plan_hash_hex: str, block: int) -> None:
        assert self._doc is not None, "start_round first"
        self._doc["plan_hash"] = plan_hash_hex
        self._doc["plan_commit_block"] = block
        self._set_entry({"id": self._doc["id"], "status": "sealed",
                         "started_at": self._doc["started_at"]})
        await self._put_round()
        await self._put_index()

    async def record_sealed(self, sealed: Mapping[str, str]) -> None:
        """sha256 of each miner's ciphertext, published before the reveal round (one write)."""
        assert self._doc is not None, "start_round first"
        self._doc["sealed_sha256"].update(sealed)
        await self._put_round()

    def record_incentive(self, round_id: int, by_kind: Mapping[str, float]) -> None:
        """Stage chain incentive per miner kind; written with the next index write."""
        for kind, value in by_kind.items():
            series = self._incentive.setdefault(kind, [])
            series.append({"round_id": round_id, "value": round(float(value), 6)})
            del series[:-MAX_ROUNDS]

    async def reveal_round(
        self,
        plan: RoundPlan,
        scores: Mapping[str, float],
        verdicts: Mapping[str, Verdicts | None],
        real_verdicts: Mapping[str, float],
        headline: Headline,
        cost: float,
        signed_list: dict,
        *,
        unavailable: Collection[str],
        miners: Mapping[str, tuple[int, str]],
    ) -> None:
        """Overwrite rounds/<id>.json with the full reveal, then index.json and the buyer list."""
        assert self._doc is not None and self._doc["id"] == plan.round_id, "no staged round"
        head = asdict(headline)
        cost = round(cost, 6)
        self._doc.update(
            status="revealed",
            plan=plan.model_dump(mode="json"),
            unavailable=sorted(unavailable),
            miners=[
                {
                    "hotkey": hk,
                    "uid": uid,
                    "kind": kind,
                    "verdicts": dict(verdicts[hk].p) if verdicts.get(hk) else {},
                    "score": round(scores.get(hk, 0.0), 6),
                }
                for hk, (uid, kind) in sorted(miners.items(), key=lambda kv: kv[1][0])
            ],
            real_target_verdicts={k: round(v, 4) for k, v in sorted(real_verdicts.items())},
            headline=head,
            cost_usd=cost,
        )
        await self._put_round()
        self._headline = head
        self._set_entry({"id": plan.round_id, "status": "revealed",
                         "started_at": self._doc["started_at"], "headline": head,
                         "cost_usd": cost})
        await self._put_index()
        await self._blob.put_json("verdicts/latest.json", signed_list)

    async def set_status(self, status: str) -> None:
        """`paused_credit` also marks the current unrevealed round (same pre-reveal keys)."""
        self._status = status
        if status == "paused_credit" and self._doc and self._doc["status"] == "sealed":
            self._doc["status"] = "paused_credit"
            self._set_entry({"id": self._doc["id"], "status": "paused_credit",
                             "started_at": self._doc["started_at"]})
            if self._doc["plan_hash"] is not None:
                await self._put_round()
        await self._put_index()
