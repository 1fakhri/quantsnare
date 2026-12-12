"""Adversary miners for the demo: four cheating strategies that lose to the honest reference.

  AlwaysClean  P = 0.05 for every label with at least one usable result.
  Copier       replays the top miner of the latest *revealed* round from the public Blob store.
  Sybil        the reference strategy from one shared secret file: N hotkeys, identical outputs.
  Lookup       matches each endpoint's answer to a fingerprint table of public OpenRouter calls.

AlwaysClean, Copier and Lookup submit one fixed 1-probe suite (FINGERPRINT_PROBE, temperature 0
by default, max_tokens 16), identical every round.

Copier's source contract (the Task 10 writer produces exactly this; keys not listed are ignored):
  GET {source_url}/index.json
      {"status": str, "headline": str,
       "rounds": [{"id": int,
                   "status": "sealed" | "revealed" | "paused_credit" | "failed", ...}, ...], ...}
  GET {source_url}/rounds/{id}.json
      {"status": "revealed",
       "miners": [{"hotkey": str, "uid": int, "kind": str,
                   "verdicts": {label: p}, "score": float}, ...], ...}
Only a round that index.json AND its own document both mark "revealed" is ever used ("failed": the
round errored before its reveal and never is). The labels
are reshuffled every round, so the replayed verdicts are noise: that is the point of the demo.

Lookup table: quantsnare/miner/lookup_table.json, built live by scripts/build_lookup_table.py:
  {slug: {"declared_quant": str, "tokens": [str, ...], "logprobs": [top-1 lp per position]}}
"""

from __future__ import annotations

import json
import logging
import math
import os
from pathlib import Path
from typing import Any

import httpx

from ..protocol import EndpointResponses, Message, Probe, ProbeResult, ProbeSuite, Verdicts
from .reference import ReferenceStrategy, load_reference_secret
from .server import MinerStrategy

log = logging.getLogger("quantsnare.miner.adversaries")

CLEAN_P = 0.05
FP4_P = 0.9
OTHER_P = 0.1
FETCH_TIMEOUT_S = 10.0
MAX_DOC_BYTES = 1_000_000
TABLE_PATH = Path(__file__).with_name("lookup_table.json")

FINGERPRINT_PROBE = Probe(
    id="fingerprint",
    messages=[Message(role="user", content="Write one short sentence about the sea.")],
    max_tokens=16,
)
_SUITE = ProbeSuite(probes=[FINGERPRINT_PROBE])


def top1_logprobs(logprobs: list[list[tuple[str, float]]]) -> list[float | None]:
    """Top-1 logprob per position (None where the position has no usable entry)."""
    out: list[float | None] = []
    for pos in logprobs:
        try:
            lp = float(pos[0][1])
        except (IndexError, TypeError, ValueError):
            out.append(None)
            continue
        out.append(lp if math.isfinite(lp) else None)
    return out


def _num(v: Any) -> float | None:
    """A finite, sane number from untrusted JSON, else None (bool, str, NaN, inf, huge ints)."""
    if type(v) in (int, float) and -1e6 < v < 1e6:
        return float(v)
    return None


def _first_ok(results: list[Any]) -> ProbeResult | None:
    for r in results or []:
        if isinstance(r, ProbeResult):
            return r
    return None


class AlwaysClean:
    def probes(self, round_id: int) -> ProbeSuite:
        return _SUITE

    async def verdicts(self, responses: EndpointResponses) -> Verdicts:
        return Verdicts(round_id=responses.round_id, p=_clean_p(responses))


def _clean_p(responses: EndpointResponses) -> dict[str, float]:
    return {lb: CLEAN_P for lb, rs in responses.results.items() if _first_ok(rs) is not None}


class Copier:
    """Replays the best-scoring miner of the latest revealed round by label (see module docstring)."""

    def __init__(self, source_url: str, http_client: httpx.AsyncClient | None = None):
        self._url = source_url.rstrip("/")
        self._client = http_client

    def probes(self, round_id: int) -> ProbeSuite:
        return _SUITE

    async def _get_json(self, client: httpx.AsyncClient, path: str) -> Any:
        buf = bytearray()
        async with client.stream("GET", f"{self._url}/{path}", timeout=FETCH_TIMEOUT_S) as r:
            r.raise_for_status()
            async for chunk in r.aiter_bytes():
                buf += chunk
                if len(buf) > MAX_DOC_BYTES:
                    raise ValueError(f"{path} exceeds {MAX_DOC_BYTES} bytes")
        return json.loads(bytes(buf))

    async def _top_verdicts(self, client: httpx.AsyncClient) -> dict[str, float]:
        index = await self._get_json(client, "index.json")
        revealed = [
            r["id"] for r in index["rounds"]
            if isinstance(r, dict) and r.get("status") == "revealed" and type(r.get("id")) is int
        ]
        if not revealed:
            raise ValueError("no revealed round")
        rid = max(revealed)
        doc = await self._get_json(client, f"rounds/{rid}.json")
        if doc.get("status") != "revealed":
            raise ValueError(f"round {rid} document is not revealed")
        if doc.get("id") != rid:
            raise ValueError(f"round {rid} document carries id {str(doc.get('id'))[:20]}")
        scored = [m for m in doc["miners"] if isinstance(m, dict)
                  and _num(m.get("score")) is not None and isinstance(m.get("verdicts"), dict)]
        if not scored:
            raise ValueError(f"round {rid} has no scored miners")
        return max(scored, key=lambda m: _num(m["score"]))["verdicts"]

    async def verdicts(self, responses: EndpointResponses) -> Verdicts:
        base = _clean_p(responses)
        client = self._client or httpx.AsyncClient()
        try:
            src = await self._top_verdicts(client)
        except Exception as exc:  # network, status, parse, schema: all fall back
            log.warning("copier: source unusable (%s: %s); answering always-clean",
                        type(exc).__name__, str(exc)[:200])
            return Verdicts(round_id=responses.round_id, p=base)
        finally:
            if self._client is None:
                await client.aclose()
        p = dict(base)
        for lb in p:
            v = _num(src.get(lb))
            if v is not None:
                p[lb] = min(1.0, max(0.0, v))
        return Verdicts(round_id=responses.round_id, p=p)


def load_lookup_table(path: str | os.PathLike = TABLE_PATH) -> dict[str, dict]:
    return json.loads(Path(path).read_text("utf-8"))


def _distance(tokens: list[str], lps: list[float | None], entry: dict) -> tuple[int, float]:
    et: list[str] = entry.get("tokens") or []
    el = [float(x) for x in entry.get("logprobs") or []]
    n = max(len(tokens), len(et))
    mismatch = sum(1 for i in range(n) if i >= len(tokens) or i >= len(et) or tokens[i] != et[i])
    diffs = [abs(a - el[i]) for i, a in enumerate(lps[: len(el)]) if a is not None]
    return mismatch, (sum(diffs) / len(diffs) if diffs else 0.0)


class Lookup:
    """Nearest fingerprint-table entry wins: P = 0.9 if it declares fp4, else 0.1."""

    def __init__(self, table: dict[str, dict] | None = None):
        self._table = table

    def probes(self, round_id: int) -> ProbeSuite:
        return _SUITE

    def _entries(self) -> dict[str, dict]:
        if self._table is None:
            self._table = load_lookup_table()
        return self._table

    def classify(self, res: ProbeResult) -> float:
        tokens = list(res.tokens)
        lps = top1_logprobs(res.logprobs)
        best: tuple[int, float, str] | None = None
        best_entry: dict | None = None
        for slug in sorted(self._entries()):
            entry = self._entries()[slug]
            m, d = _distance(tokens, lps, entry)
            if best is None or (m, d) < best[:2]:
                best, best_entry = (m, d, slug), entry
        if best_entry is None:
            return OTHER_P
        return FP4_P if best_entry.get("declared_quant") == "fp4" else OTHER_P

    async def verdicts(self, responses: EndpointResponses) -> Verdicts:
        p: dict[str, float] = {}
        for lb, rs in responses.results.items():
            res = _first_ok(rs)
            if res is not None:
                p[lb] = self.classify(res)
        return Verdicts(round_id=responses.round_id, p=p)


def strategy_for(kind: str, **kwargs: Any) -> MinerStrategy:
    """kwargs: secret_path (reference, sybil), source_url (copier); optional coeffs/table/http_client."""
    if kind in ("reference", "sybil"):
        # Sybil: every hotkey builds this from the same secret file, so suites and verdicts match.
        return ReferenceStrategy(load_reference_secret(kwargs.pop("secret_path")), **kwargs)
    if kind == "always_clean":
        return AlwaysClean(**kwargs)
    if kind == "copier":
        return Copier(**kwargs)
    if kind == "lookup":
        return Lookup(**kwargs)
    raise ValueError(f"unknown strategy kind {kind!r}")
