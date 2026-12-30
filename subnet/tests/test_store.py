"""Vercel Blob writer: request shape (as @vercel/blob sends it), document schemas, writer
invariant, signed buyer list. Every HTTP call goes to an httpx.MockTransport."""

import asyncio
import hashlib
import json
import logging
import random
import re

import bittensor as bt
import httpx
import pytest
from bittensor.sp_core import Keypair

from quantsnare import store as st
from quantsnare.mutations import load_families
from quantsnare.plan import canonical_json, make_plan, plan_hash
from quantsnare.protocol import Verdicts
from quantsnare.scoring import Headline
from quantsnare.types import ProviderInfo

TOKEN = "vercel_blob_rw_STOREID123_secretpart"
BASE = "https://storeid123.public.blob.vercel-storage.com"
REGISTRY = [
    ProviderInfo("cerebras/fp16", "Cerebras", "fp16", True),
    ProviderInfo("together/fp8", "Together", "fp8", False),
    ProviderInfo("fireworks", "Fireworks", "fp8", False),
    ProviderInfo("deepinfra/fp4", "DeepInfra", "fp4", False),
    ProviderInfo("novita/fp8", "Novita", "fp8", False),
]


class FakeBlob:
    """Records PUTs; serves what was PUT back on the public base URL."""

    def __init__(self, fail_status: int | None = None):
        self.puts: list[tuple[httpx.Request, dict]] = []
        self.docs: dict[str, bytes] = {}
        self.fail_status = fail_status

    def handler(self, req: httpx.Request) -> httpx.Response:
        if req.method == "PUT":
            if self.fail_status:
                return httpx.Response(self.fail_status, json={"error": {"code": "forbidden"}})
            path = req.url.params["pathname"]
            self.puts.append((req, json.loads(req.content)))
            self.docs[path] = req.content
            return httpx.Response(200, json={"url": f"{BASE}/{path}", "pathname": path})
        if req.method == "GET" and req.url.host.endswith("blob.vercel-storage.com"):
            path = req.url.path.lstrip("/")
            if path in self.docs:
                return httpx.Response(200, content=self.docs[path])
            return httpx.Response(404, text="not found")
        return httpx.Response(500)

    def doc(self, path: str) -> dict:
        return json.loads(self.docs[path])


@pytest.fixture
def blob():
    return FakeBlob()


def make_store(blob, network="ws://chain:9944", **kw):
    http = httpx.AsyncClient(transport=httpx.MockTransport(blob.handler))
    return st.Store(TOKEN, network=network, netuid=2, validator_ss58="5Validator",
                    base_url=BASE, http=http, **kw)


def a_plan(round_id=7):
    return make_plan(round_id, REGISTRY, random.Random(1), load_families(include_withheld=False))


@pytest.fixture
def wallet(tmp_path):
    w = bt.Wallet("v", "hk", path=str(tmp_path))
    w.create_new_coldkey(use_password=False, suppress=True, on_mnemonic=lambda _m: None)
    w.create_new_hotkey(use_password=False, suppress=True, on_mnemonic=lambda _m: None)
    return w


PRE_KEYS = {"id", "network", "netuid", "validator_ss58", "started_at", "plan_hash",
            "plan_commit_block", "reveal_drand_round", "status", "labels", "sealed_sha256"}
SEALED_ENTRY_KEYS = {"id", "status", "started_at", "plan_hash", "plan_commit_block",
                     "reveal_drand_round", "validator_ss58", "labels", "sealed_sha256"}


def forbidden_words():
    words = {p.slug for p in REGISTRY} | {p.name for p in REGISTRY}
    words |= {"target", "control", "plant", "params", "family", "role", "provider"}
    words |= {f.name for f in load_families(include_withheld=True)}
    return words


def assert_no_plan_secrets(body):
    """Whole-token match: a slug, name, role or family word may not appear anywhere. Key names
    like the headline's "n_controls" are not the word "control"."""
    text = json.dumps(body)
    for word in forbidden_words():
        pattern = rf"(?<![A-Za-z0-9_]){re.escape(word)}(?![A-Za-z0-9_])"
        assert not re.search(pattern, text), f"{word!r} leaked into a pre-reveal write"


async def run_pre_reveal(store, plan):
    store.start_round(plan.round_id, [e.label for e in plan.endpoints], 123456)
    store.record_plan_commit(plan_hash(plan), 42)
    await store.record_sealed({"5MinerA": "ab" * 32, "5MinerB": "cd" * 32})


async def test_put_matches_vercel_blob_sdk(blob):
    store = make_store(blob)
    plan = a_plan()
    await run_pre_reveal(store, plan)
    req, _ = blob.puts[0]
    assert req.method == "PUT"
    assert str(req.url) == "https://vercel.com/api/blob/?pathname=index.json"
    h = req.headers
    assert h["authorization"] == f"Bearer {TOKEN}"
    assert h["x-api-version"] == st.API_VERSION
    assert h["x-vercel-blob-access"] == "public"
    assert h["x-add-random-suffix"] == "0"
    assert h["x-allow-overwrite"] == "1"
    assert h["x-content-type"] == "application/json"
    assert h["x-cache-control-max-age"] == "60"
    assert h["x-vercel-blob-store-id"] == "STOREID123"


async def test_seal_time_write_is_the_index_and_carries_no_secrets(blob):
    """Ruling B: the one pre-reveal write is index.json; the round's sealed details live in its
    index entry; rounds/<id>.json does not exist before the reveal."""
    store = make_store(blob)
    plan = a_plan()
    await run_pre_reveal(store, plan)
    assert [r.url.params["pathname"] for r, _ in blob.puts] == ["index.json"]
    assert "rounds/7.json" not in blob.docs
    for _req, body in blob.puts:
        assert_no_plan_secrets(body)
    index = blob.doc("index.json")
    entry = index["rounds"][0]
    assert set(entry) == SEALED_ENTRY_KEYS
    assert entry["status"] == "sealed" and entry["id"] == 7
    assert entry["plan_hash"] == plan_hash(plan) and entry["plan_commit_block"] == 42
    assert entry["reveal_drand_round"] == 123456
    assert entry["labels"] == [f"ep-{i:02d}" for i in range(1, 21)]
    assert entry["sealed_sha256"] == {"5MinerA": "ab" * 32, "5MinerB": "cd" * 32}
    assert entry["validator_ss58"] == "5Validator" and index["netuid"] == 2


async def test_seal_time_index_after_a_revealed_round_carries_no_secrets(blob, wallet):
    """The seal-time index also holds earlier revealed entries (headline numbers only)."""
    store = make_store(blob)
    first = a_plan(1)
    await run_pre_reveal(store, first)
    await reveal(store, first, wallet)
    second = a_plan(2)
    await run_pre_reveal(store, second)
    req, body = blob.puts[-1]
    assert req.url.params["pathname"] == "index.json"
    assert_no_plan_secrets(body)
    assert [(r["id"], r["status"]) for r in body["rounds"]] == [(2, "sealed"), (1, "revealed")]
    assert set(body["rounds"][1]) == {"id", "status", "started_at", "headline", "cost_usd"}


def test_word_check_catches_a_real_leak():
    with pytest.raises(AssertionError):
        assert_no_plan_secrets({"rounds": [{"labels": ["together/fp8"]}]})
    with pytest.raises(AssertionError):
        assert_no_plan_secrets({"x": "control"})
    assert_no_plan_secrets({"headline": {"n_controls": 5}})


async def test_a_round_makes_four_puts(blob, wallet):
    store = make_store(blob)
    plan = a_plan()
    await run_pre_reveal(store, plan)
    await reveal(store, plan, wallet)
    assert [r.url.params["pathname"] for r, _ in blob.puts] == [
        "index.json", "rounds/7.json", "index.json", "verdicts/latest.json"]


async def reveal(store, plan, wallet):
    labels = [e.label for e in plan.endpoints]
    verdicts = {"5MinerA": Verdicts(round_id=plan.round_id, p={labels[0]: 0.9, labels[1]: 0.1}),
                "5MinerB": None}
    scores = {"5MinerA": 0.5, "5MinerB": 0.0}
    real = {"together/fp8": 0.72, "novita/fp8": 0.2}
    signed = st.signed_verdict_list(wallet, model=plan.model, round_id=plan.round_id,
                                    real_verdicts=real)
    store.record_incentive(plan.round_id, {"reference": 0.6, "sybil": 0.4})
    await store.reveal_round(
        plan, scores, verdicts, real, Headline(80.0, 10.0, 10, 5), 0.0123, signed,
        unavailable={labels[2]}, miners={"5MinerA": (3, "reference"), "5MinerB": (4, "sybil")},
        ema={"5MinerA": 0.15, "5MinerB": 0.0, "5Gone": 0.2}, weights={3: 1.0},
    )
    return signed


async def test_revealed_doc_schema_and_plan_hash(blob, wallet):
    store = make_store(blob)
    plan = a_plan()
    await run_pre_reveal(store, plan)
    await reveal(store, plan, wallet)
    doc = blob.doc("rounds/7.json")
    assert set(doc) == PRE_KEYS | {"plan", "plan_canonical", "unavailable", "miners",
                                   "real_target_verdicts", "headline", "cost_usd"}
    assert doc["status"] == "revealed"
    canon = json.dumps(doc["plan"], sort_keys=True, separators=(",", ":")).encode()
    assert canon == canonical_json(plan)
    assert hashlib.sha256(canon).hexdigest() == doc["plan_hash"]
    assert doc["unavailable"] == [plan.endpoints[2].label]
    a, b = doc["miners"]
    assert set(a) == {"hotkey", "uid", "kind", "verdicts", "score", "ema", "weight"}
    assert a == {"hotkey": "5MinerA", "uid": 3, "kind": "reference",
                 "verdicts": {plan.endpoints[0].label: 0.9, plan.endpoints[1].label: 0.1},
                 "score": 0.5, "ema": 0.15, "weight": 1.0}
    assert b["verdicts"] == {} and b["score"] == 0.0 and b["kind"] == "sybil"
    assert b["ema"] == 0.0 and b["weight"] == 0.0  # no weight for this uid this round
    assert doc["real_target_verdicts"] == {"together/fp8": 0.72, "novita/fp8": 0.2}
    assert doc["headline"] == {"caught_pct": 80.0, "false_accusation_pct": 10.0,
                               "n_plants": 10, "n_controls": 5}
    assert doc["cost_usd"] == 0.0123


async def test_revealed_doc_carries_the_exact_canonical_plan_bytes(blob, wallet):
    """plan_canonical is the exact string the plan hash was taken over (Task 13): a browser can
    hash these bytes without re-serialising the plan."""
    store = make_store(blob)
    plan = a_plan()
    await run_pre_reveal(store, plan)
    await reveal(store, plan, wallet)
    assert [r.url.params["pathname"] for r, _ in blob.puts].count("rounds/7.json") == 1
    doc = blob.doc("rounds/7.json")
    assert doc["plan_canonical"] == canonical_json(plan).decode("utf-8")
    assert hashlib.sha256(doc["plan_canonical"].encode("utf-8")).hexdigest() == doc["plan_hash"]
    assert json.loads(doc["plan_canonical"]) == doc["plan"]


async def test_index_schema_and_local_chain_status(blob, wallet):
    store = make_store(blob)
    plan = a_plan()
    await run_pre_reveal(store, plan)
    await reveal(store, plan, wallet)
    index = blob.doc("index.json")
    assert set(index) == {"status", "network", "netuid", "headline", "updated_at", "rounds",
                          "incentive"}
    assert index["status"] == "local_chain"
    assert index["headline"]["caught_pct"] == 80.0
    r = index["rounds"][0]
    assert r["id"] == 7 and r["status"] == "revealed" and r["cost_usd"] == 0.0123
    assert r["headline"]["n_plants"] == 10
    assert index["incentive"] == {"reference": [{"round_id": 7, "value": 0.6}],
                                  "sybil": [{"round_id": 7, "value": 0.4}]}


async def test_index_running_on_public_network(blob, wallet):
    store = make_store(blob, network="test")
    plan = a_plan()
    await run_pre_reveal(store, plan)
    await reveal(store, plan, wallet)
    assert blob.doc("index.json")["status"] == "running"


async def test_paused_credit_writes_the_index_only(blob):
    store = make_store(blob)
    plan = a_plan()
    store.start_round(plan.round_id, [e.label for e in plan.endpoints], 123456)
    store.record_plan_commit(plan_hash(plan), 42)
    await store.set_status("paused_credit")
    assert [r.url.params["pathname"] for r, _ in blob.puts] == ["index.json"]
    index = blob.doc("index.json")
    assert index["status"] == "paused_credit"
    assert index["rounds"][0] == {"id": 7, "status": "paused_credit",
                                  "started_at": index["rounds"][0]["started_at"]}
    assert "rounds/7.json" not in blob.docs  # round documents are written only at reveal


async def test_load_marks_a_previous_runs_sealed_round_failed(blob, wallet):
    """A restart never resumes a round: a sealed entry left by the previous process becomes
    "failed" (its sealed details dropped), published with the next index write."""
    store = make_store(blob)
    plan = a_plan(5)
    await run_pre_reveal(store, plan)
    again = make_store(blob)
    await again.load()
    assert again._rounds[0] == {"id": 5, "status": "failed",
                                "started_at": again._rounds[0]["started_at"]}
    nxt = a_plan(6)
    await run_pre_reveal(again, nxt)
    rounds = blob.doc("index.json")["rounds"]
    assert [(r["id"], r["status"]) for r in rounds] == [(6, "sealed"), (5, "failed")]


async def test_index_keeps_last_50_newest_first_and_survives_restart(blob, wallet):
    store = make_store(blob)
    for rid in range(1, 53):
        plan = a_plan(rid)
        store.start_round(rid, [e.label for e in plan.endpoints], 1)
        store.record_plan_commit("00" * 32, rid)
        await reveal(store, plan, wallet)
    rounds = blob.doc("index.json")["rounds"]
    assert len(rounds) == 50 and rounds[0]["id"] == 52 and rounds[-1]["id"] == 3
    again = make_store(blob)
    await again.load()
    assert again.last_round_id == 52
    plan = a_plan(53)
    again.start_round(53, [e.label for e in plan.endpoints], 1)
    again.record_plan_commit("00" * 32, 53)
    await reveal(again, plan, wallet)
    assert [r["id"] for r in blob.doc("index.json")["rounds"][:2]] == [53, 52]


async def test_load_with_no_index_starts_empty(blob):
    store = make_store(blob)
    await store.load(sleep=no_sleep)
    assert store.last_round_id == 0


# ---- an unreadable index never replaces the public history ------------------------------

async def no_sleep(seconds):
    raise AssertionError("no retry expected")


def an_index(*rounds, **kw):
    """`rounds`: (id, status) pairs, newest first."""
    return {"status": "running", "network": "ws://chain:9944", "netuid": 2, "headline": None,
            "updated_at": "2026-12-30T00:00:00Z", "incentive": {"reference": [
                {"round_id": 1, "value": 0.5}]},
            "rounds": [{"id": i, "status": s, "started_at": "2026-12-30T00:00:00Z"}
                       for i, s in rounds], **kw}


def reading(*replies, published=None):
    """(store, reads): GETs answer with `replies` in turn (the last one repeats): an exception, a
    status code, raw bytes, or a document. Any PUT fails the test."""
    reads = []

    def handler(req):
        assert req.method == "GET", "nothing may be written"
        r = replies[min(len(reads), len(replies) - 1)]
        reads.append(req.url.path)
        if isinstance(r, Exception):
            raise r
        if isinstance(r, int):
            return httpx.Response(r, json={})
        return httpx.Response(200, content=r if isinstance(r, bytes) else json.dumps(r).encode())

    store = st.Store(TOKEN, network="ws://chain:9944", netuid=2, validator_ss58="5Validator",
                     base_url=BASE, http=httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    store.attach_published(published, lambda ids: None)
    return store, reads


UNREADABLE = {
    "connect": httpx.ConnectError("dns"), "timeout": httpx.ReadTimeout("slow"), "500": 500,
    "503": 503, "403": 403, "429": 429, "redirect": 302, "html": b"<html>sign in</html>",
    "cut": b'{"rounds": [', "empty": b"", "list": [], "no-rounds": {}, "null": b"null",
    "rounds-type": an_index() | {"rounds": {}}, "entry-type": an_index() | {"rounds": ["x"]},
    "entry-id": an_index() | {"rounds": [{"id": "7", "status": "revealed"}]},
    "entry-status": an_index() | {"rounds": [{"id": 7}]},
    "incentive": an_index() | {"incentive": []},
    "series": an_index() | {"incentive": {"reference": [1]}},
    "headline": an_index() | {"headline": "80%"},
}


@pytest.mark.parametrize("reply", UNREADABLE.values(), ids=UNREADABLE.keys())
@pytest.mark.parametrize("published", [None, [1, 2]], ids=["new", "known"])
async def test_unreadable_index_is_retried_then_refused(reply, published):
    store, reads = reading(reply, published=published)
    slept = []

    async def sleep(s):
        slept.append(s)

    with pytest.raises(st.IndexUnreadable) as e:
        await store.load(sleep=sleep)
    assert tuple(slept) == st.INDEX_READ_DELAYS_S and len(reads) == len(slept) + 1
    assert BASE not in str(e.value) and "storeid123" not in str(e.value)
    assert store.last_round_id == 0 and store.published == published


async def test_transient_read_failures_recover_the_whole_history():
    store, reads = reading(httpx.ConnectError("dns"), 503, an_index((2, "revealed"), (1, "revealed")))

    async def sleep(s):
        pass

    await store.load(sleep=sleep)
    assert len(reads) == 3 and store.last_round_id == 2 and store.published == [1, 2]
    assert store._incentive == {"reference": [{"round_id": 1, "value": 0.5}]}


@pytest.mark.parametrize("published", [[], [1]])
async def test_a_404_is_a_first_run_only_if_no_index_was_ever_seen(published):
    store, _ = reading(404, published=published)

    async def sleep(s):
        pass

    with pytest.raises(st.IndexUnreadable, match="404"):
        await store.load(sleep=sleep)


@pytest.mark.parametrize("stale", [an_index((1, "revealed")),
                                   an_index((2, "sealed"), (1, "revealed"))],
                         ids=["round-missing", "round-still-sealed"])
async def test_an_index_older_than_the_last_one_seen_is_not_trusted(stale):
    """The CDN may serve the previous index for a minute after a write."""
    store, reads = reading(stale, an_index((2, "revealed"), (1, "revealed")), published=[1, 2])

    async def sleep(s):
        pass

    await store.load(sleep=sleep)
    assert len(reads) == 2 and [r["status"] for r in store._rounds] == ["revealed"] * 2


async def test_index_write_that_drops_a_revealed_round_is_refused(blob):
    store = make_store(blob)
    store.attach_published([1, 2], lambda ids: None)
    store.start_round(3, ["ep-01"], 1)
    with pytest.raises(st.StoreError, match=r"revealed rounds \[1, 2\]"):
        await store.record_sealed({"5MinerA": "ab" * 32})
    with pytest.raises(st.StoreError, match="revealed rounds"):
        await store.set_status("paused_credit")
    assert blob.puts == []


async def test_published_rounds_follow_each_successful_read_and_write_only(blob, wallet):
    seen = []
    store = make_store(blob)
    store.attach_published(None, seen.append)
    for rid in (1, 2):
        await run_pre_reveal(store, a_plan(rid))
        await reveal(store, a_plan(rid), wallet)
    assert seen == [[], [1], [1], [1, 2]]
    blob.fail_status = 403
    store.start_round(3, ["ep-01"], 1)
    with pytest.raises(st.StoreError):
        await store.record_sealed({})
    assert len(seen) == 4
    again = make_store(blob)
    again.attach_published([1], seen.append)
    await again.load(sleep=no_sleep)
    assert seen[-1] == [1, 2]


async def test_only_the_retention_cap_may_drop_revealed_rounds(blob, wallet):
    store = make_store(blob)
    store.attach_published(None, lambda ids: None)
    for rid in range(1, 53):
        store.start_round(rid, ["ep-01"], 1)
        store.record_plan_commit("00" * 32, rid)
        await reveal(store, a_plan(rid), wallet)  # rounds 1 and 2 leave by the cap: accepted
    assert store.published == list(range(3, 53))
    again = make_store(blob)
    again.attach_published(store.published, lambda ids: None)
    await again.load(sleep=no_sleep)
    del again._rounds[-1]  # 49 entries: round 3 is gone and the cap does not explain it
    with pytest.raises(st.StoreError, match=r"revealed rounds \[3\]"):
        await again.set_status("running")


@pytest.mark.parametrize("reply", [an_index(), 403, httpx.ConnectError("dns")])
async def test_round_document_must_be_absent(reply):
    store, reads = reading(reply)
    with pytest.raises(st.IndexUnreadable):
        await store.ensure_unpublished(7)
    assert reads == ["/rounds/7.json"]
    store, _ = reading(404)
    await store.ensure_unpublished(7)


def test_signed_verdict_list_verifies_with_hotkey(wallet):
    real = {"b/fp8": 0.61, "a/fp4": 0.3, "c": 0.45}
    signed = st.signed_verdict_list(wallet, model="qwen/qwen3.8-27b", round_id=9,
                                    real_verdicts=real)
    assert set(signed) == {"payload_json", "signature_hex", "validator_ss58"}
    assert signed["validator_ss58"] == wallet.hotkey.ss58_address
    kp = Keypair(ss58_address=wallet.hotkey.ss58_address)
    assert kp.verify(signed["payload_json"].encode(), bytes.fromhex(signed["signature_hex"]))
    payload = json.loads(signed["payload_json"])
    assert signed["payload_json"] == json.dumps(payload, sort_keys=True, separators=(",", ":"))
    assert set(payload) == {"model", "round_id", "generated_at", "verdicts"}
    assert payload["round_id"] == 9 and payload["model"] == "qwen/qwen3.8-27b"
    assert payload["verdicts"] == [
        {"provider_slug": "a/fp4", "p": 0.3, "status": "clean"},
        {"provider_slug": "b/fp8", "p": 0.61, "status": "flagged"},
        {"provider_slug": "c", "p": 0.45, "status": "uncertain"},
    ]


async def test_verdicts_latest_written_at_reveal(blob, wallet):
    store = make_store(blob)
    plan = a_plan()
    await run_pre_reveal(store, plan)
    assert "verdicts/latest.json" not in blob.docs
    signed = await reveal(store, plan, wallet)
    assert blob.doc("verdicts/latest.json") == signed


async def test_store_error_never_carries_token(caplog):
    blob = FakeBlob(fail_status=403)
    store = make_store(blob)
    caplog.set_level(logging.DEBUG)
    store.start_round(1, ["ep-01"], 1)
    with pytest.raises(st.StoreError) as e:
        await store.record_sealed({"5MinerA": "ab" * 32})
    assert "secretpart" not in str(e.value) and "secretpart" not in caplog.text
    assert "403" in str(e.value)


async def test_transient_5xx_is_retried():
    calls = {"n": 0}

    def handler(req):
        calls["n"] += 1
        if calls["n"] < 3:
            return httpx.Response(503, json={"error": {"code": "service_unavailable"}})
        return httpx.Response(200, json={"url": "u", "pathname": "p"})

    client = st.BlobClient(TOKEN, http=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
                           backoff_s=0)
    assert await client.put_json("x.json", {"a": 1}) == "u"
    assert calls["n"] == 3


async def test_delete_uses_sdk_shape():
    seen = {}

    def handler(req):
        seen.update(method=req.method, url=str(req.url), body=json.loads(req.content),
                    auth=req.headers["authorization"])
        return httpx.Response(200, json={})

    client = st.BlobClient(TOKEN, http=httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    await client.delete([f"{BASE}/_selftest/x.json"])
    assert seen == {"method": "POST", "url": "https://vercel.com/api/blob/delete",
                    "body": {"urls": [f"{BASE}/_selftest/x.json"]}, "auth": f"Bearer {TOKEN}"}


async def test_write_budget_caps_calls_and_rolls_over():
    now = [1_000_000.0]
    budget = st.WriteBudget(2, [], clock=lambda: now[0])
    sent = []
    client = st.BlobClient(TOKEN, budget=budget, http=httpx.AsyncClient(
        transport=httpx.MockTransport(lambda r: sent.append(r) or httpx.Response(200, json={}))))
    await client.put_json("a.json", {})
    await client.put_json("b.json", {})
    with pytest.raises(st.BlobBudgetExhausted):
        await client.put_json("c.json", {})
    assert len(sent) == 2
    now[0] += st.BUDGET_WINDOW_S + 1  # the first two writes age out of the window
    await client.put_json("c.json", {})
    assert len(sent) == 3 and budget.used() == 1


async def test_retries_are_charged_to_the_budget():
    budget = st.WriteBudget(10)
    client = st.BlobClient(TOKEN, budget=budget, backoff_s=0, http=httpx.AsyncClient(
        transport=httpx.MockTransport(lambda r: httpx.Response(503, json={}))))
    with pytest.raises(st.StoreError):
        await client.put_json("a.json", {})
    assert budget.used() == st.MAX_ATTEMPTS


# ---- fix round 1: failed rounds, reveal-write failure, no valid verdicts, lagged incentive ---

async def test_failed_round_is_marked_failed_with_no_extra_write(blob, wallet):
    store = make_store(blob)
    first = a_plan(1)
    await run_pre_reveal(store, first)  # the one pre-reveal PUT happened, then the round died
    store.abort_round()
    assert len(blob.puts) == 1, "abort_round must not write"
    second = a_plan(2)
    await run_pre_reveal(store, second)
    await reveal(store, second, wallet)
    rounds = blob.doc("index.json")["rounds"]
    assert [(r["id"], r["status"]) for r in rounds] == [(2, "revealed"), (1, "failed")]
    store.abort_round()  # a revealed round is never turned into a failed one
    assert store._rounds[0]["status"] == "revealed"


class FailRoundReveal(FakeBlob):
    """Refuses every write of rounds/<id>.json (written only at the reveal) with a 403."""

    def handler(self, req):
        if req.method == "PUT" and req.url.params["pathname"].startswith("rounds/"):
            return httpx.Response(403, json={"error": {"code": "forbidden"}})
        return super().handler(req)


async def test_reveal_write_failure_never_advertises_revealed(wallet):
    blob = FailRoundReveal()
    store = make_store(blob)
    plan = a_plan(1)
    await run_pre_reveal(store, plan)
    with pytest.raises(st.StoreError):
        await reveal(store, plan, wallet)
    # only the seal-time index: no index ever advertised the round as revealed
    assert [r.url.params["pathname"] for r, _ in blob.puts] == ["index.json"]
    assert store._rounds[0] == {"id": 1, "status": "failed",
                                "started_at": store._rounds[0]["started_at"]}
    second = a_plan(2)
    store.start_round(2, [e.label for e in second.endpoints], 1)
    store.record_plan_commit("00" * 32, 99)
    await store.set_status("paused_credit")  # the next index write carries the failed entry
    rounds = blob.doc("index.json")["rounds"]
    assert [(r["id"], r["status"]) for r in rounds] == [(2, "paused_credit"), (1, "failed")]
    assert "rounds/1.json" not in blob.docs


async def test_round_with_no_valid_verdicts_has_null_headline(blob, wallet):
    store = make_store(blob)
    first = a_plan(1)
    await run_pre_reveal(store, first)
    await reveal(store, first, wallet)  # a normal round: caught 80%
    plan = a_plan(2)
    await run_pre_reveal(store, plan)
    await store.reveal_round(plan, {"5MinerA": 0.0}, {"5MinerA": None}, {}, None, 0.01,
                             {"payload_json": "{}", "signature_hex": "", "validator_ss58": "v"},
                             unavailable=set(), miners={"5MinerA": (3, "reference")})
    doc = blob.doc("rounds/2.json")
    assert doc["headline"] is None and doc["no_valid_verdicts"] is True
    index = blob.doc("index.json")
    entry = index["rounds"][0]
    assert entry["id"] == 2 and entry["headline"] is None and entry["no_valid_verdicts"] is True
    assert index["headline"]["caught_pct"] == 80.0  # the last valid headline, never "caught 0%"
    assert "no_valid_verdicts" not in index["rounds"][1]


async def test_incentive_rerecorded_for_a_round_replaces_it(blob, wallet):
    store = make_store(blob)
    store.record_incentive(4, {"reference": 0.1})
    store.record_incentive(4, {"reference": 0.7})
    store.record_incentive(5, {"reference": 0.8})
    assert store._incentive == {"reference": [{"round_id": 4, "value": 0.7},
                                              {"round_id": 5, "value": 0.8}]}


# ---- web revalidate ping (Task 11) ------------------------------------------------------

WEB = "https://quantsnare.example/api/revalidate"
PING_SECRET = "s" * 48


class PingBlob(FakeBlob):
    """FakeBlob that also answers (or fails) the web revalidate POST."""

    def __init__(self, ping_status: int = 204, ping_error: Exception | None = None):
        super().__init__()
        self.pings: list[httpx.Request] = []
        self.order: list[str] = []
        self.ping_status = ping_status
        self.ping_error = ping_error

    def handler(self, req: httpx.Request) -> httpx.Response:
        if req.url.host == "quantsnare.example":
            self.pings.append(req)
            self.order.append("ping")
            if self.ping_error:
                raise self.ping_error
            return httpx.Response(self.ping_status)
        if req.method == "PUT":
            self.order.append(req.url.params["pathname"])
        return super().handler(req)


async def test_reveal_pings_web_revalidate_after_its_puts(wallet):
    blob = PingBlob()
    store = make_store(blob, revalidate_url=WEB, revalidate_secret=PING_SECRET)
    budget = st.WriteBudget(100)
    store.attach_budget(budget)
    plan = a_plan()
    await run_pre_reveal(store, plan)
    await reveal(store, plan, wallet)
    # Ruling B: a ping after the seal-time index write, and one after the reveal's three PUTs
    assert blob.order == ["index.json", "ping", "rounds/7.json", "index.json",
                          "verdicts/latest.json", "ping"]
    for req in blob.pings:
        assert req.method == "POST" and str(req.url) == WEB
        assert req.headers["x-revalidate-secret"] == PING_SECRET
        assert json.loads(req.content) == {"round_id": 7}
    assert budget.used() == 4  # pings are never charged as Blob writes


async def test_paused_status_pings_web_revalidate():
    blob = PingBlob()
    store = make_store(blob, revalidate_url=WEB, revalidate_secret=PING_SECRET)
    plan = a_plan(3)
    store.start_round(3, [e.label for e in plan.endpoints], 1)
    store.record_plan_commit("00" * 32, 9)
    await store.set_status("paused_credit")
    assert blob.order == ["index.json", "ping"]
    assert json.loads(blob.pings[0].content) == {"round_id": 3}


@pytest.mark.parametrize("blob_kw", [{"ping_status": 500},
                                     {"ping_error": httpx.ConnectTimeout("slow")},
                                     {"ping_error": ValueError("not an httpx error")},
                                     {"ping_error": UnicodeEncodeError("ascii", "é", 0, 1, "x")}])
async def test_failed_ping_is_a_warning_never_raised_or_retried(wallet, caplog, blob_kw):
    blob = PingBlob(**blob_kw)
    store = make_store(blob, revalidate_url=WEB, revalidate_secret=PING_SECRET)
    plan = a_plan()
    await run_pre_reveal(store, plan)
    with caplog.at_level(logging.WARNING, logger="quantsnare.store"):
        await reveal(store, plan, wallet)  # does not raise
    assert len(blob.pings) == 2  # one per phase (seal, reveal), never retried
    warnings = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert any("revalidate" in r.getMessage() for r in warnings)
    assert all(PING_SECRET not in r.getMessage() for r in caplog.records)


async def test_no_ping_when_url_unset(wallet):
    blob = PingBlob()
    store = make_store(blob)
    plan = a_plan()
    await run_pre_reveal(store, plan)
    await reveal(store, plan, wallet)
    assert blob.pings == []


async def test_hanging_ping_is_cut_off_by_a_hard_timeout(wallet, monkeypatch, caplog):
    """asyncio.timeout caps the whole ping, not each httpx phase."""
    monkeypatch.setattr(st, "PING_TIMEOUT_S", 0.05)

    class Hang(PingBlob):
        async def handler(self, req):  # an async MockTransport handler
            if req.url.host == "quantsnare.example":
                self.pings.append(req)
                await asyncio.sleep(5)
            return FakeBlob.handler(self, req)

    blob = Hang()
    http = httpx.AsyncClient(transport=httpx.MockTransport(blob.handler))
    store = st.Store(TOKEN, network="ws://chain:9944", netuid=2, validator_ss58="5Validator",
                     base_url=BASE, http=http, revalidate_url=WEB, revalidate_secret=PING_SECRET)
    plan = a_plan()
    loop = asyncio.get_running_loop()
    t0 = loop.time()
    with caplog.at_level(logging.WARNING, logger="quantsnare.store"):
        await run_pre_reveal(store, plan)
    assert loop.time() - t0 < 1.0
    assert len(blob.pings) == 1
    assert any("revalidate" in r.getMessage() for r in caplog.records)


# ---- registered hotkeys (Task 15: who may call the web buyer API) -------------------------

async def test_index_publishes_registered_hotkeys_at_seal_and_reveal_with_no_extra_put(
        blob, wallet):
    """The metagraph hotkeys ride on the two index writes a round already makes (public chain
    data, so the writer invariant holds): sorted, de-duplicated, refreshed at each write."""
    store = make_store(blob)
    plan = a_plan()
    store.set_registered_hotkeys(["5Zed", "5Amy", "5Zed"])
    await run_pre_reveal(store, plan)
    sealed_index = blob.puts[0][1]
    assert sealed_index["registered_hotkeys"] == ["5Amy", "5Zed"]
    assert_no_plan_secrets(sealed_index)
    store.set_registered_hotkeys(["5Amy", "5Zed", "5New"])
    await reveal(store, plan, wallet)
    assert [r.url.params["pathname"] for r, _ in blob.puts] == [
        "index.json", "rounds/7.json", "index.json", "verdicts/latest.json"]
    assert blob.doc("index.json")["registered_hotkeys"] == ["5Amy", "5New", "5Zed"]


async def test_registered_hotkeys_absent_until_set_and_kept_across_restart(blob, wallet):
    store = make_store(blob)
    plan = a_plan()
    await run_pre_reveal(store, plan)
    assert "registered_hotkeys" not in blob.doc("index.json")
    store.set_registered_hotkeys(["5Amy"])
    await reveal(store, plan, wallet)
    again = make_store(blob)
    await again.load()
    await again.set_status("paused_credit")  # an index write before any metagraph read
    assert blob.doc("index.json")["registered_hotkeys"] == ["5Amy"]


async def test_health_is_written_only_at_reveal(blob, wallet):
    """The pre-round health check result lives in the round document, written at reveal only:
    never in the seal-time index write, never in the index entry."""
    store = make_store(blob)
    plan = a_plan()
    await run_pre_reveal(store, plan)
    assert all("health" not in json.dumps(body) for _req, body in blob.puts)
    signed = st.signed_verdict_list(wallet, model=plan.model, round_id=plan.round_id,
                                    real_verdicts={})
    health = {"checked": 6, "dropped": ["novita/fp8", "akashml/fp8"]}
    await store.reveal_round(plan, {}, {}, {}, None, 0.01, signed, unavailable=set(), miners={},
                             health=health)
    doc = blob.doc("rounds/7.json")
    assert doc["health"] == {"checked": 6, "dropped": ["akashml/fp8", "novita/fp8"]}  # sorted
    assert all("health" not in r for r in blob.doc("index.json")["rounds"])


async def test_health_reference_is_written_at_reveal_only(blob, wallet):
    """health.reference (the reference the round actually used, a stand-in when the usual one
    failed its check) is part of the reveal: never in a seal-time write or an index entry."""
    store = make_store(blob)
    plan = a_plan()
    await run_pre_reveal(store, plan)
    assert all("health" not in json.dumps(body) for _req, body in blob.puts)
    signed = st.signed_verdict_list(wallet, model=plan.model, round_id=plan.round_id,
                                    real_verdicts={})
    health = {"checked": 6, "dropped": ["cerebras/fp16"], "reference": "parasail/bf16"}
    await store.reveal_round(plan, {}, {}, {}, None, 0.01, signed, unavailable=set(), miners={},
                             health=health)
    assert blob.doc("rounds/7.json")["health"] == health
    assert all("parasail/bf16" not in json.dumps(r) for r in blob.doc("index.json")["rounds"])
