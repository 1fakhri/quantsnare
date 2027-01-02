"""Validator round loop against fakes: chain, OpenRouter, miners (httpx.MockTransport), and the
real Store writing into a fake Blob. The timelock opener is faked: no drand needed."""

import asyncio
import dataclasses
import hashlib
import itertools
import json
import random
import re
import time
from pathlib import Path

import bittensor as bt
import httpx
import pytest
from bittensor import timelock
from bittensor.sp_core import Keypair

from quantsnare import auth, cli, scoring
from quantsnare import validator as vmod
from quantsnare.beacon import BeaconUnreachable, Signature
from quantsnare.config import Settings
from quantsnare.mutations import load_families
from quantsnare.openrouter import CreditExhausted, EndpointUnavailable
from quantsnare.plan import make_plan, plan_hash
from quantsnare.protocol import Probe, ProbeSuite, Verdicts, encode_verdicts
from quantsnare.sealing import SealError
from quantsnare.store import IndexUnreadable, Store
from quantsnare.types import ChatResult, Neuron, ProviderInfo
from quantsnare.uplink import Uplink
from tests.test_store import BASE, TOKEN, FakeBlob

REGISTRY = [
    ProviderInfo("cerebras/fp16", "Cerebras", "fp16", True, price_in=1e-7, price_out=2e-7),
    ProviderInfo("together/fp8", "Together", "fp8", False),
    ProviderInfo("fireworks", "Fireworks", "fp8", False),
    ProviderInfo("deepinfra/fp4", "DeepInfra", "fp4", False),
    ProviderInfo("novita/fp8", "Novita", "fp8", False),
    ProviderInfo("parasail/bf16", "Parasail", "bf16", False),
    ProviderInfo("nologprobs/fp8", "NoLogprobsCo", "fp8", False, supports_logprobs=False),
]
FAKE_SEAL = b"FAKESEAL"
SUITE = ProbeSuite(probes=[
    Probe(id="a", messages=[{"role": "user", "content": "alpha"}], max_tokens=8),
    Probe(id="b", messages=[{"role": "user", "content": "beta"}], max_tokens=8),
])


def fake_seal(v: Verdicts) -> str:
    return (FAKE_SEAL + encode_verdicts(v)).hex()


class FakeBeacon:
    """Answers at once, for every round. `down`: no relay before the round; `missing`: that many
    requests for a reveal signature get none."""

    def __init__(self, now):
        self.now = now
        self.down, self.missing = False, 0
        self.checks: list[float] = []
        self.asked_at: list[float] = []

    async def check(self):
        self.checks.append(self.now())
        if self.down:
            raise BeaconUnreachable("no drand relay returned a recent round")

    async def signature(self, round_):
        self.asked_at.append(self.now())
        if self.missing:
            self.missing -= 1
            return None
        return Signature(round_, "ab" * 48)


async def fake_opener(sealed_hex: str, signature: Signature) -> bytes:
    raw = bytes.fromhex(sealed_hex)
    if not raw.startswith(FAKE_SEAL):
        raise SealError("not a fake seal")
    return raw[len(FAKE_SEAL):]


class FakeRouter:
    def __init__(self, events, fail_slugs=(), credit_after=None, cost=0.0001, registry=None,
                 delay=0.0):
        self.events = events
        self.fail_slugs = set(fail_slugs)
        self.credit_after = credit_after
        self.cost = cost  # USD reported per call (usage.cost), or a function of max_tokens
        self.registry = REGISTRY if registry is None else registry
        self.delay = delay  # seconds per call: lets OPENROUTER_CONCURRENCY calls overlap
        self.presend_error = False  # raise ValueError as body validation does, before sending
        self.calls: list[dict] = []
        self.registry_calls = 0
        # pre-round health check: health calls are kept apart from probe calls. `fail_slugs`
        # pass the health check and fail mid-round; `dead` fail everything.
        self.health_calls: list[dict] = []
        self.dead: set[str] = set()
        self.health_hang: set[str] = set()  # never answer (the health timeout must drop them)
        self.health_malformed: set[str] = set()  # 200 with an empty body
        self.health_presend: set[str] = set()  # fail before sending (body validation)
        self.health_credit = False
        self.health_cost = 0.0
        self.health_delay = 0.0
        self.health_inflight = self.health_max_inflight = 0
        # canaries are kept apart too. They fail with `fail_slugs` and `dead`, never for a prompt.
        self.canary_calls: list[dict] = []
        # and so are the checks of the plants' second providers: {slug, model, max_tokens}
        self.second_calls: list[dict] = []
        self.second_fails = lambda slug, model, max_tokens: False
        self.canary_cost = 0.0

    async def fetch_registry(self, model):
        self.registry_calls += 1
        return self.registry

    @staticmethod
    def is_health(messages, max_tokens) -> bool:
        probe = getattr(vmod, "HEALTH_MESSAGES", None)
        return probe is not None and [dict(m) for m in messages] == [dict(m) for m in probe] \
            and max_tokens in (vmod.HEALTH_MAX_TOKENS, vmod.PROBE_CHECK_MAX_TOKENS)

    @staticmethod
    def is_canary(messages, max_tokens) -> bool:
        """Also when a family cut its start off or put a system prompt before it."""
        text = str(messages[-1]["content"])
        return (max_tokens == vmod.CANARY_MAX_TOKENS and re.search(r"\d{6}$", text) is not None
                and vmod.CANARY_TEXT.format(int(text[-6:])).endswith(text))

    async def _health(self, slug, model, messages, max_tokens, temperature, top_p, extra):
        if model != vmod.MODEL or max_tokens != vmod.HEALTH_MAX_TOKENS:
            self.second_calls.append({"slug": slug, "model": model, "max_tokens": max_tokens})
            if slug in self.dead or self.second_fails(slug, model, max_tokens):
                raise EndpointUnavailable("refused")
            return ChatResult(text="Hi", tokens=["Hi"], logprobs=[[("Hi", -0.1)]], cost_usd=0.0)
        self.events.append(("health", slug))
        self.health_calls.append({"slug": slug, "model": model, "messages": messages,
                                  "max_tokens": max_tokens, "temperature": temperature,
                                  "top_p": top_p, "extra": extra})
        self.health_inflight += 1
        self.health_max_inflight = max(self.health_max_inflight, self.health_inflight)
        try:
            if self.health_delay:
                await asyncio.sleep(self.health_delay)
            if slug in self.health_hang:
                await asyncio.sleep(3600)
            if self.health_credit:
                raise CreditExhausted("402")
            if slug in self.health_presend:
                raise ValueError("max_tokens 0 is below the minimum")  # never left
            if slug in self.dead:
                raise EndpointUnavailable("down")
            if slug in self.health_malformed:
                return ChatResult(text="", tokens=[], logprobs=[], cost_usd=self.health_cost)
            return ChatResult(text="Hi", tokens=["Hi"], logprobs=[[("Hi", -0.1)]],
                              cost_usd=self.health_cost)
        finally:
            self.health_inflight -= 1

    async def chat(self, slug, model, messages, *, max_tokens, temperature=0, top_p=None,
                   extra=None, api_key, prices=None, retry=True):
        assert api_key == "sk-or-test"
        if self.is_health(messages, max_tokens):
            return await self._health(slug, model, messages, max_tokens, temperature, top_p,
                                      extra)
        if self.is_canary(messages, max_tokens):
            self.canary_calls.append({"slug": slug, "model": model, "messages": messages})
            if slug in self.fail_slugs or slug in self.dead:
                raise EndpointUnavailable("down")
            return ChatResult(text="1", tokens=["1"], logprobs=[[("1", -0.1)]],
                              cost_usd=self.canary_cost)
        self.events.append(("chat", slug))
        self.calls.append({"slug": slug, "model": model, "messages": messages,
                           "max_tokens": max_tokens, "prices": prices})
        if self.credit_after is not None and len(self.calls) > self.credit_after:
            raise CreditExhausted("402")
        if self.presend_error:
            raise ValueError("max_tokens 99 exceeds the cap of 64")
        if self.delay:
            await asyncio.sleep(self.delay)
        if slug in self.fail_slugs or slug in self.dead:
            raise EndpointUnavailable("down")
        return ChatResult(text=f"out-{len(messages)}", tokens=["out"], logprobs=[[("out", -0.1)]],
                          cost_usd=self.cost(max_tokens) if callable(self.cost) else self.cost)


class FakeChain:
    def __init__(self, wallet, neurons, events):
        self.wallet = wallet
        self.neurons = neurons
        self.events = events
        self.commitment = None
        self.weights: list[dict] = []
        self.head = 1000
        self.history: dict[int, str] = {}
        self.pruned: set[int] = set()
        self.weights_error: Exception | None = None
        self.stale_drand_errors = 0
        self.miners_error: Exception | None = None
        self.block_error: Exception | None = None
        self.block_step = 0  # blocks the head advances per block() call
        self.hp: dict | Exception = {"weights_rate_limit": 100, "activity_cutoff_factor": 50000,
                                     "tempo": 10}  # keep-alive interval 250 blocks
        self.incentive_of: dict[int, float] | None = None

    async def commit_plan_hash(self, netuid, hex_hash):
        self.events.append(("commit", hex_hash))
        self.commitment = hex_hash
        self.history[self.head] = hex_hash
        return self.head

    async def plan_commitment(self, netuid, hotkey, block=None):
        if block is None:
            last = max(self.history, default=None)
            return (self.history[last], last) if last is not None else (None, None)
        if block in self.pruned:
            raise RuntimeError("State already discarded")
        older = [b for b in self.history if b <= block]
        return (self.history[max(older)], max(older)) if older else (None, None)

    async def read_plan_commitment(self, netuid, hotkey, block=None):
        return (await self.plan_commitment(netuid, hotkey, block))[0]

    async def miners(self, netuid):
        if self.miners_error:
            raise self.miners_error
        return self.neurons

    async def block(self):
        if self.block_error:
            raise self.block_error
        self.head += self.block_step
        return self.head

    async def hyperparameters(self, netuid):
        if isinstance(self.hp, Exception):
            raise self.hp
        return self.hp

    async def set_weights(self, netuid, weights):
        if self.stale_drand_errors:
            self.stale_drand_errors -= 1
            raise RuntimeError("Reveal round is older than the most recently stored DRAND round.")
        if self.weights_error:
            raise self.weights_error
        self.events.append(("weights", weights))
        self.weights.append(weights)
        return "0xabc"

    async def incentive(self, netuid):
        if self.incentive_of is not None:
            return self.incentive_of
        return {n.uid: 0.1 for n in self.neurons}


class _MemNonces:
    def check_and_store(self, hotkey_ss58, nonce_ns):
        return True


class FakeMiner:
    """mode: ok | oracle | timeout | offline | big | garbage | undecryptable | wrong_round | slow"""

    def __init__(self, hotkey, mode="ok", suite=SUITE, oracle=None):
        self.hotkey = hotkey
        self.mode = mode
        self.suite = suite
        self.oracle = oracle  # () -> current RoundPlan (unit-test backdoor for a perfect miner)
        self.responses: list[bytes] = []
        self.probe_bodies: list[dict] = []

    async def handle(self, req: httpx.Request, events) -> httpx.Response:
        events.append(("miner", req.url.path, self.hotkey))
        # every request is btauth/1-signed by the validator hotkey and bound to this miner
        auth.verify_request(req.headers, req.content, "POST", req.url.path, self.hotkey,
                            _MemNonces())
        if self.mode == "offline":
            raise httpx.ConnectError("refused")
        if self.mode == "timeout":
            raise httpx.ReadTimeout("timeout")
        if self.mode == "slow":
            await asyncio.sleep(5)
        if req.url.path == "/probes":
            self.probe_bodies.append(json.loads(req.content))
            if self.mode == "big":
                return httpx.Response(200, content=b"[" + b" " * 70_000 + b"]")
            suite = self.suite(self.probe_bodies[-1]["round_id"]) if callable(self.suite) else self.suite
            return httpx.Response(200, json=suite.model_dump())
        self.responses.append(req.content)
        body = json.loads(req.content)
        if self.mode == "garbage":
            return httpx.Response(200, content=b"<html>not json")
        if self.mode == "undecryptable":
            return httpx.Response(200, json={"sealed": "ab" * 40})
        rid = body["round_id"] + (1 if self.mode == "wrong_round" else 0)
        labels = list(body["results"])
        if self.mode == "oracle":
            plan = self.oracle()
            p = {e.label: (0.95 if e.role == "plant" else 0.05) for e in plan.endpoints}
        else:
            p = {lb: 0.2 for lb in labels}
        return httpx.Response(200, json={"sealed": fake_seal(Verdicts(round_id=rid, p=p))})


@pytest.fixture
def wallet(tmp_path):
    w = bt.Wallet("val", "hk", path=str(tmp_path / "wallets"))
    w.create_new_coldkey(use_password=False, suppress=True, on_mnemonic=lambda _m: None)
    w.create_new_hotkey(use_password=False, suppress=True, on_mnemonic=lambda _m: None)
    return w


class Env:
    def __init__(self, tmp_path, wallet, miners, *, fail_slugs=(), credit_after=None,
                 kinds=None, extra_neurons=(), round_seconds=300, seed=3, blob_cap=1500,
                 call_cost=0.0001, round_cap=0.15, set_cap=0.02, fallback_per_1k=0.004,
                 registry=None, router_delay=0.0, health_timeout=20.0):
        self.events: list = []
        self.tmp = tmp_path
        tmp_path.mkdir(parents=True, exist_ok=True)
        self.wallet = wallet
        self.miners = {f"10.0.0.{i + 1}:8091": m for i, m in enumerate(miners)}
        neurons = [Neuron(0, "5Owner", "5OwnerCold", None, None, True, 0.0),
                   Neuron(1, wallet.hotkey.ss58_address, "c", "10.0.0.250", 8091, True, 50_000.0)]
        for i, m in enumerate(miners):
            neurons.append(Neuron(i + 2, m.hotkey, "c", f"10.0.0.{i + 1}", 8091, True, 3.0))
        neurons += list(extra_neurons)
        self.chain = FakeChain(wallet, neurons, self.events)
        self.router = FakeRouter(self.events, fail_slugs, credit_after, call_cost, registry,
                                 router_delay)
        self.blob = FakeBlob()
        self.beacon = FakeBeacon(lambda: self.validator.wall())
        self.offline = False  # our own connection is down: the uplink check gets no answer
        self.uplink_checks = 0
        kinds_path = tmp_path / "kinds.json"
        kinds_path.write_text(json.dumps(kinds or {}))
        self.settings = Settings(
            openrouter_api_key="sk-or-test", blob_rw_token=TOKEN, blob_base_url=BASE,
            network="ws://chain:9944", netuid=2, round_seconds=round_seconds,
            miner_kinds_path=str(kinds_path), min_validator_stake=1000,
            blob_max_writes_30d=blob_cap, round_spend_cap_usd=round_cap,
            set_spend_cap_usd=set_cap, fallback_price_per_1k_usd=fallback_per_1k,
            health_timeout_s=health_timeout, allow_private_axons=True,  # local-chain test miners
        )
        self.http = httpx.AsyncClient(transport=httpx.MockTransport(self.route))
        self.state_path = tmp_path / "state.json"
        self.seed = seed
        self.validator = self.new_validator()
        for m in miners:
            if m.mode == "oracle":
                m.oracle = lambda: self.validator.plan

    def add_miner(self, m: "FakeMiner") -> None:
        """Register one more axon-serving miner (a newly registered UID)."""
        i = len(self.miners)
        self.miners[f"10.0.{i // 200 + 1}.{i % 200 + 1}:8091"] = m
        self.chain.neurons.append(Neuron(len(self.chain.neurons) + 1, m.hotkey, "c",
                                         f"10.0.{i // 200 + 1}.{i % 200 + 1}", 8091, True, 3.0))

    def new_validator(self, network="ws://chain:9944", netuid=2, axon_allow=""):
        store = Store(TOKEN, network=network, netuid=netuid,
                      validator_ss58=self.wallet.hotkey.ss58_address, base_url=BASE,
                      http=self.http)
        settings = self.settings.model_copy(update={
            "network": network, "netuid": netuid, "axon_allow": axon_allow,
            "allow_private_axons": network.startswith("ws://")})
        return vmod.Validator(
            settings, self.chain, self.router, load_families(include_withheld=False),
            store, self.http, opener=self.opener, beacon=self.beacon,
            uplink=Uplink(("https://up.example",),
                          transport=httpx.MockTransport(self.uplink_answer)),
            state_path=self.state_path,
            rng=random.Random(self.seed), miner_timeout_s=0.5, probe_budget_s=5, margin_s=1,
            weights_retry_s=0, fail_pace_s=0,
        )

    def uplink_answer(self, req):
        self.uplink_checks += 1
        if self.offline:
            raise httpx.ConnectError("network is unreachable")
        return httpx.Response(200)

    async def opener(self, sealed_hex, signature):
        self.events.append(("open", sealed_hex))
        return await fake_opener(sealed_hex, signature)

    async def route(self, req: httpx.Request) -> httpx.Response:
        host = req.url.host
        if host.endswith(("vercel.com", "blob.vercel-storage.com")):
            if req.method == "PUT":
                self.events.append(("put", req.url.params["pathname"]))
            return self.blob.handler(req)
        miner = self.miners.get(f"{host}:{req.url.port}")
        if miner is None:
            raise httpx.ConnectError("no such host")
        return await miner.handle(req, self.events)


def hk(i):
    return Keypair.create_from_uri(f"//QsMiner{i}").ss58_address


async def test_round_order(tmp_path, wallet):
    env = Env(tmp_path, wallet, [FakeMiner(hk(1), "oracle"), FakeMiner(hk(2))])
    out = await env.validator.run_round()
    assert out.status == "revealed"
    kinds = [e[0] for e in env.events]
    first_commit = kinds.index("commit")
    assert "chat" in kinds and kinds.index("chat") > first_commit
    assert kinds.index("miner") > first_commit
    assert env.chain.commitment == plan_hash(env.validator.plan)
    # registry filtered to logprob-capable endpoints only
    assert all(c["slug"] != "nologprobs/fp8" for c in env.router.calls)
    # weights set after open, reveal stored after weights
    assert kinds.index("weights") > kinds.index("open")
    last_round_put = max(i for i, e in enumerate(env.events) if e == ("put", f"rounds/{out.round_id}.json"))
    assert last_round_put > kinds.index("weights")


async def test_unavailable_endpoint_round_completes(tmp_path, wallet):
    env = Env(tmp_path, wallet, [FakeMiner(hk(1), "oracle"), FakeMiner(hk(2))],
              fail_slugs={"together/fp8"})
    out = await env.validator.run_round()
    plan = env.validator.plan
    down = {e.label for e in plan.endpoints if e.provider_slug == "together/fp8" and e.family is None}
    assert down, "seed must put together/fp8 on a target or control"
    assert out.status == "revealed"
    assert down <= out.unavailable
    doc = env.blob.doc(f"rounds/{out.round_id}.json")
    assert set(doc["unavailable"]) == out.unavailable
    assert "together/fp8" not in doc["real_target_verdicts"]
    scored = [e for e in plan.endpoints if e.role != "target" and e.label not in out.unavailable]
    assert doc["headline"]["n_plants"] + doc["headline"]["n_controls"] == len(scored)
    assert out.scores[hk(1)] > 0
    # miners still received Unavailable entries for the down endpoint
    sent = json.loads(env.miners["10.0.0.1:8091"].responses[0])
    lb = next(iter(down))
    assert all(r == {"status": "unavailable"} for r in sent["results"][lb])


async def test_bad_miner_isolated(tmp_path, wallet):
    modes = ["oracle", "timeout", "offline", "big", "garbage", "undecryptable", "wrong_round",
             "slow"]
    miners = [FakeMiner(hk(i), m) for i, m in enumerate(modes)]
    env = Env(tmp_path, wallet, miners)
    out = await env.validator.run_round()
    assert out.status == "revealed"
    assert out.scores[hk(0)] > 0.5
    for i in range(1, len(modes)):
        assert out.scores[hk(i)] == 0.0, modes[i]
        assert out.verdicts[hk(i)] is None, modes[i]
    assert out.weights_set
    assert {uid for uid, w in env.chain.weights[0].items() if w > 0} == {2}


async def test_credit_exhausted_pauses(tmp_path, wallet):
    env = Env(tmp_path, wallet, [FakeMiner(hk(1))], credit_after=3)
    out = await env.validator.run_round()
    assert out.status == "paused_credit"
    assert env.chain.weights == []
    index = env.blob.doc("index.json")
    assert index["status"] == "paused_credit"
    assert index["rounds"][0]["status"] == "paused_credit"
    assert f"rounds/{out.round_id}.json" not in env.blob.docs  # written only at reveal
    assert not any(e[0] == "open" for e in env.events)

    env2 = Env(tmp_path / "b", wallet, [FakeMiner(hk(1))], credit_after=0, round_seconds=1)
    task = asyncio.create_task(env2.validator.run_forever())
    for _ in range(100):
        await asyncio.sleep(0.05)
        if env2.validator.paused:
            break
    assert env2.validator.paused
    await asyncio.sleep(2.5)  # > 2 round_seconds: no new round may start
    assert env2.router.registry_calls == 1
    assert not task.done()  # process stays alive in the paused state
    task.cancel()


async def test_responses_carry_no_provider_identity(tmp_path, wallet):
    env = Env(tmp_path, wallet, [FakeMiner(hk(1))])
    await env.validator.run_round()
    raw = env.miners["10.0.0.1:8091"].responses[0].decode()
    for p in REGISTRY:
        assert p.slug not in raw and p.name not in raw
    for word in ("latency", "timing", "header", "provider", "slug", "cost", "elapsed"):
        assert word not in raw.lower()
    body = json.loads(raw)
    assert set(body) == {"round_id", "reveal_round", "results"}
    assert len(body["results"]) == 20
    for results in body["results"].values():
        assert len(results) == len(SUITE.probes)
        for r in results:
            assert set(r) <= {"status", "text", "tokens", "logprobs"}


async def test_identical_probes_are_deduped_across_miners(tmp_path, wallet):
    env = Env(tmp_path, wallet, [FakeMiner(hk(1)), FakeMiner(hk(2)), FakeMiner(hk(3))])
    await env.validator.run_round()
    assert len(env.router.calls) == 20 * len(SUITE.probes)


async def test_repeated_probe_within_one_suite_runs_twice(tmp_path, wallet):
    p = Probe(id="x", messages=[{"role": "user", "content": "same"}], max_tokens=8)
    twice = ProbeSuite(probes=[p, p.model_copy(update={"id": "y"})])
    env = Env(tmp_path, wallet, [FakeMiner(hk(1), suite=twice), FakeMiner(hk(2), suite=twice)])
    await env.validator.run_round()
    assert len(env.router.calls) == 20 * 2


async def test_miner_set_is_every_axon_serving_neuron(tmp_path, wallet):
    """Stake does not decide: a heavily staked neuron with an axon is a miner; neurons without
    an axon (the subnet owner, idle hotkeys) and our own hotkey are not."""
    staked = Neuron(9, hk(9), "c", "10.0.0.99", 8091, True, 50_000.0)
    no_axon = Neuron(10, "5NoAxon", "c", "0.0.0.0", 0, True, 1.0)
    env = Env(tmp_path, wallet, [FakeMiner(hk(1), "oracle")],
              extra_neurons=[staked, no_axon], kinds={hk(1): "reference"})
    out = await env.validator.run_round()
    contacted = {e[2] for e in env.events if e[0] == "miner"}
    assert contacted == {hk(1)}  # hk(9) was tried too, but its host refuses connections
    assert set(out.scores) == {hk(1), hk(9)}
    assert out.scores[hk(9)] == 0.0
    assert wallet.hotkey.ss58_address not in out.scores and "5Owner" not in out.scores
    doc = env.blob.doc(f"rounds/{out.round_id}.json")
    kinds = {m["hotkey"]: (m["uid"], m["kind"]) for m in doc["miners"]}
    assert kinds == {hk(1): (2, "reference"), hk(9): (9, "external")}
    assert env.blob.doc("index.json")["incentive"] == {}  # read lagged, at the next round
    env.chain.head += 500
    await env.validator.run_round()
    index = env.blob.doc("index.json")
    assert index["incentive"] == {"reference": [{"round_id": out.round_id, "value": 0.1}],
                                  "external": [{"round_id": out.round_id, "value": 0.1}]}


async def test_sealed_hashes_published_before_opening(tmp_path, wallet):
    env = Env(tmp_path, wallet, [FakeMiner(hk(1)), FakeMiner(hk(2), "undecryptable")])
    out = await env.validator.run_round()
    rid = out.round_id
    first_open = next(i for i, e in enumerate(env.events) if e[0] == "open")
    index_puts = [i for i, e in enumerate(env.events) if e == ("put", "index.json")]
    round_puts = [i for i, e in enumerate(env.events) if e == ("put", f"rounds/{rid}.json")]
    # Ruling B: the sealed hashes go out in the seal-time index; the round doc only at reveal
    assert index_puts[0] < first_open < round_puts[0] and len(round_puts) == 1
    sealed_entry = env.blob.puts[0][1]["rounds"][0]
    assert sealed_entry["id"] == rid and sealed_entry["status"] == "sealed"
    opened = {e[1] for e in env.events if e[0] == "open"}
    assert set(sealed_entry["sealed_sha256"]) == {hk(1), hk(2)}
    assert set(sealed_entry["sealed_sha256"].values()) == {
        hashlib.sha256(bytes.fromhex(h)).hexdigest() for h in opened}
    doc = env.blob.doc(f"rounds/{rid}.json")
    assert doc["sealed_sha256"] == sealed_entry["sealed_sha256"]


async def test_reveal_round_future_and_bounded(tmp_path, wallet):
    env = Env(tmp_path, wallet, [FakeMiner(hk(1))])
    now = time.time()
    out = await env.validator.run_round()
    assert out.reveal_round >= timelock.round_at(now + 5 + 1) + 2
    assert out.reveal_round <= timelock.round_at(now + 30 * 60)
    assert env.miners["10.0.0.1:8091"].probe_bodies[0] == {
        "round_id": out.round_id, "reveal_round": out.reveal_round}


async def test_ema_persists_and_weights_rate_limit(tmp_path, wallet):
    env = Env(tmp_path, wallet, [FakeMiner(hk(1), "oracle"), FakeMiner(hk(2))])
    out1 = await env.validator.run_round()
    assert out1.weights_set
    s1 = out1.scores[hk(1)]
    assert out1.ema[hk(1)] == pytest.approx(0.3 * s1)
    env.chain.head += 50  # < 100 blocks: weights must be skipped, not crash
    env.validator = env.new_validator()  # restart: EMA and round id come from the state file
    out2 = await env.validator.run_round()
    assert out2.round_id == out1.round_id + 1
    assert out2.ema[hk(1)] == pytest.approx(0.3 * out2.scores[hk(1)] + 0.7 * out1.ema[hk(1)])
    assert not out2.weights_set and len(env.chain.weights) == 1
    env.chain.head += 200
    out3 = await env.validator.run_round()
    assert out3.weights_set and len(env.chain.weights) == 2


async def test_revealed_doc_carries_each_miners_ema_and_weight(tmp_path, wallet):
    """Task 14: the reveal publishes each hotkey's EMA after the round and its normalized weight
    this round (0 when weights were skipped), in the same PUT; pre-reveal writes never do."""
    env = Env(tmp_path, wallet, [FakeMiner(hk(1), "oracle"), FakeMiner(hk(2))])
    out1 = await env.validator.run_round()
    assert out1.weights_set
    doc = env.blob.doc(f"rounds/{out1.round_id}.json")
    by_hk = {m["hotkey"]: m for m in doc["miners"]}
    for h in (hk(1), hk(2)):
        m = by_hk[h]
        assert m["ema"] == pytest.approx(out1.ema[h], abs=1e-6)
        assert m["weight"] == pytest.approx(out1.weights.get(m["uid"], 0.0), abs=1e-6)
    assert by_hk[hk(1)]["weight"] > 0
    assert sum(m["weight"] for m in doc["miners"]) == pytest.approx(1.0, abs=1e-5)
    # independent of the wiring: each weight is its hotkey's EMA over the sum of the published EMAs
    # (to_weights normalizes the EMA over the registered hotkeys, which are the document's miners)
    ema_total = sum(out1.ema[m["hotkey"]] for m in doc["miners"])
    assert ema_total > 0
    for m in doc["miners"]:
        assert m["weight"] == pytest.approx(out1.ema[m["hotkey"]] / ema_total, abs=1e-5)
        assert m["weight"] == pytest.approx(m["ema"] / sum(x["ema"] for x in doc["miners"]), abs=1e-5)
    # weights skipped (rate limit): every weight is 0, the EMA still moves
    env.chain.head += 50
    out2 = await env.validator.run_round()
    assert not out2.weights_set
    doc2 = env.blob.doc(f"rounds/{out2.round_id}.json")
    assert [m["weight"] for m in doc2["miners"]] == [0.0] * len(doc2["miners"])
    assert {m["hotkey"]: m["ema"] for m in doc2["miners"]} == pytest.approx(
        {h: out2.ema[h] for h in (hk(1), hk(2))}, abs=1e-6)
    # only the round documents carry them: no index write (pre-reveal or not) ever does
    index_puts = [body for req, body in env.blob.puts if req.url.params["pathname"] == "index.json"]
    assert len(index_puts) == 4
    for body in index_puts:
        assert not re.search(r'"(ema|weight)"', json.dumps(body))


async def test_weights_skipped_when_all_zero_and_errors_never_crash(tmp_path, wallet):
    env = Env(tmp_path, wallet, [FakeMiner(hk(1), "garbage")])
    out = await env.validator.run_round()
    assert out.status == "revealed" and out.weights == {} and env.chain.weights == []
    # all-zero EMA: to_weights gives {} and the document publishes every weight as 0, never a share
    assert scoring.to_weights({hk(1): 0.0}, {hk(1): 1}) == {}
    zero_doc = env.blob.doc(f"rounds/{out.round_id}.json")
    assert [(m["ema"], m["weight"]) for m in zero_doc["miners"]] == [(0.0, 0.0)] * len(zero_doc["miners"])
    # no verdict opened: headline null and no_valid_verdicts, never "caught 0%" (M6)
    assert out.headline is None
    doc = env.blob.doc(f"rounds/{out.round_id}.json")
    assert doc["headline"] is None and doc["no_valid_verdicts"] is True
    entry = env.blob.doc("index.json")["rounds"][0]
    assert entry["headline"] is None and entry["no_valid_verdicts"] is True
    env2 = Env(tmp_path / "b", wallet, [FakeMiner(hk(1), "oracle")])
    env2.chain.weights_error = RuntimeError("chain says no")
    out2 = await env2.validator.run_round()
    assert out2.status == "revealed" and not out2.weights_set
    assert env2.blob.doc(f"rounds/{out2.round_id}.json")["status"] == "revealed"


async def test_signed_buyer_list_written(tmp_path, wallet):
    env = Env(tmp_path, wallet, [FakeMiner(hk(1), "oracle")])
    out = await env.validator.run_round()
    signed = env.blob.doc("verdicts/latest.json")
    payload = json.loads(signed["payload_json"])
    assert payload["round_id"] == out.round_id
    targets = {e.provider_slug for e in env.validator.plan.endpoints if e.role == "target"}
    assert {v["provider_slug"] for v in payload["verdicts"]} == targets
    assert signed["validator_ss58"] == wallet.hotkey.ss58_address


def blob_puts(env):
    return [r.url.params["pathname"] for r, _ in env.blob.puts]


async def test_a_round_makes_at_most_four_puts(tmp_path, wallet):
    env = Env(tmp_path, wallet, [FakeMiner(hk(1), "oracle"), FakeMiner(hk(2))])
    out = await env.validator.run_round()
    rid = out.round_id
    assert blob_puts(env) == ["index.json", f"rounds/{rid}.json", "index.json",
                              "verdicts/latest.json"]
    env2 = Env(tmp_path / "credit", wallet, [FakeMiner(hk(1))], credit_after=2)
    await env2.validator.run_round()
    assert len(blob_puts(env2)) <= 4


async def test_blob_cap_skips_writes_and_round_completes(tmp_path, wallet, caplog):
    env = Env(tmp_path, wallet, [FakeMiner(hk(1), "oracle")], blob_cap=2)
    out = await env.validator.run_round()
    assert out.status == "revealed" and out.weights_set
    assert blob_puts(env) == ["index.json", "rounds/1.json"]  # reveal index + verdicts skipped
    assert "BLOB WRITE BUDGET EXHAUSTED" in caplog.text
    assert any(r.levelname == "ERROR" for r in caplog.records)
    out2 = await env.validator.run_round()  # the loop keeps running with zero budget left
    assert out2.status == "revealed" and len(env.blob.puts) == 2


async def test_blob_write_counter_survives_restart(tmp_path, wallet):
    env = Env(tmp_path, wallet, [FakeMiner(hk(1), "oracle")])
    await env.validator.run_round()
    assert env.validator.budget.used() == 4
    saved = json.loads(env.state_path.read_text())
    assert len(saved["blob_writes"]) == 4
    saved["blob_writes"].append(time.time() - 31 * 86400)  # aged out of the window
    env.state_path.write_text(json.dumps(saved))
    env.validator = env.new_validator()
    assert env.validator.budget.used() == 4
    env.chain.head += 500
    await env.validator.run_round()
    assert env.validator.budget.used() == 8


async def test_moving_to_another_chain_keeps_the_old_rounds_incentive(tmp_path, wallet):
    """Task 16: the first testnet round continues the public round ids, but the chain incentive
    it reads lagged belongs to the new subnet, so it is not recorded for the last local round."""
    env = Env(tmp_path, wallet, [FakeMiner(hk(1), "oracle")], kinds={hk(1): "reference"})
    r1 = await env.validator.run_round()
    env.chain.head += 500
    r2 = await env.validator.run_round()
    local = env.blob.doc("index.json")["incentive"]
    assert local == {"reference": [{"round_id": r1.round_id, "value": 0.1}]}
    env.validator = env.new_validator(network="test", netuid=781, axon_allow="10.0.0.1:8091")
    env.chain.head += 500
    r3 = await env.validator.run_round()
    index = env.blob.doc("index.json")
    assert r3.round_id == r2.round_id + 1 and index["network"] == "test"
    assert index["incentive"] == local  # round r2 (local) not overwritten by testnet incentive
    env.chain.head += 500
    await env.validator.run_round()
    assert env.blob.doc("index.json")["incentive"]["reference"][-1] == {
        "round_id": r3.round_id, "value": 0.1}


async def test_public_network_dials_only_public_or_allowlisted_axons(tmp_path, wallet, caplog):
    """SSRF (review of 65ba8a6): on testnet anyone can register a hotkey and publish a private or
    loopback axon. The validator never dials it; QS_AXON_ALLOW admits our own demo miners."""
    env = Env(tmp_path, wallet, [FakeMiner(hk(1)), FakeMiner(hk(2))],
              extra_neurons=[Neuron(9, hk(9), "c", "127.0.0.1", 8091, True, 3.0),
                             Neuron(10, hk(10), "c", "169.254.169.254", 80, True, 3.0)])
    env.validator = env.new_validator(network="test", netuid=781, axon_allow="10.0.0.1:8091")
    caplog.set_level("INFO")
    out = await env.validator.run_round()
    contacted = {e[2] for e in env.events if e[0] == "miner"}
    assert contacted == {hk(1)}  # 10.0.0.2 (not allowlisted), loopback and metadata never dialled
    assert set(out.scores) == {hk(1)}
    skipped = [r.getMessage() for r in caplog.records if "non-public axon" in r.getMessage()]
    assert len(skipped) == 1 and "3 miners" in skipped[0]
    assert "127.0.0.1" not in skipped[0] and "169.254" not in skipped[0]


async def test_post_miner_refuses_a_disallowed_address_without_sending(tmp_path, wallet):
    env = Env(tmp_path, wallet, [FakeMiner(hk(1))])
    env.validator = env.new_validator(network="test", netuid=781)
    sent = []
    env.validator.http = httpx.AsyncClient(transport=httpx.MockTransport(
        lambda r: sent.append(r) or httpx.Response(200, json={})))
    with pytest.raises(vmod.MinerError, match="not allowed"):
        await env.validator._post_miner(Neuron(2, hk(1), "c", "10.0.0.1", 8091, True, 3.0),
                                        "/probes", b"{}")
    assert sent == []


async def test_post_miner_dials_the_normalized_address_and_never_follows_redirects(tmp_path,
                                                                                    wallet):
    """L-3/L-4: the URL is built from the address the policy checked (IPv4-mapped IPv6 unwrapped),
    and a 3xx from a public miner is an error, never followed inward."""
    env = Env(tmp_path, wallet, [FakeMiner(hk(1))])
    env.validator = env.new_validator(network="test", netuid=781)
    seen = []

    def handler(req):
        seen.append(str(req.url))
        return httpx.Response(307, headers={"location": "http://169.254.169.254/latest/"})

    env.validator.http = httpx.AsyncClient(transport=httpx.MockTransport(handler),
                                           follow_redirects=True)
    with pytest.raises(vmod.MinerError, match="HTTP 307"):
        await env.validator._post_miner(Neuron(2, hk(1), "c", "::ffff:8.8.8.8", 8091, True, 3.0),
                                        "/probes", b"{}")
    assert seen == ["http://8.8.8.8:8091/probes"]


async def verify(env, rid, **kw):
    kw.setdefault("wait_s", 0)
    return await cli.verify_round(rid, base_url=BASE, chain=env.chain, http=env.http, **kw)


async def test_verify_latest_round_matches_current_commitment(tmp_path, wallet, capsys):
    env = Env(tmp_path, wallet, [FakeMiner(hk(1), "oracle")])
    out = await env.validator.run_round()
    env.chain.pruned.add(env.chain.head)  # the latest round needs no historical state
    assert await verify(env, out.round_id) == 0
    assert capsys.readouterr().out.strip().endswith("MATCH")


async def test_verify_tampered_plan_mismatches(tmp_path, wallet, capsys):
    env = Env(tmp_path, wallet, [FakeMiner(hk(1), "oracle")])
    out = await env.validator.run_round()
    path = f"rounds/{out.round_id}.json"
    doc = env.blob.doc(path)
    ep = doc["plan"]["endpoints"][0]
    ep["role"] = "plant" if ep["role"] == "control" else "control"
    env.blob.docs[path] = json.dumps(doc).encode()
    assert await verify(env, out.round_id) == 1
    assert capsys.readouterr().out.strip().endswith("MISMATCH")


async def test_verify_older_round_uses_state_at_commit_block_or_is_unverifiable(
        tmp_path, wallet, capsys):
    env = Env(tmp_path, wallet, [FakeMiner(hk(1), "oracle")])
    first = await env.validator.run_round()
    first_block = env.chain.head
    env.chain.head += 500
    await env.validator.run_round()
    assert await verify(env, first.round_id) == 0  # state at its commit block still there
    assert capsys.readouterr().out.strip().endswith("MATCH")
    env.chain.pruned.add(first_block)
    assert await verify(env, first.round_id) == 2
    out = capsys.readouterr().out
    assert "UNVERIFIABLE (chain state pruned; verify the latest round)" in out
    assert "MISMATCH" not in out


async def test_verify_latest_replaced_by_newer_commit_is_never_mismatch(tmp_path, wallet, capsys):
    env = Env(tmp_path, wallet, [FakeMiner(hk(1), "oracle")])
    out = await env.validator.run_round()
    env.chain.pruned.add(env.chain.head)
    env.chain.head += 500
    await env.chain.commit_plan_hash(2, "ff" * 32)  # next round committed, not revealed yet
    assert await verify(env, out.round_id) == 2
    assert "MISMATCH" not in capsys.readouterr().out


async def test_verify_waits_for_reveal_then_gives_up(tmp_path, wallet, capsys):
    env = Env(tmp_path, wallet, [FakeMiner(hk(1), "oracle")])
    out = await env.validator.run_round()
    path = f"rounds/{out.round_id}.json"
    revealed = env.blob.docs[path]
    sealed = {**json.loads(revealed), "status": "sealed"}
    del sealed["plan"]
    env.blob.docs[path] = json.dumps(sealed).encode()

    async def reveal_later():
        await asyncio.sleep(0.3)  # the CDN serves the fresh copy a little later
        env.blob.docs[path] = revealed

    task = asyncio.create_task(reveal_later())
    assert await verify(env, out.round_id, wait_s=3, poll_s=0.1) == 0
    await task
    capsys.readouterr()
    env.blob.docs[path] = json.dumps(sealed).encode()
    assert await verify(env, out.round_id, wait_s=0.3, poll_s=0.1) == 2
    assert "not revealed yet" in capsys.readouterr().out


async def test_verify_cli_refuses_unrevealed(tmp_path, wallet, capsys):
    env = Env(tmp_path, wallet, [FakeMiner(hk(1))], credit_after=0)
    out = await env.validator.run_round()
    assert await verify(env, out.round_id) == 2
    assert "not revealed" in capsys.readouterr().out


async def test_stale_drand_weights_commit_is_retried(tmp_path, wallet):
    env = Env(tmp_path, wallet, [FakeMiner(hk(1), "oracle")])
    env.chain.stale_drand_errors = 2
    out = await env.validator.run_round()
    assert out.weights_set and len(env.chain.weights) == 1
    env2 = Env(tmp_path / "b", wallet, [FakeMiner(hk(1), "oracle")])
    env2.chain.stale_drand_errors = 5
    out2 = await env2.validator.run_round()
    assert out2.status == "revealed" and not out2.weights_set


# ---- fix round 1 ----------------------------------------------------------------------------

async def test_failed_round_entry_is_failed_and_published_by_next_round(tmp_path, wallet):
    """I1: an error after the commit leaves no fake "sealed" entry behind."""
    env = Env(tmp_path, wallet, [FakeMiner(hk(1), "oracle")])
    env.chain.miners_error = RuntimeError("metagraph read failed")
    with pytest.raises(RuntimeError, match="metagraph"):
        await env.validator.run_round()
    assert env.blob.puts == []  # marking it failed costs no write
    env.chain.miners_error = None
    env.chain.head += 500
    out = await env.validator.run_round()
    assert out.round_id == 2
    rounds = env.blob.doc("index.json")["rounds"]
    assert [(r["id"], r["status"]) for r in rounds] == [(2, "revealed"), (1, "failed")]


async def test_failed_reveal_write_marks_round_failed(tmp_path, wallet):
    """I1: "revealed" only after the round document PUT succeeded."""
    env = Env(tmp_path, wallet, [FakeMiner(hk(1), "oracle")])
    orig = env.blob.handler

    def refuse_reveal(req):  # rounds/1.json is written only at the reveal
        if req.method == "PUT" and req.url.params["pathname"] == "rounds/1.json":
            return httpx.Response(403, json={"error": {"code": "forbidden"}})
        return orig(req)

    env.blob.handler = refuse_reveal
    out = await env.validator.run_round()  # Blob failures are logged; the round still scores
    assert out.weights_set
    assert blob_puts(env) == ["index.json"]  # seal-time only: no index advertising a reveal
    env.blob.handler = orig
    env.chain.head += 500
    await env.validator.run_round()
    rounds = env.blob.doc("index.json")["rounds"]
    assert [(r["id"], r["status"]) for r in rounds] == [(2, "revealed"), (1, "failed")]


def test_keepalive_interval_from_hyperparameters():
    hp = {"weights_rate_limit": 100, "activity_cutoff_factor": 50000, "tempo": 10}
    assert vmod.activity_cutoff(hp) == 500 and vmod.keepalive_interval(hp) == 250
    assert vmod.keepalive_interval({**hp, "activity_cutoff_factor": 13889}) == 105  # cutoff 138
    assert vmod.keepalive_interval({"weights_rate_limit": 100, "activity_cutoff": 5000}) == 2500
    assert vmod.keepalive_interval({}) == 105


async def test_keepalive_resubmits_ema_weights_every_interval(tmp_path, wallet):
    """I2a: between rounds the current EMA weights are re-submitted every interval blocks, with
    no Blob writes and no provider calls."""
    env = Env(tmp_path, wallet, [FakeMiner(hk(1), "oracle"), FakeMiner(hk(2))])
    out = await env.validator.run_round()
    assert out.weights_set and env.validator.state.last_weights_block == 1000
    puts, calls = len(env.blob.puts), len(env.router.calls)
    v = env.validator
    env.chain.head = 1249
    assert not await v.keep_alive(250)
    env.chain.head = 1250
    assert await v.keep_alive(250)
    assert env.chain.weights[-1] == out.weights and v.state.last_weights_block == 1250
    env.chain.head = 1400
    assert not await v.keep_alive(250)
    env.chain.head = 1500
    assert await v.keep_alive(250)
    assert len(env.chain.weights) == 3
    assert (len(env.blob.puts), len(env.router.calls)) == (puts, calls)
    saved = json.loads(env.state_path.read_text())
    assert saved["last_weights_block"] == 1500  # survives a restart


async def test_keepalive_skips_zero_weights_and_never_raises(tmp_path, wallet):
    env = Env(tmp_path, wallet, [FakeMiner(hk(1), "oracle")])
    v = env.validator
    now = [0.0]
    v.clock = lambda: now[0]
    assert not await v.keep_alive(250) and env.chain.weights == []  # no EMA yet: {} -> skip
    v.state.ema = {hk(1): 0.4}
    env.chain.weights_error = RuntimeError("chain says no")
    assert not await v.keep_alive(250)
    env.chain.weights_error = None
    env.chain.block_error = RuntimeError("node down")
    assert not await v.keep_alive(250)
    env.chain.block_error = None
    now[0] += 12  # past the first retry delay after the failed set
    env.chain.miners_error = RuntimeError("metagraph down")
    assert not await v.keep_alive(250)
    env.chain.miners_error = None
    assert await v.keep_alive(250)
    assert env.chain.weights == [{2: 1.0}]
    env.chain.hp = RuntimeError("no hyperparameters")
    assert await v._keepalive_interval() == 105  # falls back to the rate limit + 5


async def test_keepalive_backs_off_exponentially_when_set_weights_keeps_failing(tmp_path, wallet):
    """Task 10 minor: a keep-alive whose set_weights keeps failing is retried after 12 s, 24 s,
    48 s, ... (doubling from the poll), never more often, and never less often than once per
    keep-alive interval; a success resets the backoff."""
    env = Env(tmp_path, wallet, [FakeMiner(hk(1), "oracle")])
    v = env.validator
    now = [0.0]
    v.clock = lambda: now[0]
    v.state.ema = {hk(1): 0.4}
    attempts = []
    real_set = env.chain.set_weights

    async def counting(netuid, weights):
        attempts.append(env.chain.head)
        return await real_set(netuid, weights)

    env.chain.set_weights = counting
    env.chain.weights_error = RuntimeError("chain says no")

    async def poll(t, blocks=1):
        now[0] = t
        env.chain.head += blocks
        return await v.keep_alive(250)

    assert not await poll(0)
    assert len(attempts) == 1
    for t in (5, 11.9):  # within 12 s of the first failure: no attempt
        assert not await poll(t)
    assert len(attempts) == 1
    assert not await poll(12)  # retry 1
    assert len(attempts) == 2
    assert not await poll(35)  # next delay is 24 s (from t=12): not yet
    assert len(attempts) == 2
    assert not await poll(36)
    assert len(attempts) == 3
    for t in (40, 60, 83):  # delay now 48 s: retry at t=84
        assert not await poll(t)
    assert len(attempts) == 3
    assert not await poll(84)
    assert len(attempts) == 4
    # capped at the keep-alive interval: after many failures the time delay is long, but a
    # full interval of blocks since the last failed attempt always allows another try
    for _ in range(6):
        now[0] += 10_000
        env.chain.head += 250
        await v.keep_alive(250)
    n = len(attempts)
    now[0] += 1  # far inside the (huge) time backoff ...
    assert not await poll(now[0], blocks=249)
    assert len(attempts) == n
    assert not await poll(now[0] + 1, blocks=1)  # ... but 250 blocks since the last try
    assert len(attempts) == n + 1
    # success resets: the next failure starts again at 12 s
    env.chain.weights_error = None
    env.chain.head += 250
    assert await v.keep_alive(250)
    env.chain.weights_error = RuntimeError("chain says no")
    t0 = now[0]
    assert not await poll(t0 + 1, blocks=250)
    k = len(attempts)
    assert not await poll(t0 + 12, blocks=1)
    assert len(attempts) == k
    assert not await poll(t0 + 13, blocks=1)
    assert len(attempts) == k + 1


async def test_between_rounds_keeps_weights_alive(tmp_path, wallet):
    env = Env(tmp_path, wallet, [FakeMiner(hk(1), "oracle")])
    v = env.validator
    v.keepalive_poll_s = 0.02
    v.state.ema = {hk(1): 0.4}
    v.state.last_weights_block = env.chain.head
    env.chain.block_step = 60  # 4 polls per 250-block interval
    await v.between_rounds(time.monotonic() + 0.5)
    assert len(env.chain.weights) >= 3
    assert env.blob.puts == [] and env.router.calls == []


async def test_pre_reveal_writes_never_carry_plan_secrets(tmp_path, wallet):
    """M1 (moved to the seal-time index write by ruling B): every write before the reveal, in
    full rounds, carries no provider slug or name, role, family or params. The second round's
    seal-time index also holds round 1's revealed entry."""
    env = Env(tmp_path, wallet, [FakeMiner(hk(1), "oracle"), FakeMiner(hk(2)),
                                 FakeMiner(hk(3), "undecryptable")])
    forbidden = {p.slug for p in REGISTRY} | {p.name for p in REGISTRY}
    forbidden |= {"target", "control", "plant", "params", "family", "role", "provider"}
    forbidden |= {f.name for f in load_families(include_withheld=True)}
    for n in (1, 2):
        before = len(env.events)
        puts_before = len(env.blob.puts)
        out = await env.validator.run_round()
        assert out.status == "revealed"
        events = env.events[before:]
        first_open = next(i for i, e in enumerate(events) if e[0] == "open")
        pre = [e for i, e in enumerate(events) if e[0] == "put" and i < first_open]
        assert pre == [("put", "index.json")]
        body = env.blob.puts[puts_before][1]
        text = json.dumps(body)
        for word in forbidden:
            pattern = rf"(?<![A-Za-z0-9_]){re.escape(word)}(?![A-Za-z0-9_])"
            assert not re.search(pattern, text), f"{word!r} leaked into a pre-reveal write"
        entry = body["rounds"][0]
        assert entry["id"] == out.round_id and entry["status"] == "sealed"
        assert len(entry["sealed_sha256"]) == 3
        env.chain.head += 500


async def test_verify_requires_the_documents_commit_block(tmp_path, wallet, capsys):
    """M2: an equal hash committed at another block is not a MATCH by itself."""
    env = Env(tmp_path, wallet, [FakeMiner(hk(1), "oracle")])
    out = await env.validator.run_round()
    block = env.chain.head
    digest = env.chain.commitment
    env.chain.head += 500
    await env.chain.commit_plan_hash(2, digest)  # same hash, re-committed later
    env.chain.pruned.add(block)
    assert await verify(env, out.round_id) == 2
    text = capsys.readouterr().out
    assert "UNVERIFIABLE" in text and "\nMATCH" not in text
    env.chain.pruned.clear()
    assert await verify(env, out.round_id) == 0
    assert "(state at block" in capsys.readouterr().out
    # same block, different hash: MISMATCH from the current commitment
    env2 = Env(tmp_path / "b", wallet, [FakeMiner(hk(1), "oracle")])
    out2 = await env2.validator.run_round()
    env2.chain.history[env2.chain.head] = "ee" * 32
    assert await verify(env2, out2.round_id) == 1
    assert capsys.readouterr().out.strip().endswith("MISMATCH")


async def test_verify_validator_flag(tmp_path, wallet, capsys):
    """M3: --validator must equal the document's validator_ss58; the hotkey is always shown."""
    env = Env(tmp_path, wallet, [FakeMiner(hk(1), "oracle")])
    out = await env.validator.run_round()
    me = wallet.hotkey.ss58_address
    assert await verify(env, out.round_id, validator=me) == 0
    assert f"validator  {me}" in capsys.readouterr().out
    assert await verify(env, out.round_id, validator=hk(7)) == 1
    text = capsys.readouterr().out
    assert f"validator  {me}" in text and text.strip().endswith("MISMATCH")
    assert await verify(env, out.round_id) == 0
    assert f"validator  {me}" in capsys.readouterr().out


async def test_verify_malformed_or_oversized_document_exits_2(tmp_path, wallet, capsys,
                                                             monkeypatch):
    """M8: no KeyError traceback; the size cap is enforced."""
    env = Env(tmp_path, wallet, [FakeMiner(hk(1), "oracle")])
    out = await env.validator.run_round()
    path = f"rounds/{out.round_id}.json"
    good = env.blob.docs[path]
    for broken in ({"netuid": None}, {"validator_ss58": None}, {"plan": "x"},
                   {"plan_commit_block": "12"}):
        env.blob.docs[path] = json.dumps({**json.loads(good), **broken}).encode()
        assert await verify(env, out.round_id) == 2
        assert "malformed round document" in capsys.readouterr().out
    env.blob.docs[path] = good
    monkeypatch.setattr(cli, "MAX_DOC_BYTES", 1000)
    assert await verify(env, out.round_id) == 2
    assert "larger than 1000 bytes" in capsys.readouterr().out


async def test_index_registered_hotkeys_are_the_metagraph_at_seal_and_at_reveal(tmp_path, wallet):
    """Task 15: the web API admits registered hotkeys from index.json; the validator writes the
    metagraph hotkeys at seal and refreshes them at reveal (no extra PUT)."""
    env = Env(tmp_path, wallet, [FakeMiner(hk(1), "oracle"), FakeMiner(hk(2))])
    first = list(env.chain.neurons)
    late = Neuron(9, hk(9), "c", None, None, False, 0.0)
    calls = 0
    real_miners = env.chain.miners

    async def miners(netuid):
        nonlocal calls
        calls += 1
        return first if calls == 1 else [*first, late]

    env.chain.miners = miners
    out = await env.validator.run_round()
    assert out.status == "revealed"
    assert blob_puts(env) == ["index.json", f"rounds/{out.round_id}.json", "index.json",
                              "verdicts/latest.json"]
    sealed_index = env.blob.puts[0][1]
    assert sealed_index["registered_hotkeys"] == sorted(n.hotkey for n in first)
    assert env.blob.doc("index.json")["registered_hotkeys"] == sorted(
        [n.hotkey for n in first] + [late.hotkey])
    env.chain.miners = real_miners


async def test_metagraph_refresh_failure_at_reveal_keeps_the_seal_time_list(tmp_path, wallet):
    env = Env(tmp_path, wallet, [FakeMiner(hk(1), "oracle")])
    calls = 0

    async def miners(netuid):
        nonlocal calls
        calls += 1
        if calls > 1:
            raise RuntimeError("metagraph read failed")
        return env.chain.neurons

    env.chain.miners = miners
    out = await env.validator.run_round()
    assert out.status == "revealed"
    assert env.blob.doc("index.json")["registered_hotkeys"] == sorted(
        n.hotkey for n in env.chain.neurons)


# ---- spend cap: fixed budget per probe set, whole probes reserved at a uniform worst case ----
# (security review L-1; fix round 1: C1 label oracle, fail-open refund, set fairness)

COSTLY = ProbeSuite(probes=[
    Probe(id=f"c{i}", messages=[{"role": "user", "content": f"costly-{i}"}], max_tokens=9 + i)
    for i in range(4)])  # max_tokens tells the calls apart (truncate_context may cut content)
# Listed prices from $0 to the snapshot's $0.99/M prompt and $3.2/M completion: reservations must
# not depend on them (C1).
PRICED = [dataclasses.replace(p, price_in=pin, price_out=pout) for p, (pin, pout) in zip(
    REGISTRY, [(9.9e-7, 3.2e-6), (2e-7, 1.5e-6), (0.0, 0.0), (3.5e-8, 1.05e-6), (4.5e-7, 2e-6),
               (1e-7, 1e-6), (1e-7, 1e-6)], strict=True)]


def costly_pricing(max_tokens):
    """$0.0004 for a COSTLY call (max_tokens 9-12), $0.0001 for anything else: both below the
    uniform reservation (> $0.00045 per COSTLY call at the $4/M fallback)."""
    return 0.0004 if max_tokens >= 9 else 0.0001


def calls_with(router, max_tokens):
    return [c for c in router.calls if c["max_tokens"] in max_tokens]


def sent_results(env, miner_no):
    return json.loads(env.miners[f"10.0.0.{miner_no}:8091"].responses[0])["results"]


def probe_statuses(results: dict) -> list[set[str]]:
    """Per probe index, the set of statuses across all 20 labels."""
    n = len(next(iter(results.values())))
    return [{rs[j]["status"] for rs in results.values()} for j in range(n)]


def spend_env(tmp_path, wallet, miners, **kw):
    kw = {"call_cost": costly_pricing, "registry": PRICED, **kw}
    return Env(tmp_path, wallet, miners, **kw)


def test_worst_case_usd():
    msgs = [{"role": "system", "content": "sé"}, {"role": "user", "content": "hello"}]
    bound = (3 + 8) + (5 + 8) + 8  # UTF-8 bytes + 8 per message + 8
    assert vmod.prompt_token_bound(msgs) == bound
    assert vmod.worst_case_usd(msgs, 10, 1e-6, 2e-6) == pytest.approx(10 * 2e-6 + bound * 1e-6)
    assert vmod.worst_case_usd(msgs, 10, 1e-6, 2e-6, overhead_tokens=50) == pytest.approx(
        10 * 2e-6 + (bound + 50) * 1e-6)


def test_uniform_prices_are_the_top_listed_or_the_fallback():
    assert vmod.uniform_prices(PRICED, 4e-6) == (4e-6, 4e-6)  # fallback above every listing
    assert vmod.uniform_prices(PRICED, 1e-7) == (9.9e-7, 3.2e-6)  # top listing above fallback
    assert vmod.uniform_prices([], 4e-6) == (4e-6, 4e-6)


def test_family_overhead_bounds_every_family():
    """The uniform reservation covers whatever a family does to the miner's messages."""
    import quantsnare.mutations as mut

    fams = load_families(include_withheld=True)
    overhead = vmod.max_family_overhead(fams)
    assert overhead == mut.SystemPrompt.max_overhead_tokens > 0
    bare = [{"role": "user", "content": "x" * 50}]
    sysd = [{"role": "system", "content": "be brief"}, *bare]
    for hidden in mut.SYSTEM_PROMPTS:
        for msgs in (bare, sysd):
            out = [dict(m) for m in msgs]
            if out[0]["role"] == "system":
                out[0]["content"] = f"{hidden}\n\n{out[0]['content']}"
            else:
                out.insert(0, {"role": "system", "content": hidden})
            assert vmod.prompt_token_bound(out) <= vmod.prompt_token_bound(msgs) + overhead


async def test_one_set_never_overshoots_its_budget(tmp_path, wallet):
    """6 calls in flight at once: whole-probe reservations keep the set under $0.02."""
    env = spend_env(tmp_path, wallet, [FakeMiner(hk(1), suite=COSTLY)], router_delay=0.01)
    out = await env.validator.run_round()
    spent = sum(costly_pricing(c["max_tokens"]) for c in env.router.calls)
    assert 0 < spent <= 0.02 + 1e-12
    assert out.cost_usd == pytest.approx(spent)
    assert out.spend["sets_refused_calls"] == 1
    assert out.unavailable == set()


async def test_expensive_set_does_not_affect_other_sets(tmp_path, wallet):
    env = spend_env(tmp_path, wallet, [FakeMiner(hk(1), "oracle"), FakeMiner(hk(2), suite=COSTLY)])
    out = await env.validator.run_round()
    # the honest set's probes (alpha, beta) all ran, on every endpoint
    assert len(calls_with(env.router, {8})) == 40
    assert all(r["status"] == "ok" for rs in sent_results(env, 1).values() for r in rs)
    # the expensive set: its first two probes ran on all 20 endpoints, the last two on none
    assert sorted(c["max_tokens"] for c in calls_with(env.router, {9, 10, 11, 12})) == (
        [9] * 20 + [10] * 20)
    assert probe_statuses(sent_results(env, 2)) == [{"ok"}, {"ok"}, {"unavailable"},
                                                   {"unavailable"}]
    assert out.unavailable == set()
    assert out.spend == {"per_set_cap": 0.02, "round_cap": 0.15, "sets_total": 2,
                         "sets_probed": 2, "sets_refused_calls": 1}
    doc = env.blob.doc(f"rounds/{out.round_id}.json")
    assert doc["unavailable"] == [] and doc["spend"] == out.spend
    assert doc["headline"]["n_plants"] + doc["headline"]["n_controls"] == 15
    assert out.scores[hk(1)] > 0.5


@pytest.mark.parametrize("seed", range(6))
async def test_refusals_are_whole_probes_whatever_the_role(tmp_path, wallet, seed):
    """C1: listed prices from $0 to $3.2/M, sibling-model plants (fallback price), system-prompt
    and truncation plants: refusals still fall only on whole probes, so no refusal pattern
    varies by label."""
    suite = ProbeSuite(probes=[
        Probe(id=f"p{i}", messages=[{"role": "user", "content": "q" * (40 + 60 * i)}],
              max_tokens=16 + 8 * i) for i in range(6)])
    env = spend_env(tmp_path, wallet, [FakeMiner(hk(1), suite=suite)], seed=seed,
                    call_cost=lambda mt: 0.0001, set_cap=0.02)
    out = await env.validator.run_round()
    families = {e.family for e in env.validator.plan.endpoints if e.role == "plant"}
    assert families & {"sibling_swap", "sibling_dilution", "system_prompt", "truncate_context"}
    statuses = probe_statuses(sent_results(env, 1))
    assert all(s in ({"ok"}, {"unavailable"}) for s in statuses), statuses
    admitted = [s == {"ok"} for s in statuses]
    assert any(admitted) and not all(admitted)
    assert len(env.router.calls) == 20 * sum(admitted)
    assert out.unavailable == set()


async def test_post_send_failure_keeps_its_reservation(tmp_path, wallet):
    """A timeout (any failure after sending) settles at the reservation: OpenRouter may still
    bill it. All 20 calls of the first COSTLY probe time out; the budget then admits one more
    probe, not all four."""
    env = spend_env(tmp_path, wallet, [FakeMiner(hk(1), suite=COSTLY)],
                    fail_slugs={p.slug for p in REGISTRY})
    out = await env.validator.run_round()
    assert sorted(c["max_tokens"] for c in env.router.calls) == [9] * 20 + [10] * 20
    assert out.spend["sets_refused_calls"] == 1
    assert out.cost_usd > 0  # failed calls are counted at their reservation


async def test_pre_send_error_refunds_its_reservation(tmp_path, wallet):
    env = spend_env(tmp_path, wallet, [FakeMiner(hk(1), suite=COSTLY)])
    env.router.presend_error = True  # body validation fails before anything is sent
    out = await env.validator.run_round()
    assert len(env.router.calls) == 20 * len(COSTLY.probes)  # every probe was admitted
    assert out.spend["sets_refused_calls"] == 0 and out.cost_usd == 0


async def test_round_held_total_is_a_hard_limit(tmp_path, wallet):
    """Called directly with more sets than the round cap allows: the round-level held total
    refuses probes past QS_ROUND_SPEND_CAP_USD even though each set has budget left."""
    env = spend_env(tmp_path, wallet, [], set_cap=0.02, round_cap=0.02)
    v = env.validator
    plan = make_plan(1, PRICED, random.Random(1), v.families)
    suites = [ProbeSuite(probes=[Probe(id="a", messages=[{"role": "user", "content": f"s{i}"}],
                                       max_tokens=12)]) for i in range(4)]
    keys = [vmod.probe_keys(s) for s in suites]
    unique = {k[0]: ([m.model_dump() for m in s.probes[0].messages], 12)
              for k, s in zip(keys, suites, strict=True)}
    _results, cost, refused, refused_sets, _out, _mix = await v._run_probes(plan, PRICED, unique, keys)
    assert cost <= 0.02 + 1e-12
    assert refused_sets >= 1 and refused


async def test_dilution_probes_exactly_max_sets_and_excludes_the_rest(tmp_path, wallet):
    """6 distinct suites, round cap $0.06 / set cap $0.02 -> 3 sets probed. The others are not
    scored this round: no score, EMA untouched (not decayed), no /responses."""
    suites = [ProbeSuite(probes=[Probe(id="x", messages=[{"role": "user", "content": f"m{i}"}],
                                       max_tokens=20 + i)]) for i in range(6)]
    miners = [FakeMiner(hk(i), suite=s) for i, s in enumerate(suites)]
    env = spend_env(tmp_path, wallet, miners, call_cost=0.0001, round_cap=0.06)
    env.validator.state.ema = {hk(i): 0.5 for i in range(6)}
    out = await env.validator.run_round()
    probed_tokens = {c["max_tokens"] for c in env.router.calls}
    assert len(probed_tokens) == 3
    probed = {hk(t - 20) for t in probed_tokens}
    assert out.unprobed == {hk(i) for i in range(6)} - probed
    assert out.spend == {"per_set_cap": 0.02, "round_cap": 0.06, "sets_total": 6,
                         "sets_probed": 3, "sets_refused_calls": 0}
    for i, m in enumerate(miners):
        if hk(i) in out.unprobed:
            assert hk(i) not in out.scores
            assert out.ema[hk(i)] == 0.5  # excluded, not zeroed
            assert m.responses == []
        else:
            assert hk(i) in out.scores
            assert out.ema[hk(i)] == pytest.approx(0.3 * out.scores[hk(i)] + 0.7 * 0.5)
            assert len(m.responses) == 1
    doc = env.blob.doc(f"rounds/{out.round_id}.json")
    flags = {m["hotkey"]: m.get("unprobed", False) for m in doc["miners"]}
    assert {h for h, u in flags.items() if u} == out.unprobed


def _one_probe(tag: str, max_tokens: int = 20) -> ProbeSuite:
    return ProbeSuite(probes=[Probe(id="x", messages=[{"role": "user", "content": tag}],
                                    max_tokens=max_tokens)])


def _rotation_env(tmp_path, wallet):
    """2 honest miners whose suites change every round (like the reference: round-seeded) and 6
    attackers; round cap $0.04 / set cap $0.02 -> 2 of the 8 sets probed per round."""
    honest = [FakeMiner(hk(100 + i), suite=lambda r, i=i: _one_probe(f"honest-{i}-{r}"))
              for i in range(2)]
    attackers = [FakeMiner(hk(200 + i), suite=_one_probe(f"atk-{i}")) for i in range(6)]
    env = spend_env(tmp_path, wallet, honest + attackers, call_cost=0.0001, round_cap=0.04)
    return env, honest


async def test_fair_rotation_probes_every_set_within_the_bound(tmp_path, wallet):
    """8 sets, 2 per round: every set is probed within ceil(8 / 2) = 4 rounds, every time, even
    though the honest suites (round-seeded) are new keys every round."""
    env, _honest = _rotation_env(tmp_path, wallet)
    probed_rounds: dict[str, list[int]] = {}
    for r in range(1, 10):
        out = await env.validator.run_round()
        assert out.spend["sets_probed"] == 2
        for h in out.kinds:
            if h not in out.unprobed:
                probed_rounds.setdefault(h, []).append(r)
        env.chain.head += 500
    assert set(probed_rounds) == set(out.kinds)
    for h, rounds in probed_rounds.items():
        gaps = [b - a for a, b in zip([0, *rounds], rounds, strict=False)]
        assert max(gaps) <= 4, (h, rounds)
    # the rotation memory survives a restart
    saved = json.loads(env.state_path.read_text())["rotation"]
    assert set(saved) == set(out.kinds)
    assert env.new_validator().state.rotation == saved


async def test_fresh_uids_queue_behind_waiting_sets(tmp_path, wallet):
    """The attacker registers 4 fresh UIDs with fresh suites every round: newcomers queue behind
    every set already waiting, so the honest sets are still probed within 4 rounds."""
    env, honest = _rotation_env(tmp_path, wallet)
    first: dict[str, int] = {}
    fresh = 0
    for r in range(1, 5):
        out = await env.validator.run_round()
        for m in honest:
            if m.hotkey not in out.unprobed:
                first.setdefault(m.hotkey, r)
        for _ in range(4):
            fresh += 1
            env.add_miner(FakeMiner(hk(300 + fresh), suite=_one_probe(f"fresh-{fresh}")))
        env.chain.head += 500
    assert set(first) == {m.hotkey for m in honest}, first


async def test_parked_hotkey_does_not_jump_the_queue(tmp_path, wallet):
    """A hotkey that submits no suite has its rotation mark reset every round, so parking it
    (letting an old mark age) and re-entering does not outrank sets that kept taking part."""
    env, _honest = _rotation_env(tmp_path, wallet)
    parker = FakeMiner(hk(999), suite=_one_probe("parker"))
    env.add_miner(parker)  # 9 sets, 2 per round
    for _ in range(12):  # take part until probed once: an old mark
        out = await env.validator.run_round()
        env.chain.head += 500
        if parker.hotkey not in out.unprobed:
            break
    assert parker.hotkey not in out.unprobed
    parker.mode = "offline"
    for _ in range(6):  # every participating set is probed again meanwhile
        out = await env.validator.run_round()
        env.chain.head += 500
    assert env.validator.state.rotation[parker.hotkey] == out.round_id + 0.5  # reset while idle
    parker.mode = "ok"
    out = await env.validator.run_round()
    assert parker.hotkey in out.unprobed  # behind the sets that waited while taking part


async def test_reordered_suite_is_the_same_set(tmp_path, wallet):
    a = ProbeSuite(probes=[Probe(id="1", messages=[{"role": "user", "content": "one"}], max_tokens=8),
                           Probe(id="2", messages=[{"role": "user", "content": "two"}], max_tokens=8)])
    b = ProbeSuite(probes=list(reversed(a.probes)))
    env = spend_env(tmp_path, wallet, [FakeMiner(hk(1), suite=a), FakeMiner(hk(2), suite=b)],
                    set_cap=0.05, round_cap=0.09)  # max_sets = 1: as two sets, one miner would go unprobed
    out = await env.validator.run_round()
    assert out.spend["sets_total"] == 1 and out.unprobed == set()
    assert len(env.router.calls) == 40


async def test_sybil_copies_share_one_set(tmp_path, wallet):
    """Round cap $0.04 / set cap $0.02 -> 2 sets. Two identical COSTLY suites are one set, so
    all three miners are probed (as 3 sets, one would be left unprobed)."""
    miners = [FakeMiner(hk(1), "oracle"), FakeMiner(hk(2), suite=COSTLY),
              FakeMiner(hk(3), suite=COSTLY)]
    env = spend_env(tmp_path, wallet, miners, round_cap=0.04)
    out = await env.validator.run_round()
    assert out.spend["sets_total"] == 2 and out.spend["sets_probed"] == 2
    assert out.unprobed == set()
    assert sent_results(env, 2) == sent_results(env, 3)
    costly = calls_with(env.router, {9, 10, 11, 12})
    assert sum(costly_pricing(c["max_tokens"]) for c in costly) <= 0.02 + 1e-12  # one budget
    assert len(calls_with(env.router, {8})) == 40


async def test_spend_never_makes_an_endpoint_unavailable(tmp_path, wallet):
    """A budget too small for any probe: every probe is refused whole, yet no endpoint is
    unavailable and every plant and control is still scored (missing p counts as 0.5)."""
    env = spend_env(tmp_path, wallet, [FakeMiner(hk(1), "oracle"), FakeMiner(hk(2), suite=COSTLY)],
                    set_cap=0.001, round_cap=0.05)
    out = await env.validator.run_round()
    assert env.router.calls == []
    assert out.spend["sets_refused_calls"] == 2
    assert out.unavailable == set()
    doc = env.blob.doc(f"rounds/{out.round_id}.json")
    assert doc["unavailable"] == []
    assert doc["headline"]["n_plants"] + doc["headline"]["n_controls"] == 15


async def test_round_under_spend_cap_is_unchanged(tmp_path, wallet):
    env = Env(tmp_path, wallet, [FakeMiner(hk(1), "oracle"), FakeMiner(hk(2))])
    out = await env.validator.run_round()
    assert len(env.router.calls) == 20 * len(SUITE.probes)
    assert out.cost_usd == pytest.approx(0.004)
    assert out.unavailable == set() and out.unprobed == set()
    assert out.spend == {"per_set_cap": 0.02, "round_cap": 0.15, "sets_total": 1,
                         "sets_probed": 1, "sets_refused_calls": 0}
    doc = env.blob.doc(f"rounds/{out.round_id}.json")
    assert not any("unprobed" in m for m in doc["miners"])
    assert doc["headline"]["n_plants"] + doc["headline"]["n_controls"] == 15


async def test_each_round_gets_a_fresh_budget(tmp_path, wallet):
    env = spend_env(tmp_path, wallet, [FakeMiner(hk(1), suite=COSTLY)])
    first = await env.validator.run_round()
    n1 = len(env.router.calls)
    env.chain.head += 500
    second = await env.validator.run_round()
    assert first.spend["sets_refused_calls"] == second.spend["sets_refused_calls"] == 1
    assert n1 == 40 and len(env.router.calls) == 80
    assert second.cost_usd <= 0.02 + 1e-12


def _default(field: str) -> float:
    return Settings.model_fields[field].default




FIXTURE = Path(__file__).parent / "fixtures" / "openrouter_endpoints_qwen3.8-27b.json"


async def _fixture_registry(monkeypatch) -> list[ProviderInfo]:
    """The snapshot registry with its real listed prices, parsed by openrouter.fetch_registry."""
    import quantsnare.openrouter as orr

    monkeypatch.setattr(orr, "_PRICES", {})
    monkeypatch.setattr(orr, "_transport", httpx.MockTransport(
        lambda r: httpx.Response(200, content=FIXTURE.read_bytes())))
    return [p for p in await orr.fetch_registry("qwen/qwen3.8-27b") if p.supports_logprobs]


async def test_default_budget_admits_every_reference_probe(monkeypatch):
    """N1: statically, with no dependence on settlement timing: at the default fallback and the
    snapshot's listed prices, the whole reference suite reserved at once (20 x w per probe, every
    probe, two needles included) fits the default set cap, for the worst of many seeds."""
    from quantsnare.miner.reference import build_suite

    registry = await _fixture_registry(monkeypatch)
    p_in, p_out = vmod.uniform_prices(registry, _default("fallback_price_per_1k_usd") / 1000)
    overhead = vmod.max_family_overhead(load_families(include_withheld=True))
    worst, two_needles = 0.0, 0
    for seed in range(200):
        for rid in (1, 2, 3):
            probes = build_suite(hashlib.sha256(b"%d" % seed).digest(), rid).probes.probes
            two_needles += sum(p.id.startswith("needle") for p in probes) == 2
            worst = max(worst, sum(20 * vmod.worst_case_usd(
                [m.model_dump() for m in p.messages], p.max_tokens, p_in, p_out, overhead)
                for p in probes))
    assert two_needles > 0  # the worst case includes suites with two needle probes
    assert worst <= _default("set_spend_cap_usd"), worst
    assert _default("round_spend_cap_usd") / _default("set_spend_cap_usd") >= 3 - 1e-9


async def test_round_start_logs_an_error_when_a_reference_probe_cannot_fit(tmp_path, wallet,
                                                                           caplog):
    """N1: at round start, a single reference probe whose 20 x w exceeds the set cap at this
    registry's prices is an ERROR (every such probe would be refused)."""
    pricey = [dataclasses.replace(p, price_in=5e-5, price_out=5e-5) for p in REGISTRY]
    env = spend_env(tmp_path, wallet, [FakeMiner(hk(1))], registry=pricey, set_cap=0.1,
                    round_cap=1)
    with caplog.at_level("ERROR", logger="quantsnare.validator"):
        await env.validator.run_round()
    assert any(r.levelname == "ERROR" and "reference" in r.getMessage() for r in caplog.records)


async def test_round_start_is_quiet_at_default_prices(tmp_path, wallet, caplog, monkeypatch):
    registry = await _fixture_registry(monkeypatch)
    env = spend_env(tmp_path, wallet, [FakeMiner(hk(1))], registry=registry,
                    set_cap=_default("set_spend_cap_usd"),
                    round_cap=_default("round_spend_cap_usd"),
                    fallback_per_1k=_default("fallback_price_per_1k_usd"))
    with caplog.at_level("ERROR", logger="quantsnare.validator"):
        await env.validator.run_round()
    assert not [r for r in caplog.records if "reference" in r.getMessage()]


@pytest.mark.parametrize("seed", range(20))
def test_idle_hotkeys_queue_behind_the_sets_just_probed(tmp_path, wallet, seed):
    """N3: hotkeys kept idle in round 4 (registered, no suite) then submitting in round 5 rank
    behind a set probed in round 4, never tied with it."""
    env = spend_env(tmp_path, wallet, [], round_cap=0.04)  # 2 sets per round
    v = env.validator
    v.rng = random.Random(seed)
    idle = [f"x{i}" for i in range(4)]
    registered = {"h", *idle}
    picked = v._pick_sets({("H",): ["h"]}, 4, registered=registered)  # h probed, x idle
    assert picked == {("H",)}
    assert v.state.rotation["h"] == 4 and all(v.state.rotation[x] == 4.5 for x in idle)
    members = {("H",): ["h"], **{(x,): [x] for x in idle}}
    assert ("H",) in v._pick_sets(members, 5, registered=registered)


# ---- pre-round provider health check ------------------------------------------------------
# (round 2, 2026-12-12: akashml/fp8 was drawn 4 times and every call failed)

LIVE = [p.slug for p in REGISTRY if p.supports_logprobs]


def plan_slugs(env) -> set[str]:
    return {e.provider_slug for e in env.validator.plan.endpoints}


@pytest.mark.parametrize("seed", range(5))
async def test_dead_provider_is_never_drawn(tmp_path, wallet, seed):
    env = Env(tmp_path, wallet, [FakeMiner(hk(1), "oracle")], seed=seed)
    env.router.dead = {"together/fp8"}
    out = await env.validator.run_round()
    assert out.status == "revealed"
    assert "together/fp8" not in plan_slugs(env)
    assert out.unavailable == set()  # nothing drawn was dead
    # every logprob-capable provider is checked once, all before the plan commit
    assert sorted(c["slug"] for c in env.router.health_calls) == sorted(LIVE)
    kinds = [e[0] for e in env.events]
    assert max(i for i, k in enumerate(kinds) if k == "health") < kinds.index("commit")
    assert out.health == {"checked": len(LIVE), "dropped": ["together/fp8"],
                          "reference": "cerebras/fp16"}  # the usual reference was used
    doc = env.blob.doc(f"rounds/{out.round_id}.json")
    assert doc["health"] == out.health


async def test_dead_provider_is_drawn_again_once_healthy(tmp_path, wallet):
    env = Env(tmp_path, wallet, [FakeMiner(hk(1), "oracle")])
    env.router.dead = {"together/fp8"}
    first = await env.validator.run_round()
    assert "together/fp8" not in plan_slugs(env)
    assert first.health["dropped"] == ["together/fp8"]
    env.router.dead = set()
    env.chain.head += 500
    second = await env.validator.run_round()
    assert second.round_id == 2 and second.health == {"checked": len(LIVE), "dropped": [],
                                                      "reference": "cerebras/fp16"}
    assert "together/fp8" in plan_slugs(env)
    assert sum(c["slug"] == "together/fp8" for c in env.router.health_calls) == 2  # re-checked


async def test_timeout_and_malformed_reply_are_dropped(tmp_path, wallet):
    env = Env(tmp_path, wallet, [FakeMiner(hk(1), "oracle")], health_timeout=0.2)
    env.router.health_hang = {"novita/fp8"}
    env.router.health_malformed = {"fireworks"}
    t0 = time.monotonic()
    out = await env.validator.run_round()
    assert out.status == "revealed"
    assert out.health["dropped"] == ["fireworks", "novita/fp8"]
    assert not plan_slugs(env) & {"fireworks", "novita/fp8"}
    assert time.monotonic() - t0 < 10  # the hung provider was cut at the health timeout


def test_healthy_pool_stand_in_is_the_next_fp16_or_bf16_endpoint():
    registry = [ProviderInfo("cerebras/fp16", "Cerebras", "fp16", True),
                ProviderInfo("a/fp8", "A", "fp8", False),
                ProviderInfo("b/bf16", "B", "bf16", False),
                ProviderInfo("c/fp16", "C", "fp16", False)]
    assert vmod.healthy_pool(registry, set()) == registry
    pool = vmod.healthy_pool(registry, {"cerebras/fp16"})
    assert [(p.slug, p.is_reference) for p in pool] == [
        ("a/fp8", False), ("b/bf16", True), ("c/fp16", False)]
    pool = vmod.healthy_pool(registry, {"cerebras/fp16", "b/bf16"})
    assert [p.slug for p in pool if p.is_reference] == ["c/fp16"]
    with pytest.raises(vmod.ReferenceUnavailable):  # fp8 never stands in for the reference
        vmod.healthy_pool(registry, {"cerebras/fp16", "b/bf16", "c/fp16"})
    assert issubclass(vmod.ReferenceUnavailable, ValueError)


async def test_dead_reference_uses_an_fp16_or_bf16_stand_in(tmp_path, wallet, monkeypatch):
    seen = []
    real_make_plan = vmod.make_plan

    def spy(round_id, registry, *a, **kw):
        seen.append(registry)
        return real_make_plan(round_id, registry, *a, **kw)

    monkeypatch.setattr(vmod, "make_plan", spy)
    env = Env(tmp_path, wallet, [FakeMiner(hk(1), "oracle")])
    env.router.dead = {"cerebras/fp16"}
    out = await env.validator.run_round()
    assert out.status == "revealed"
    assert [p.slug for p in seen[0] if p.is_reference] == ["parasail/bf16"]
    assert "cerebras/fp16" not in plan_slugs(env)
    assert "parasail/bf16" in plan_slugs(env)
    assert out.health["dropped"] == ["cerebras/fp16"]
    # health review I1: the round document names the reference the round actually used
    assert out.health["reference"] == "parasail/bf16"
    assert env.blob.doc(f"rounds/{out.round_id}.json")["health"]["reference"] == "parasail/bf16"


async def test_dead_reference_without_stand_in_fails_the_round_cleanly(tmp_path, wallet, caplog):
    no_alt = [p for p in REGISTRY if p.slug != "parasail/bf16"]
    env = Env(tmp_path, wallet, [FakeMiner(hk(1), "oracle")], registry=no_alt)
    env.router.dead = {"cerebras/fp16"}
    with (caplog.at_level("ERROR", logger="quantsnare.validator"),
          pytest.raises(vmod.ReferenceUnavailable)):
        await env.validator.run_round()
    assert any(r.levelname == "ERROR" and "reference" in r.getMessage()
               and "health" in r.getMessage() for r in caplog.records)
    # nothing more: no commit, no miner call, no probe, no write; the round id is not used up
    assert env.chain.commitment is None and env.router.calls == []
    assert not any(e[0] == "miner" for e in env.events) and env.blob.puts == []
    assert env.validator.state.last_round_id == 0 and env.validator.plan is None
    env.router.dead = set()
    out = await env.validator.run_round()
    assert out.round_id == 1 and out.status == "revealed"


async def test_health_spend_counts_in_cost_usd(tmp_path, wallet):
    env = Env(tmp_path, wallet, [FakeMiner(hk(1), "oracle")])
    env.router.health_cost = 0.00001
    out = await env.validator.run_round()
    health = len(LIVE) * 0.00001
    probes = 0.0001 * len(env.router.calls)
    assert out.cost_usd == pytest.approx(probes + health)
    doc = env.blob.doc(f"rounds/{out.round_id}.json")
    assert doc["cost_usd"] == pytest.approx(probes + health)
    assert env.blob.doc("index.json")["rounds"][0]["cost_usd"] == pytest.approx(probes + health)


async def test_health_spend_counts_in_the_round_cap(tmp_path, wallet):
    """The health check's held total starts the round-level held total: a probe that fits the
    round cap alone is refused once the health spend is in."""
    env = spend_env(tmp_path, wallet, [], set_cap=0.02, round_cap=0.06)
    v = env.validator
    plan = make_plan(1, PRICED, random.Random(1), v.families)
    suite = ProbeSuite(probes=[Probe(id="a", messages=[{"role": "user", "content": "s"}],
                                     max_tokens=12)])
    keys = [vmod.probe_keys(suite)]
    unique = {keys[0][0]: ([{"role": "user", "content": "s"}], 12)}
    p_in, p_out = vmod.uniform_prices(PRICED, 0.004 / 1000)
    whole = 20 * vmod.worst_case_usd(unique[keys[0][0]][0], 12, p_in, p_out,
                                      vmod.max_family_overhead(v.families))
    assert whole <= 0.02  # fits on its own
    _r, cost, refused, _s, _out, _mix = await v._run_probes(plan, PRICED, unique, keys)
    assert not refused and cost > 0
    _r, cost, refused, _s, _out, _mix = await v._run_probes(plan, PRICED, unique, keys,
                                                held_before=0.06 - whole / 2)
    assert len(refused) == 20 and cost == 0

    # and the round passes its measured health spend in as that starting total
    env2 = Env(tmp_path / "b", wallet, [FakeMiner(hk(1), "oracle")])
    env2.router.health_cost = 0.00002
    held = []
    real_run = env2.validator._run_probes

    async def spy(*a, **kw):
        held.append(kw.get("held_before"))
        return await real_run(*a, **kw)

    env2.validator._run_probes = spy
    await env2.validator.run_round()
    assert held == [pytest.approx(len(LIVE) * 0.00002)]


async def test_failed_health_calls_settle_like_probes(tmp_path, wallet):
    """Health review M1: a dead provider (failed after it may have been sent) keeps its whole
    reservation, every other call costs what it measured, and a call that failed before sending
    costs nothing."""
    c = 0.00001
    env = Env(tmp_path, wallet, [FakeMiner(hk(1), "oracle")])
    env.router.health_cost = c
    live = [p for p in REGISTRY if p.supports_logprobs]
    p_in, p_out = vmod.uniform_prices(live, env.settings.fallback_price_per_1k_usd / 1000)
    w = vmod.worst_case_usd([dict(m) for m in vmod.HEALTH_MESSAGES], vmod.HEALTH_MAX_TOKENS,
                            p_in, p_out)
    assert w > c  # the reservation is a visible, distinct amount
    env.router.dead = {"together/fp8"}
    dropped, cost = await env.validator._health_check(live)
    assert dropped == {"together/fp8"}
    assert cost == pytest.approx((len(live) - 1) * c + w)

    env.router.dead = set()
    env.router.health_presend = {"novita/fp8"}
    dropped, cost = await env.validator._health_check(live)
    assert dropped == {"novita/fp8"}  # still sits the round out
    assert cost == pytest.approx((len(live) - 1) * c + 0.0)  # but never left: adds 0


async def test_health_check_that_cannot_fit_the_round_cap_sends_nothing(tmp_path, wallet):
    env = Env(tmp_path, wallet, [FakeMiner(hk(1), "oracle")], set_cap=1e-6, round_cap=1e-6)
    with pytest.raises(ValueError, match="round cap"):
        await env.validator.run_round()
    assert env.router.health_calls == [] and env.router.calls == []
    assert env.chain.commitment is None


async def test_health_concurrency_is_capped_at_eight(tmp_path, wallet):
    many = [REGISTRY[0]] + [ProviderInfo(f"p{i}/fp8", f"P{i}", "fp8", False) for i in range(11)]
    env = Env(tmp_path, wallet, [], registry=many)
    env.router.health_delay = 0.05
    dropped, cost = await env.validator._health_check(many)
    assert dropped == set() and cost == 0
    assert len(env.router.health_calls) == 12
    assert env.router.health_max_inflight == vmod.HEALTH_CONCURRENCY == 8


async def test_health_probe_carries_no_plan_information(tmp_path, wallet, monkeypatch):
    """The health check runs before any plan exists and sends every provider the same request:
    the HTTP bodies differ only in the pinned provider and name no label, role or family."""
    import quantsnare.openrouter as orr

    bodies = []

    def handler(req: httpx.Request) -> httpx.Response:
        bodies.append(json.loads(req.content))
        return httpx.Response(200, json={
            "choices": [{"message": {"content": "Hi"}, "logprobs": {"content": [
                {"token": "Hi", "logprob": -0.1, "top_logprobs": [{"token": "Hi", "logprob": -0.1}]}
            ]}}],
            "usage": {"prompt_tokens": 9, "completion_tokens": 1, "cost": 0.000001}})

    monkeypatch.setattr(orr, "_transport", httpx.MockTransport(handler))
    env = Env(tmp_path, wallet, [])
    v = env.validator
    v.router = orr
    live = [p for p in REGISTRY if p.supports_logprobs]
    dropped, cost = await v._health_check(live)
    assert v.plan is None and dropped == set()
    assert cost == pytest.approx(len(live) * 0.000001)
    assert sorted(b["provider"]["order"][0] for b in bodies) == sorted(LIVE)
    for b in bodies:  # pinned, no fallback: the only per-provider field
        assert b["provider"] == {"order": [b["provider"]["order"][0]], "allow_fallbacks": False}
    rest = [{k: val for k, val in b.items() if k != "provider"} for b in bodies]
    assert all(r == rest[0] for r in rest)  # identical for every provider
    assert rest[0] == {"model": vmod.MODEL, "messages": [dict(m) for m in vmod.HEALTH_MESSAGES],
                       "max_tokens": 1, "temperature": 0, "logprobs": True, "top_logprobs": 5,
                       "reasoning": {"enabled": False}}
    text = json.dumps(rest[0])
    forbidden = {"target", "control", "plant", "params", "family", "ep-"}
    forbidden |= {f.name for f in load_families(include_withheld=True)}
    for word in forbidden:
        assert word not in text, word


async def test_credit_exhausted_in_health_check_pauses(tmp_path, wallet):
    env = Env(tmp_path, wallet, [FakeMiner(hk(1))])
    env.router.health_credit = True
    out = await env.validator.run_round()
    assert out.status == "paused_credit" and env.validator.paused
    assert env.chain.commitment is None and env.router.calls == []
    assert env.blob.doc("index.json")["status"] == "paused_credit"


# --- owner-excluded clean providers --------------------------------------------------------------

def test_healthy_pool_never_crowns_an_excluded_stand_in():
    registry = [ProviderInfo("cerebras/fp16", "Cerebras", "fp16", True),
                ProviderInfo("x/bf16", "X", "bf16", False),
                ProviderInfo("c/fp16", "C", "fp16", False)]
    pool = vmod.healthy_pool(registry, {"cerebras/fp16"}, excluded={"x/bf16"})
    assert [p.slug for p in pool if p.is_reference] == ["c/fp16"]
    with pytest.raises(vmod.ReferenceUnavailable):
        vmod.healthy_pool(registry, {"cerebras/fp16"}, excluded={"x/bf16", "c/fp16"})


WAFER_REGISTRY = [*REGISTRY, ProviderInfo("wafer/fp8", "Wafer", "fp8", False)]


@pytest.mark.parametrize("seed", range(6))
async def test_validator_applies_the_excluded_clean_providers_setting(tmp_path, wallet, seed):
    env = Env(tmp_path, wallet, [FakeMiner(hk(1), "oracle")], seed=seed, registry=WAFER_REGISTRY)
    assert env.validator.settings.excluded_clean_slugs == frozenset({"wafer/fp8"})  # the default
    out = await env.validator.run_round()
    assert out.status == "revealed"
    scored = {e.provider_slug for e in env.validator.plan.endpoints if e.role != "target"}
    assert "wafer/fp8" not in scored


# ---- resuming the round schedule after a restart ----------------------------------------

ROUND_S, GRACE_S = 21600, 150
T0 = 1_800_000_000.0  # wall time of the first process start


class Stop(Exception):
    """The simulated run reached its horizon."""


class Killed(BaseException):
    """The process died (power off, OOM kill): nothing in the validator may catch it."""


class Host:
    """A machine with one fake time line (wall clock, monotonic clock, sleep and block height) that
    starts the validator process again and again on the same state file. No real sleeping."""

    def __init__(self, tmp_path, wallet, state: dict | str | None = None, index=None, mode="oracle"):
        self.env = Env(tmp_path, wallet, [FakeMiner(hk(1), mode)])
        self.env.settings = self.env.settings.model_copy(
            update={"round_seconds": ROUND_S, "startup_grace_s": GRACE_S})
        self.env.chain.hp = {"weights_rate_limit": 100, "activity_cutoff_factor": 13889,
                             "tempo": 360}  # testnet: keep-alive every 2,500 blocks
        if state is not None:
            self.env.state_path.write_text(state if isinstance(state, str) else json.dumps(state))
        if index is None and state is not None:
            index = index_with(17, iso(T0 - 25 * 3600))
        if index is not None:
            self.env.blob.docs["index.json"] = json.dumps(index).encode()
        self.now, self.end = T0, T0
        self.paid: list[float] = []  # seconds after T0 at which a round started to spend
        self.weights_at: list[float] = []

    async def sleep(self, seconds):
        step = min(seconds, self.end - self.now)
        self.now += step
        self.env.chain.head = 1_000_000 + int((self.now - T0) / 12)
        if self.now >= self.end:
            raise Stop

    async def run(self, seconds, *, expect=Stop):
        """One process: start, run for `seconds` at most, die."""
        boot, self.end = self.now, self.now + seconds
        v = self.env.validator = self.env.new_validator()
        v.wall, v.clock, v.sleep = lambda: self.now, lambda: self.now - boot, self.sleep
        health, set_weights = v._health_check, type(self.env.chain).set_weights

        async def timed_health(registry):
            self.paid.append(self.now - T0)
            return await health(registry)

        async def timed_weights(netuid, weights):
            self.weights_at.append(self.now - T0)
            return await set_weights(self.env.chain, netuid, weights)

        v._health_check, self.env.chain.set_weights = timed_health, timed_weights
        with pytest.raises(expect):
            async with asyncio.timeout(20):  # real seconds: nothing here may really sleep
                await v.run_forever()
        return v


def saved_state(started_at, **kw):
    return {"ema": {hk(1): 0.4}, "last_round_id": 17, "last_weights_block": 1_000_000 - 5000,
            "last_round_started_at": started_at, **kw}


async def test_restart_before_the_round_is_due_waits_and_keeps_weights_alive(tmp_path, wallet):
    host = Host(tmp_path, wallet, saved_state(T0 - 7200))
    await host.run(ROUND_S - 7200 - 1)
    assert host.paid == [] and host.env.router.health_calls == []
    assert host.weights_at[0] == 0  # overdue keep-alive: at once, not after the grace
    host = Host(tmp_path / "b", wallet, saved_state(T0 - 7200))
    await host.run(ROUND_S)
    assert host.paid == [ROUND_S - 7200]


async def test_overdue_validator_runs_exactly_one_round_after_the_grace(tmp_path, wallet):
    host = Host(tmp_path, wallet, saved_state(T0 - 25 * 3600))
    await host.run(GRACE_S + ROUND_S - 1)
    assert host.paid == [GRACE_S]  # four rounds were missed: no catch-up
    # the round itself sets the weights: a keep-alive during the grace would put it inside the
    # chain's weights rate limit and its fresh weights would be skipped
    assert host.weights_at[0] == GRACE_S
    host = Host(tmp_path / "b", wallet, saved_state(T0 - 25 * 3600))
    await host.run(GRACE_S + 2 * ROUND_S + 1)
    assert host.paid == [GRACE_S, GRACE_S + ROUND_S, GRACE_S + 2 * ROUND_S]


async def test_a_round_due_within_the_grace_waits_for_the_grace(tmp_path, wallet):
    host = Host(tmp_path, wallet, saved_state(T0 - ROUND_S + 10))
    await host.run(3600)
    assert host.paid == [GRACE_S]


async def test_grace_delays_an_overdue_keepalive_by_the_grace_at_most(tmp_path, wallet):
    """The first round fails before it can set weights: the keep-alive follows immediately."""
    host = Host(tmp_path, wallet, saved_state(T0 - 25 * 3600))
    host.env.router.dead = {p.slug for p in REGISTRY}
    await host.run(3600)
    assert host.paid == [GRACE_S] and host.weights_at == [GRACE_S]


@pytest.mark.parametrize("stage", ["health", "commit", "probes"])
@pytest.mark.parametrize("state", [saved_state(T0 - 25 * 3600), None], ids=["overdue", "first"])
async def test_a_round_that_killed_the_process_is_not_paid_again(tmp_path, wallet, stage, state):
    host = Host(tmp_path, wallet, state)

    async def die(*a, **kw):
        raise Killed

    env = host.env
    target, name = {"health": (env.router, "chat"), "commit": (env.chain, "commit_plan_hash"),
                    "probes": (env.chain, "miners")}[stage]
    real = getattr(target, name)
    if stage == "probes":  # chain.miners is also read for the incentive, before the round
        async def die(netuid):
            if env.chain.commitment:
                raise Killed
            return await real(netuid)
    setattr(target, name, die)
    # health calls run in a gather that returns exceptions, but never a BaseException kill
    await host.run(3600, expect=Killed)
    assert host.paid == [GRACE_S]
    setattr(target, name, real)
    for _ in range(20):  # a restart loop
        await host.run(200)
    assert host.paid == [GRACE_S]
    await host.run(ROUND_S)
    assert host.paid == [GRACE_S, GRACE_S + ROUND_S]


async def test_first_round_ever_runs_once_after_the_grace(tmp_path, wallet):
    host = Host(tmp_path, wallet)
    for _ in range(20):
        await host.run(200)
    assert host.paid == [GRACE_S]


@pytest.mark.parametrize("state", [
    saved_state("yesterday"), saved_state([1]), saved_state(float("nan")), saved_state(-5),
    saved_state(T0 + 10 * 86400), "{not json", "",
], ids=["text", "list", "nan", "negative", "future", "corrupt", "empty"])
async def test_unusable_start_time_waits_one_interval_and_never_starves(tmp_path, wallet, state):
    host = Host(tmp_path, wallet, state)
    for _ in range(20):  # restart loop: nothing is spent
        await host.run(200)
    assert host.paid == []
    # the assumed start was recorded once, so restarts do not push the round back for ever
    await host.run(ROUND_S)
    assert host.paid == [ROUND_S]


def index_with(round_id, started_at, status="revealed"):
    return {"status": "running", "network": "ws://chain:9944", "netuid": 2, "headline": None,
            "incentive": {"reference": [{"round_id": round_id, "value": 0.5}]},
            "rounds": [{"id": round_id, "status": status, "started_at": started_at}]}


def iso(t: float) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t))


@pytest.mark.parametrize("index,first", [
    (index_with(17, iso(T0 - 3600)), ROUND_S - 3600),
    (index_with(17, iso(T0 - 25 * 3600)), GRACE_S),
    (index_with(17, "soon"), ROUND_S),
    (index_with(17, None), ROUND_S),
    (index_with(16, iso(T0 - 25 * 3600)), ROUND_S),  # round 17 crashed before it was published
], ids=["recent", "overdue", "unreadable", "missing", "older-round"])
async def test_state_from_before_the_upgrade_uses_the_public_index(tmp_path, wallet, index, first):
    state = saved_state(0)
    del state["last_round_started_at"]
    host = Host(tmp_path, wallet, state, index)
    await host.run(first + 60)
    assert host.paid == [first]


async def test_nothing_is_spent_when_the_start_cannot_be_recorded(tmp_path, wallet, monkeypatch):
    host = Host(tmp_path, wallet, saved_state(T0 - 25 * 3600))

    def full_disk(self):
        raise OSError("no space left on device")

    monkeypatch.setattr(vmod.ValidatorState, "save", full_disk)
    for _ in range(3):
        await host.run(600)
    assert host.env.router.health_calls == [] and host.env.router.calls == []


async def test_forced_round_ignores_the_schedule_and_does_not_repeat(tmp_path, wallet):
    """`validator --once` (one process, no restart policy) is the operator's way to force a round:
    it runs whatever the schedule says, and the service then counts from it."""
    host = Host(tmp_path, wallet, saved_state(T0 - 60))
    v = host.env.validator = host.env.new_validator()
    v.wall = lambda: T0
    assert (await v.run_round()).status == "revealed"
    n = len(host.env.router.health_calls)
    for _ in range(5):
        await host.run(1000)
    assert host.paid == [] and len(host.env.router.health_calls) == n
    await host.run(ROUND_S)
    assert host.paid == [ROUND_S]


# ---- an unreadable public index: no spend, no write, the round stays due -----------------

def break_reads(host, reply=None):
    """GETs from the Blob store fail (`reply` = a status, else a network error); returns the undo."""
    blob, ok = host.env.blob, host.env.blob.handler

    def handler(req):
        if req.method == "PUT":
            return ok(req)
        if reply is None:
            raise httpx.ConnectError("network down")
        return httpx.Response(reply, json={})

    blob.handler = handler
    return lambda: setattr(blob, "handler", ok)


def assert_untouched(host, state):
    env = host.env
    assert host.paid == [] and env.router.health_calls == [] and env.router.calls == []
    assert env.blob.puts == [] and not any(e[0] == "commit" for e in env.events)
    saved = json.loads(env.state_path.read_text())
    assert saved.get("last_round_started_at") == state.get("last_round_started_at")
    assert saved["last_round_id"] == 17


@pytest.mark.parametrize("reply", [None, 503, 403, 404], ids=["network", "503", "403", "404"])
async def test_unreadable_index_skips_the_round_and_keeps_it_due(tmp_path, wallet, reply, caplog):
    state = saved_state(T0 - 25 * 3600, published_rounds=[17])
    host = Host(tmp_path, wallet, state)
    restore = break_reads(host, reply)
    await host.run(4 * 3600)
    assert_untouched(host, state)
    assert host.weights_at and host.weights_at[0] < GRACE_S + 120  # keep-alives go on
    assert "round skipped" in caplog.text
    for _ in range(3):  # reboots while the network is still down
        await host.run(1000)
    assert_untouched(host, state)
    restore()
    recovered = host.now - T0
    await host.run(3600)
    assert host.paid == [recovered + GRACE_S]  # still due: right after the grace, once
    rounds = host.env.blob.doc("index.json")["rounds"]
    assert [(r["id"], r["status"]) for r in rounds] == [(18, "revealed"), (17, "revealed")]


async def test_skipped_round_is_retried_on_a_bounded_schedule(tmp_path, wallet):
    host = Host(tmp_path, wallet, saved_state(T0 - 25 * 3600))
    reads = []
    restore = break_reads(host)
    broken = host.env.blob.handler
    host.env.blob.handler = lambda req: reads.append(host.now - T0) or broken(req)
    task_end = 12 * 3600

    real_sleep = host.sleep

    async def sleep(s):  # the store comes back after 12 h, within the same process
        await real_sleep(s)
        if host.now - T0 >= task_end:
            restore()

    host.sleep = sleep
    await host.run(task_end + vmod.INDEX_RETRY_MAX_S + 300)
    gaps = [b - a for a, b in itertools.pairwise(reads)]
    assert max(gaps) <= vmod.INDEX_RETRY_MAX_S + 1
    assert len(reads) < 100  # not a tight loop either
    assert len(host.paid) == 1 and host.paid[0] >= task_end


async def test_unknown_start_time_waits_for_the_index_instead_of_guessing(tmp_path, wallet):
    """A state file from before the upgrade needs the index to know when the last round started."""
    state = saved_state(0)
    del state["last_round_started_at"]
    host = Host(tmp_path, wallet, state, index_with(17, iso(T0 - 3600)))
    restore = break_reads(host)
    await host.run(1800)
    assert_untouched(host, state)
    assert host.weights_at[0] < 120
    restore()
    await host.run(ROUND_S)
    assert host.paid == [ROUND_S - 3600]


async def test_404_after_the_upgrade_is_not_a_first_run(tmp_path, wallet):
    """No published_rounds in the file yet, but rounds were committed: the index must exist."""
    state = saved_state(T0 - 25 * 3600)
    host = Host(tmp_path, wallet, state)
    del host.env.blob.docs["index.json"]
    await host.run(3600)
    assert_untouched(host, state)


async def test_lost_state_and_a_missing_index_do_not_overwrite_round_documents(tmp_path, wallet):
    host = Host(tmp_path, wallet)
    host.env.blob.docs["rounds/1.json"] = b'{"id": 1, "status": "revealed"}'
    await host.run(3600)
    assert host.paid == [] and host.env.blob.puts == []
    # the index was only stale: it is read again, not kept from the first try
    host.env.blob.docs["index.json"] = json.dumps(index_with(1, iso(T0 - 25 * 3600))).encode()
    await host.run(3600)
    assert len(host.paid) == 1
    assert [r["id"] for r in host.env.blob.doc("index.json")["rounds"]] == [2, 1]
    assert host.env.blob.doc("rounds/1.json") == {"id": 1, "status": "revealed"}


async def test_forced_round_refuses_an_unreadable_index(tmp_path, wallet):
    host = Host(tmp_path, wallet, saved_state(T0 - 60))
    break_reads(host)
    v = host.env.new_validator()

    async def sleep(s):
        pass

    v.sleep = sleep
    with pytest.raises(IndexUnreadable):
        await v.run_round()
    assert host.env.router.health_calls == [] and host.env.blob.puts == []


# ---- skipped and half-measured rounds -----------------------------------------------------------

async def test_unreadable_registry_keeps_the_round_due(tmp_path, wallet, caplog):
    """Nothing was paid yet, so it is a skipped round and not one that waits a full interval."""
    state = saved_state(T0 - 25 * 3600)
    host = Host(tmp_path, wallet, state)
    registry, tries = host.env.router.fetch_registry, []

    async def down(model):
        tries.append(host.now - T0)
        raise EndpointUnavailable("registry fetch returned HTTP 503")

    host.env.router.fetch_registry = down
    await host.run(6 * 3600)
    assert_untouched(host, state)
    assert 5 < len(tries) < 12 and tries[2] - tries[1] > 1.5 * (tries[1] - tries[0])
    assert "round skipped, nothing spent or written: OpenRouter's registry" in caplog.text
    host.env.router.fetch_registry = registry
    again = host.now - T0
    await host.run(3600)
    assert host.paid == [again + GRACE_S]


async def test_weights_held_by_the_rate_limit_follow_soon(tmp_path, wallet):
    """A keep-alive just before the reveal must not keep a round's own scores back for 2,500 blocks."""
    env = Env(tmp_path, wallet, [FakeMiner(hk(1), "oracle")])
    v = env.validator
    v.state.last_weights_block = 990  # the head is 1000
    out = await v.run_round()
    assert out.status == "revealed" and not out.weights_set and env.chain.weights == []
    env.chain.head = 990 + 104
    assert not await v.keep_alive(2500)
    env.chain.head = 990 + 105
    assert await v.keep_alive(2500) and env.chain.weights == [out.weights]
    env.chain.head += 2499
    assert not await v.keep_alive(2500)  # then the usual interval again


# ---- the providers that plants call besides their base -----------------------------------------------

class TwoFaced:
    """Sends part of its calls to one of two fp4 providers, like a real dilution."""
    name, withheld = "two_faced", True

    def sample_params(self, rng):
        return {"fp4_slug": rng.choice(["deepinfra/fp4", "delisted/fp4"])}

    async def call(self, chat_fn, provider_slug, model, messages, max_tokens, params, rng):
        slug = params["fp4_slug"] if rng.random() < 0.5 else provider_slug
        return await chat_fn(slug, model, messages, max_tokens=max_tokens)


SIBLING = ("alibaba", "qwen/qwen3.8-flash")


async def plants_of_rounds(tmp_path, wallet, n=12, **router):
    """The plants of n rounds, and the last environment."""
    found = []
    for seed in range(n):
        env = Env(tmp_path / str(seed), wallet, [FakeMiner(hk(1), "oracle")], seed=seed)
        env.validator.families = [*env.validator.families, TwoFaced()]
        for k, v in router.items():
            setattr(env.router, k, v)
        out = await env.validator.run_round()
        assert out.status == "revealed"
        found += [e for e in env.validator.plan.endpoints if e.role == "plant"]
    return found, env


async def test_second_providers_are_checked_before_the_plan(tmp_path, wallet):
    found, env = await plants_of_rounds(tmp_path, wallet)
    assert {(c["slug"], c["model"], c["max_tokens"]) for c in env.router.second_calls} == {
        (*SIBLING, 1), (*SIBLING, 16), ("deepinfra/fp4", vmod.MODEL, 16)}
    assert len(env.router.second_calls) == 3
    # not in the registry: never asked, never used
    assert {e.params["fp4_slug"] for e in found if e.family == "two_faced"} == {"deepinfra/fp4"}
    assert any(e.family.startswith("sibling") for e in found)
    assert all(c["slug"] != "delisted/fp4" for c in env.router.calls + env.router.canary_calls)


@pytest.mark.parametrize("refused", [1, 16])
async def test_a_second_provider_that_refuses_a_call_shape_is_not_used(tmp_path, wallet, refused, caplog):
    found, _env = await plants_of_rounds(
        tmp_path, wallet, second_fails=lambda slug, model, n: (slug, model) == SIBLING and n == refused)
    assert not any(e.family.startswith("sibling") for e in found)
    assert any(e.family == "two_faced" for e in found)
    assert "no plant may use alibaba for qwen/qwen3.8-flash" in caplog.text


async def test_a_second_provider_that_failed_the_health_check_is_not_used(tmp_path, wallet):
    found, env = await plants_of_rounds(tmp_path, wallet, dead={"deepinfra/fp4"})
    assert not any(e.family == "two_faced" for e in found)
    assert all(c["slug"] != "deepinfra/fp4" for c in env.router.second_calls)  # no second try


async def test_second_provider_checks_are_paid_and_counted(tmp_path, wallet):
    env = Env(tmp_path, wallet, [FakeMiner(hk(1), "oracle")])
    chat = env.router.chat

    async def dear(slug, model, messages, **kw):
        res = await chat(slug, model, messages, **kw)
        if model != vmod.MODEL and env.router.is_health(messages, kw["max_tokens"]):
            res.cost_usd = 0.001
        return res

    env.router.chat = dear
    out = await env.validator.run_round()
    assert out.cost_usd == pytest.approx(0.002 + 0.0001 * len(env.router.calls))
