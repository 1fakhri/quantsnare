"""Bootstrap a local subtensor chain for Quantsnare development.

Creates wallets under `.wallets/` (mounted at /root/.bittensor/wallets in the dev image),
registers a subnet with Alice's funds, runs start-call, burned-registers 1 validator + N
miner hotkeys, stakes the validator and raises the activity cutoff to the owner maximum
(activity_cutoff_factor 50,000 = 50 tempos; 138 blocks -> 500 at tempo 10). Writes `.wallets/localnet.json` and
`.wallets/miner_kinds.json` ({hotkey: kind}, see DEMO_KINDS). Prints JSON:
    {"netuid": ..., "validator_hotkey": ..., "miner_hotkeys": [...]}

    docker compose run --rm dev uv run python scripts/localnet_bootstrap.py --miners 9
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

import bittensor as bt
from bittensor.sp_core import Keypair

WALLET_PATH = os.environ.get("QS_WALLET_PATH", "/root/.bittensor/wallets")
OWNER = "qs-owner"
VALIDATOR = "qs-validator"
MINERS = "qs-miners"  # one coldkey, hotkeys miner-1 .. miner-N
FUND_OWNER_TAO = 10_000
FUND_VALIDATOR_TAO = 20_000
FUND_MINERS_TAO = 100
STAKE_TAO = 10_000
MAX_ACTIVITY_CUTOFF_FACTOR = 50_000  # per-mille of tempo; the chain's upper bound
# Demo miner kinds by hotkey index (miner-1 ...): the validator labels miners with these.
DEMO_KINDS = ["reference", "always_clean", "copier", "lookup"] + ["sybil"] * 5


def is_local_network(network: str) -> bool:
    """Only a local dev chain: ws://chain:9944 (the compose service), or ws:// on 127.0.0.1 or
    localhost (any port). The sudo call signs with //Alice, whose key is public: it must never be
    sent anywhere else."""
    try:
        u = urlsplit(network)
        host, port = u.hostname, u.port
    except ValueError:
        return False
    if u.scheme != "ws" or u.username or u.password:
        return False
    return (host == "chain" and port == 9944) or host in ("127.0.0.1", "localhost")


def _write_kinds(hotkeys: list[str]) -> None:
    """{hotkey_ss58: kind} next to localnet.json (QS_MINER_KINDS_PATH)."""
    kinds = {hk: DEMO_KINDS[i] if i < len(DEMO_KINDS) else "sybil" for i, hk in enumerate(hotkeys)}
    (Path(WALLET_PATH) / "miner_kinds.json").write_text(json.dumps(kinds, indent=1))


@dataclass
class _DevWallet:
    """KeyedWallet test double: every key is the dev account //Alice."""

    coldkey: Keypair
    hotkey: Keypair

    @property
    def coldkeypub(self) -> Keypair:
        return self.coldkey


def _log(msg: str) -> None:
    print(msg, file=sys.stderr, flush=True)


def _ensure_wallet(name: str, hotkeys: list[str]) -> bt.Wallet:
    """Create (or reuse) an unencrypted dev wallet; mnemonics are never printed."""
    wallet = bt.Wallet(name, hotkeys[0], path=WALLET_PATH)
    if not wallet.coldkeypub_file.exists_on_device():
        wallet.create_new_coldkey(use_password=False, suppress=True, on_mnemonic=lambda _m: None)
    for hk in hotkeys:
        w = bt.Wallet(name, hk, path=WALLET_PATH)
        if not w.hotkeypub_file.exists_on_device():
            w.create_new_hotkey(use_password=False, suppress=True, on_mnemonic=lambda _m: None)
    return wallet


def _hotkey_ss58(name: str, hotkey: str) -> str:
    return bt.Wallet(name, hotkey, path=WALLET_PATH).hotkeypub.ss58_address


def _coldkey_ss58(name: str) -> str:
    return bt.Wallet(name, "default", path=WALLET_PATH).coldkeypub.ss58_address


async def _run(client: bt.Client, intent, wallet, what: str):
    result = await client.execute(intent, wallet)
    result.raise_for_failure()
    _log(f"ok: {what}")
    return result


async def _burned_register(client: bt.Client, netuid: int, wallet: bt.Wallet, what: str) -> None:
    """BurnedRegister via the raw call: the BurnedRegister intent forces the MEV Shield, whose
    inner extrinsic the local chain never includes ("shielded inner expiration is not yet
    finalized"). The plain call works (hour-1 finding)."""
    call = bt.calls.SubtensorModule.burned_register(
        netuid=netuid, hotkey=wallet.hotkeypub.ss58_address
    )
    result = await client.submit_call(call, wallet, shielded=False)
    result.raise_for_failure()
    _log(f"ok: {what}")


async def _raise_activity_cutoff(client: bt.Client, netuid: int, owner: bt.Wallet,
                                alice: _DevWallet, network: str) -> None:
    """The default local cutoff (~138 blocks, 35 s) drops a validator that sets weights once
    per round as inactive almost at once. The owner can raise the factor to 50 tempos; past
    that only the validator's weights keep-alive helps. Owner admin calls are refused inside
    AdminFreezeWindow blocks before each epoch, and the local default window (10) equals the
    tempo (10), so they are always refused: Alice (the local chain's sudo key) first sets the
    window to 0. Failure is logged, not fatal. The sudo call is refused unless `network` is a
    local chain (is_local_network)."""
    hp = await client.read("subnet_hyperparameters", netuid=netuid) or {}
    if int(hp.get("activity_cutoff_factor") or 0) >= MAX_ACTIVITY_CUTOFF_FACTOR:
        return
    if not is_local_network(network):
        _log(f"refused: sudo AdminFreezeWindow=0 only runs on a local chain (ws://chain:9944, "
             f"ws://127.0.0.1, ws://localhost), not {network}")
        return
    inner = await client.compose(bt.calls.AdminUtils.sudo_set_admin_freeze_window(window=0))
    sudo = bt.calls.Sudo.sudo(call=inner)
    res = await client.submit_call(sudo, alice, shielded=False)
    _log(f"{'ok' if res.success else 'failed'}: sudo AdminFreezeWindow=0 {res.message or ''}")
    res = await client.execute(bt.SetHyperparameter(
        netuid=netuid, name="activity_cutoff_factor", value=MAX_ACTIVITY_CUTOFF_FACTOR), owner)
    if not res.success:
        _log(f"could not raise activity_cutoff_factor: {res.message}")
        return
    hp = await client.read("subnet_hyperparameters", netuid=netuid) or {}
    _log(f"ok: activity cutoff now {hp.get('activity_cutoff')} blocks "
         f"(factor {hp.get('activity_cutoff_factor')}, tempo {hp.get('tempo')})")


async def bootstrap(miners: int, network: str) -> dict:
    miner_hks = [f"miner-{i}" for i in range(1, miners + 1)]
    owner = _ensure_wallet(OWNER, ["default"])
    validator = _ensure_wallet(VALIDATOR, ["default"])
    _ensure_wallet(MINERS, miner_hks)
    alice_key = Keypair.create_from_uri("//Alice")
    alice = _DevWallet(coldkey=alice_key, hotkey=alice_key)

    state_file = Path(WALLET_PATH) / "localnet.json"
    async with bt.Client(network, fallback_endpoints=[], archive_endpoints=[]) as client:
        # Idempotent: if a previous run's subnet is still on this chain, reuse it.
        if state_file.exists():
            prev = json.loads(state_file.read_text())
            mg = await client.subnets.metagraph(prev["netuid"])
            if mg is not None and prev["validator_hotkey"] in mg.hotkeys:
                _log(f"reusing netuid={prev['netuid']}")
                _write_kinds(prev["miner_hotkeys"])
                await _raise_activity_cutoff(client, prev["netuid"], owner, alice, network)
                return prev

        # Fund coldkeys from Alice.
        for name, amount in ((OWNER, FUND_OWNER_TAO), (VALIDATOR, FUND_VALIDATOR_TAO),
                             (MINERS, FUND_MINERS_TAO * miners)):
            await _run(client, bt.Transfer(dest_ss58=_coldkey_ss58(name), amount_tao=amount),
                       alice, f"fund {name} with {amount} TAO")

        # Register the subnet (owner coldkey + hotkey).
        res = await _run(client, bt.RegisterSubnet(), owner, "register subnet")
        netuid = res.data.get("netuid")
        if netuid is None:
            raise RuntimeError(f"register_subnet returned no netuid: {res.data}")
        _log(f"netuid={netuid}")

        # start-call: only allowed after the chain's activation delay; retry.
        for attempt in range(120):
            res = await client.execute(bt.StartCall(netuid=netuid), owner)
            if res.success:
                _log("ok: start_call")
                break
            await asyncio.sleep(1.0)
        else:
            raise RuntimeError(f"start_call never succeeded: {res.message}")

        # Burned-register the validator hotkey and the miner hotkeys.
        await _burned_register(client, netuid, validator, "register validator")
        for hk in miner_hks:
            w = bt.Wallet(MINERS, hk, path=WALLET_PATH)
            await _burned_register(client, netuid, w, f"register {hk}")

        # Stake the validator so it ends up as the highest-stake (permit) uid.
        vhot = _hotkey_ss58(VALIDATOR, "default")
        await _run(client, bt.AddStake(hotkey_ss58=vhot, netuid=netuid, amount_tao=STAKE_TAO,
                                slippage_protection=False),
                   validator, f"stake {STAKE_TAO} TAO on validator")
        await _raise_activity_cutoff(client, netuid, owner, alice, network)

    out = {
        "netuid": netuid,
        "validator_hotkey": vhot,
        "miner_hotkeys": [_hotkey_ss58(MINERS, hk) for hk in miner_hks],
    }
    state_file.write_text(json.dumps(out))
    _write_kinds(out["miner_hotkeys"])
    return out


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--miners", type=int, default=9)
    p.add_argument("--network", default=os.environ.get("QS_NETWORK", "ws://chain:9944"))
    args = p.parse_args()
    Path(WALLET_PATH).mkdir(parents=True, exist_ok=True)
    out = asyncio.run(bootstrap(args.miners, args.network))
    print(json.dumps(out))


if __name__ == "__main__":
    main()
