"""One full round on the local chain with the real demo miners and a simulated OpenRouter.

Needs `docker compose up -d chain` (the fixture bootstraps) and the drand quicknet (the miners
seal for real; the validator opens for real). The Blob store is an in-memory fake.

The simulated providers behave like the real thing where the detector looks: temperature 0 is
deterministic and identical across honest endpoints; a system message, a truncated prompt,
sampling or the sibling model change what comes back in the ways real mutations do.
"""

import asyncio
import hashlib
import random
import re

import bittensor as bt
import httpx
import pytest
from bittensor.result import ChainError

from quantsnare import cli
from quantsnare.chain import Chain
from quantsnare.config import Settings
from quantsnare.mutations import load_families
from quantsnare.store import Store
from quantsnare.types import ChatResult, ProviderInfo
from quantsnare.uplink import Uplink
from quantsnare.validator import STALE_DRAND, Validator
from tests.integration.test_chain import _set_weights_respecting_rate_limit
from tests.integration.test_localnet import NETWORK, _load_bootstrap
from tests.test_store import BASE, TOKEN, FakeBlob

POOL_INVALID = "The pool marked the extrinsic invalid"

pytestmark = pytest.mark.integration

REGISTRY = [
    ProviderInfo("cerebras/fp16", "Cerebras", "fp16", True),
    ProviderInfo("together/fp8", "Together", "fp8", False),
    ProviderInfo("fireworks", "Fireworks", "fp8", False),
    ProviderInfo("deepinfra/fp4", "DeepInfra", "fp4", False),
    ProviderInfo("novita/fp8", "Novita", "fp8", False),
    ProviderInfo("parasail/bf16", "Parasail", "bf16", False),
]
WORDS = ("the", "sea", "light", "keeper", "old", "harbor", "night", "wind", "stone", "map", "bell",
         "river", "glass", "clock", "rain", "gate", "letter", "garden", "field", "bridge")
CANARY = re.compile(r"reply with exactly this code and nothing else: (\S+)")
NEEDLE = re.compile(r"Remember this access code: ([A-Z]+-\d+)\.")


class SimRouter:
    def __init__(self):
        self.calls = 0

    async def fetch_registry(self, model):
        return REGISTRY

    async def chat(self, slug, model, messages, *, max_tokens, temperature=0, top_p=None,
                   extra=None, api_key, prices=None, retry=True):
        self.calls += max_tokens > 1  # miners' probes, not the health check or the canaries
        system = "\n".join(m["content"] for m in messages if m["role"] == "system")
        user = messages[-1]["content"]
        if (m := CANARY.search(user)) is not None:
            text = system or m.group(1)
            toks = text.split()[:max_tokens]
            return ChatResult(text, toks, [[(t, -0.01)] for t in toks], 0.0)
        if "What was the access code" in user:
            m = NEEDLE.search(user)
            text = m.group(1) if m else "I do not know."
            return ChatResult(text, [text], [[(text, -0.01)]], 0.0)
        seed = hashlib.sha256(f"{model}|{system}|{user}".encode()).digest()
        rng = random.Random(seed)
        pick = random.Random() if temperature else None
        tokens, lps = [], []
        for _ in range(min(max_tokens, 24)):
            cands = rng.sample(WORDS, 5)
            lp = sorted((-0.05 - rng.random() * 0.1, -2 - rng.random(), -3 - rng.random(),
                         -4 - rng.random(), -5 - rng.random()), reverse=True)
            top = list(zip(cands, lp, strict=True))
            tokens.append(top[pick.randrange(5)][0] if pick else top[0][0])
            lps.append(top)
        return ChatResult(" ".join(tokens), tokens, lps, 0.0)


async def _wait_for_axons(chain, netuid, expected, timeout=240):
    loop = asyncio.get_running_loop()
    end = loop.time() + timeout
    while loop.time() < end:
        seen = {n.hotkey: (n.ip, n.port) for n in await chain.miners(netuid)}
        if all(seen.get(hk) == addr for hk, addr in expected.items()):
            return
        await asyncio.sleep(2)
    raise AssertionError("miners never appeared on chain with their axons")


async def test_round_e2e(tmp_path):
    mod = _load_bootstrap()
    info = await mod.bootstrap(9, NETWORK)
    netuid = info["netuid"]
    kinds_path = f"{mod.WALLET_PATH}/miner_kinds.json"
    wallet = bt.Wallet(mod.VALIDATOR, "default", path=mod.WALLET_PATH)
    chain = Chain(wallet)
    await chain.connect(NETWORK)
    stop = asyncio.Event()
    miners_task = None
    try:
        # miners admit callers with validator_permit and stake >= min; a fresh local subnet
        # starts our alpha stake below the 1000 default, so admit exactly our stake
        own = {n.hotkey: n.stake for n in await chain.miners(netuid)}[wallet.hotkey.ss58_address]
        miner_settings = Settings(network=NETWORK, netuid=netuid, wallet_name=mod.MINERS,
                                  port=8091, miner_kinds_path=kinds_path,
                                  min_validator_stake=own,
                                  copier_source_url="http://127.0.0.1:9")  # no source yet
        specs = cli.demo_specs(miner_settings)
        assert [s.kind for s in specs] == (["reference", "always_clean", "copier", "lookup"]
                                           + ["sybil"] * 5)
        ip = cli.container_ip()
        miners_task = asyncio.create_task(
            cli.serve_miners(miner_settings, specs, ip=ip, stop=stop))
        expected = {bt.Wallet(mod.MINERS, s.hotkey, path=mod.WALLET_PATH).hotkey.ss58_address:
                    (ip, s.port) for s in specs}
        await _wait_for_axons(chain, netuid, expected)
        # clear any weights rate limit left by earlier runs (weight on the last sybil, so the
        # reference earns no extra stake); the round sets weights >100 blocks later
        last = bt.Wallet(mod.MINERS, specs[-1].hotkey, path=mod.WALLET_PATH).hotkey.ss58_address
        uid_last = next(n.uid for n in await chain.miners(netuid) if n.hotkey == last)
        for attempt in range(3):
            try:
                await _set_weights_respecting_rate_limit(chain, netuid, {uid_last: 1.0})
                break
            except ChainError as exc:
                if attempt == 2:
                    raise
                if STALE_DRAND in str(exc):  # stale drand estimate on 0.25 s blocks: retry
                    await asyncio.sleep(2)
                elif POOL_INVALID in str(exc):  # rate limit seen by the pool (test_chain just
                    await asyncio.sleep(100 * 0.25 + 2)  # set weights): wait out 100 blocks
                else:
                    raise

        settings = Settings(openrouter_api_key="sk-or-sim", blob_rw_token=TOKEN,
                            blob_base_url=BASE, network=NETWORK, netuid=netuid,
                            miner_kinds_path=kinds_path)
        blob = FakeBlob()
        store = Store(TOKEN, network=NETWORK, netuid=netuid,
                      validator_ss58=wallet.hotkey.ss58_address, base_url=BASE,
                      http=httpx.AsyncClient(transport=httpx.MockTransport(blob.handler)))
        router = SimRouter()
        async with httpx.AsyncClient() as http:
            v = Validator(settings, chain, router, load_families(include_withheld=False), store,
                          http, state_path=tmp_path / "state.json", probe_budget_s=15,
                          margin_s=5, uplink=Uplink(("https://up.example",), transport=(
                              httpx.MockTransport(lambda _req: httpx.Response(200)))))
            out = await v.run_round()

        assert out.status == "revealed", out
        assert out.weights_set
        assert await chain.read_plan_commitment(netuid, wallet.hotkey.ss58_address) == out.plan_hash
        ref = next(hk for hk, k in out.kinds.items() if k == "reference")
        assert out.verdicts[ref] is not None and out.scores[ref] > 0
        for hk, kind in out.kinds.items():
            if hk != ref:
                assert out.ema[ref] > out.ema.get(hk, 0.0), (kind, out.scores)
        # <= 17 unique probes (8 reference + 8 sybil + 1 shared fingerprint; two random suites
        # can share a prompt) x 20 endpoints, each run once
        assert router.calls % 20 == 0 and 9 * 20 < router.calls <= 17 * 20
        doc = blob.doc(f"rounds/{out.round_id}.json")
        assert doc["status"] == "revealed" and len(doc["sealed_sha256"]) == 9
        assert len(blob.puts) == 4  # the Blob write budget: 4 PUTs per round
        # verify against the chain, at the commit block
        code = await cli.verify_round(out.round_id, base_url=BASE, chain=chain,
                                      validator=wallet.hotkey.ss58_address,
                                      http=httpx.AsyncClient(
                                          transport=httpx.MockTransport(blob.handler)))
        assert code == 0
        # keep-alive inputs: the SDK's commit reveal round, and the bootstrap's raised cutoff
        # (500 blocks at tempo 10) -> weights re-submitted every 250 blocks between rounds
        assert chain.last_reveal_round is not None
        assert await v._keepalive_interval() == 250
        assert not await v.keep_alive(250)  # weights were just set: not due yet
    finally:
        stop.set()
        if miners_task is not None:
            await asyncio.wait_for(miners_task, 15)
        await chain.close()
