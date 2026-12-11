"""Needs the local chain: `docker compose up -d chain`; bootstrap is run by the fixture."""

import asyncio
import re
import hashlib
import time

import bittensor as bt
import pytest
from bittensor.result import ChainError, ErrorCode

from quantsnare.chain import Chain
from tests.integration.test_localnet import NETWORK, _load_bootstrap

pytestmark = pytest.mark.integration

WEIGHTS_RATE_LIMIT_BLOCKS = 100
EPOCH_S = 2.5  # tempo 10 at 0.25 s blocks
BLOCK_S = 0.25


@pytest.fixture
async def env():
    mod = _load_bootstrap()
    info = await mod.bootstrap(9, NETWORK)
    chain = Chain(bt.Wallet(mod.VALIDATOR, "default", path=mod.WALLET_PATH))
    await chain.connect(NETWORK)
    yield chain, info
    await chain.close()


async def test_commit_and_read_plan_hash(env):
    chain, info = env
    digest = hashlib.sha256(f"plan-{time.time()}".encode()).hexdigest()
    start = await chain.block()
    block = await chain.commit_plan_hash(info["netuid"], digest)
    assert block >= start
    assert await chain.read_plan_commitment(info["netuid"], info["validator_hotkey"]) == digest
    assert await chain.read_plan_commitment(info["netuid"], info["miner_hotkeys"][0]) is None


async def test_miners_lists_neurons_and_stake_tells_validator_apart(env):
    chain, info = env
    neurons = await chain.miners(info["netuid"])
    by_hotkey = {n.hotkey: n for n in neurons}
    validator = by_hotkey[info["validator_hotkey"]]
    assert validator.stake > max(by_hotkey[h].stake for h in info["miner_hotkeys"])


async def _set_weights_respecting_rate_limit(chain, netuid, weights):
    """The chain allows one weights set per 100 blocks (also across test runs): wait if told to."""
    for _ in range(3):
        try:
            return await chain.set_weights(netuid, weights)
        except ChainError as exc:
            if exc.code != ErrorCode.RATE_LIMITED:
                raise
            blocks = int(re.search(r"~(\d+) blocks", str(exc)).group(1))
            await asyncio.sleep(blocks * BLOCK_S + 2)
    raise AssertionError("weights still rate limited after 3 waits")


async def test_set_weights_moves_incentive(env):
    chain, info = env
    netuid = info["netuid"]
    neurons = await chain.miners(netuid)
    # pick a miner with zero incentive now, so a pass proves THIS weight row moved it
    before = await chain.incentive(netuid)
    miner_hotkeys = set(info["miner_hotkeys"])
    target = next(n for n in neurons if n.hotkey in miner_hotkeys and before.get(n.uid, 0) == 0)
    tx = await _set_weights_respecting_rate_limit(chain, netuid, {target.uid: 1.0})
    assert tx
    deadline = time.time() + 8 * EPOCH_S * 3  # commit-reveal reveals in ~4 epochs; 8 + slack
    inc = {}
    while time.time() < deadline:
        inc = await chain.incentive(netuid)
        if inc.get(target.uid, 0) > 0:
            break
        await asyncio.sleep(EPOCH_S)
    assert inc.get(target.uid, 0) > 0, inc
