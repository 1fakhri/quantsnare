"""Needs the local chain: `docker compose up -d chain` (run inside the dev container)."""

import importlib.util
import os
import socket
import sys
from pathlib import Path

import bittensor as bt
import pytest

pytestmark = pytest.mark.integration

NETWORK = os.environ.get("QS_NETWORK", "ws://chain:9944")
SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "localnet_bootstrap.py"


def _load_bootstrap():
    spec = importlib.util.spec_from_file_location("localnet_bootstrap", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture
async def bootstrapped():
    mod = _load_bootstrap()
    info = await mod.bootstrap(9, NETWORK)  # idempotent: reuses an existing subnet
    return mod, info


async def test_localnet_bootstrap(bootstrapped):
    _mod, info = bootstrapped
    async with bt.Client(NETWORK, fallback_endpoints=[], archive_endpoints=[]) as client:
        await client.wait_for_epoch(info["netuid"], timeout=120)
        mg = await client.subnets.metagraph(info["netuid"])
    assert len(mg) >= 10
    assert set(info["miner_hotkeys"]) <= set(mg.hotkeys)
    validator = mg.by_hotkey(info["validator_hotkey"])
    assert validator is not None and validator.validator_permit


async def test_serve_axon_accepts_compose_ip_and_rejects_loopback(bootstrapped):
    mod, info = bootstrapped
    ip = socket.gethostbyname(socket.gethostname())
    miner = bt.Wallet(mod.MINERS, "miner-1", path=mod.WALLET_PATH)
    async with bt.Client(NETWORK, fallback_endpoints=[], archive_endpoints=[]) as client:
        bad = await client.execute(bt.ServeAxon(netuid=info["netuid"], ip="127.0.0.1", port=8091), miner)
        assert not bad.success
        ok = await client.execute(bt.ServeAxon(netuid=info["netuid"], ip=ip, port=8091), miner)
        if not ok.success:  # serving rate limit from an earlier run: wait and retry once
            await client.wait_for_block(await client.block() + 60, timeout=60)
            ok = await client.execute(bt.ServeAxon(netuid=info["netuid"], ip=ip, port=8091), miner)
        assert ok.success, ok.message
        mg = await client.subnets.metagraph(info["netuid"])
    assert mg.by_hotkey(info["miner_hotkeys"][0]).axon == f"{ip}:8091"
