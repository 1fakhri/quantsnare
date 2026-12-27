"""Deploy Quantsnare to Bittensor testnet (the counterpart of localnet_bootstrap.py).

The coldkey `qs-owner` pays for everything and holds only a little test TAO, so the script plans
first, prices every step at its worst case, and refuses to send anything the budget can't cover.
It is idempotent: a subnet already owned by the coldkey (testnet.json, else found on chain) is
reused, never registered twice.

Steps (only the ones still missing run):
  1. register_subnet  owner hotkey = the validator hotkey (uid 0, no registration burn). Subnet
                      registration is rate-limited chain-wide (NetworkRateLimit, 720 blocks) and
                      contested: the first registration in each open window wins, ordered by tip.
                      The extrinsic is signed ahead and sent when the head is the block before
                      the window opens (the pool validates it against the next block). A lost
                      window costs nothing (the pool drops the loser); the tip rises per window.
  2. start_call
  3. set burn_half_life (owner hyperparameter) only when the burn is above the per-registration
                      cap: a new subnet's burn starts at 0.1 TAO and rises x1.26 per registration.
  4. burned_register  the 9 demo miner hotkeys (wallet qs-tn-miners: hotkeys only, no coldkey;
                      the qs-owner coldkey pays), each only once the burn is under the cap
  5. add_stake        on the validator hotkey

No sudo, no //Alice: the local-only steps of the bootstrap (activity cutoff, freeze window) are
not run on testnet. Writes testnet.json (netuid, hotkeys, extrinsics) and miner_kinds.json under
QS_WALLET_PATH. Secrets are never printed.

    docker compose run --rm -T testnet-deploy uv run python scripts/testnet_deploy.py --dry-run
    docker compose run --rm -T testnet-deploy uv run python scripts/testnet_deploy.py
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import time
from dataclasses import asdict, dataclass, replace
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from localnet_bootstrap import DEMO_KINDS  # same demo kinds as the local chain

WALLET_PATH = os.environ.get("QS_WALLET_PATH", "/root/.bittensor/wallets")
OWNER = "qs-owner"            # coldkey (mounted read-only); owns every hotkey below
VALIDATOR_HOTKEY = "validator"  # under qs-owner; also the subnet-owner hotkey
MINERS = "qs-tn-miners"       # hotkeys miner-1 .. miner-N only (no coldkey file)
RAO = 1_000_000_000
NETWORK_RATE_LIMIT = 720


@dataclass(frozen=True)
class Config:
    budget_tao: float = 2.0            # hard cap on everything this deploy spends
    reserve_tao: float = 0.2           # left on the coldkey for the validator's commitment fees
    max_lock_tao: float = 1.0          # refuse the subnet lock above this (it doubles per subnet)
    tip_tao: float = 0.15              # registration tip in the first window ...
    tip_step_tao: float = 0.1          # ... raised by this per lost window ...
    max_tip_tao: float = 0.35          # ... up to this
    windows: int = 3                   # registration windows to try before giving up
    max_burn_per_reg_tao: float = 0.005
    burn_half_life: int = 1            # owner hyperparameter, blocks (default 360)
    stake_tao: float = 0.2
    fee_tao: float = 0.002             # per-extrinsic fee allowance (measured ~0.0001-0.0005)


@dataclass
class Observed:
    balance: float
    netuid: int | None
    started: bool
    registered: set[str]               # miner hotkey names already on the subnet
    staked: bool
    burn: float
    burn_half_life: int
    lock_cost: float
    validator_registered: bool = True  # the owner hotkey is uid 0 of the new subnet


@dataclass(frozen=True)
class Step:
    name: str
    tao: float                         # worst-case TAO leaving the coldkey, fees excluded
    note: str = ""


class BudgetError(RuntimeError):
    pass


# ---- planning (pure) --------------------------------------------------------------------

def burn_ok(burn: float, cfg: Config) -> bool:
    return burn <= cfg.max_burn_per_reg_tao + 1e-12


def tip_for_attempt(attempt: int, cfg: Config) -> float:
    return min(cfg.max_tip_tao, cfg.tip_tao + attempt * cfg.tip_step_tao)


def next_window(last_registered: int, rate_limit: int, head: int) -> int:
    """First block a new subnet registration can land in (head itself once the window is open)."""
    return max(last_registered + rate_limit, head)


def plan_steps(obs: Observed, cfg: Config, miner_hotkeys: list[str]) -> list[Step]:
    steps: list[Step] = []
    if obs.netuid is None:
        if obs.lock_cost > cfg.max_lock_tao + 1e-12:
            raise BudgetError(f"subnet lock is {obs.lock_cost:.4f} TAO, above the "
                              f"{cfg.max_lock_tao} TAO cap (it decays after each registration)")
        steps.append(Step("register_subnet", obs.lock_cost + cfg.max_tip_tao,
                          f"lock {obs.lock_cost:.4f} + tip <= {cfg.max_tip_tao}"))
    if obs.netuid is None or not obs.started:
        steps.append(Step("start_call", 0.0))
    # Normally the owner hotkey (= the validator) is uid 0 of a new subnet; if not, burn-register it.
    regs = [] if obs.netuid is None or obs.validator_registered else ["validator"]
    regs += [m for m in miner_hotkeys if m not in obs.registered]
    fresh = obs.netuid is None  # a new subnet's burn starts at 0.1 TAO, over the cap
    if regs and (fresh or not burn_ok(obs.burn, cfg)) and obs.burn_half_life > cfg.burn_half_life:
        steps.append(Step("set burn_half_life", 0.0,
                          f"{obs.burn_half_life} -> {cfg.burn_half_life} blocks"))
    for m in regs:
        steps.append(Step(f"register {m}", cfg.max_burn_per_reg_tao,
                          f"burn <= {cfg.max_burn_per_reg_tao}"))
    if not obs.staked:
        steps.append(Step("add_stake", cfg.stake_tao, "on the validator hotkey"))
    return steps


def total_cost(steps: list[Step], cfg: Config) -> float:
    return sum(s.tao for s in steps) + len(steps) * cfg.fee_tao


def check_budget(steps: list[Step], balance: float, cfg: Config) -> float:
    """Worst-case total; raises BudgetError past the balance (minus the reserve) or the cap."""
    total = total_cost(steps, cfg)
    if total > cfg.budget_tao + 1e-12:
        raise BudgetError(f"plan needs up to {total:.4f} TAO, above the {cfg.budget_tao} TAO cap")
    if total + cfg.reserve_tao > balance + 1e-12:
        raise BudgetError(f"plan needs up to {total:.4f} TAO + {cfg.reserve_tao} reserve, "
                          f"{total + cfg.reserve_tao - balance:.4f} TAO short of the "
                          f"{balance:.4f} TAO balance")
    return total


def miner_kinds(hotkeys_ss58: list[str]) -> dict[str, str]:
    return {hk: DEMO_KINDS[i] if i < len(DEMO_KINDS) else "sybil"
            for i, hk in enumerate(hotkeys_ss58)}


# ---- chain I/O --------------------------------------------------------------------------

def _log(msg: str) -> None:
    print(msg, file=sys.stderr, flush=True)
    try:  # compose relays a detached run's stderr late; the file is the live log
        with open(Path(WALLET_PATH) / "testnet-deploy.log", "a", encoding="utf-8") as f:
            f.write(f"{time.strftime('%H:%M:%S', time.gmtime())} {msg}\n")
    except OSError:
        pass


def entry_cost(entry: dict) -> float:
    """TAO one recorded extrinsic took from the coldkey: its fee (tip included) always, plus the
    lock, burn or stake when it succeeded. An entry seen only on chain has no fee: lock + tip."""
    fee = entry.get("fee_tao")
    cost = float(fee) if fee is not None else 0.0
    if entry.get("success"):
        cost += sum(float(entry.get(k) or 0.0) for k in ("lock_tao", "burn_tao", "amount_tao"))
        if fee is None:
            cost += float(entry.get("tip_tao") or 0.0)
    return cost


def spent_so_far(state: dict) -> float:
    """TAO this deploy has spent across runs: the sum of the extrinsic costs testnet.json records.
    Never a balance difference, so a faucet top-up or a gift cannot raise the spend cap."""
    return sum(entry_cost(e) for e in state.get("extrinsics", []))


def remaining_cap(state: dict, cfg: Config) -> Config:
    return replace(cfg, budget_tao=cfg.budget_tao - spent_so_far(state))


def stake_done(state: dict) -> bool:
    """Only a successful add_stake counts: a failed one is recorded, and a re-run retries it."""
    return any(x.get("step") == "add_stake" and x.get("success")
               for x in state.get("extrinsics", []))


def _state_path() -> Path:
    return Path(WALLET_PATH) / "testnet.json"


def _load_state() -> dict:
    p = _state_path()
    return json.loads(p.read_text("utf-8")) if p.exists() else {"extrinsics": []}


def _save_state(state: dict) -> None:
    p = _state_path()
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=1), "utf-8")
    os.replace(tmp, p)


def _wallets(n_miners: int, create: bool):
    import bittensor as bt

    owner = bt.Wallet(OWNER, VALIDATOR_HOTKEY, path=WALLET_PATH)
    if not owner.coldkeypub_file.exists_on_device() or not owner.hotkeypub_file.exists_on_device():
        raise SystemExit(f"wallet {OWNER}/{VALIDATOR_HOTKEY} not found under {WALLET_PATH} "
                         "(mount ht/.secrets/bittensor-wallets/qs-owner read-only)")
    miners = {}
    for i in range(1, n_miners + 1):
        w = bt.Wallet(MINERS, f"miner-{i}", path=WALLET_PATH)
        if not w.hotkeypub_file.exists_on_device():
            if not create:
                miners[f"miner-{i}"] = None
                continue
            w.create_new_hotkey(use_password=False, suppress=True, on_mnemonic=lambda _m: None)
        miners[f"miner-{i}"] = w.hotkeypub.ss58_address
    return owner, miners


async def _q(client, name: str, args: list):
    from bittensor._generated import storage as st

    return await client.query(getattr(st.SubtensorModule, name), args)


async def _find_subnet(client, cold: str, vhot: str, state: dict) -> int | None:
    """Our subnet: testnet.json's netuid if the coldkey still owns it, else any subnet the
    validator hotkey is on whose owner is the coldkey."""
    candidates = ([state["netuid"]] if state.get("netuid") is not None else [])
    candidates += list(await client.read("netuids_for_hotkey", hotkey_ss58=vhot) or [])
    for netuid in candidates:
        if await _q(client, "SubnetOwner", [netuid]) == cold:
            return int(netuid)
    return None


async def observe(client, owner, miners: dict, state: dict) -> Observed:
    cold, vhot = owner.coldkeypub.ss58_address, owner.hotkeypub.ss58_address
    balance = float((await client.read("balance", coldkey_ss58=cold)).tao)
    lock = float((await client.read("subnet_registration_cost")).tao)
    netuid = await _find_subnet(client, cold, vhot, state)
    if netuid is None:
        return Observed(balance, None, False, set(), False, 0.1, 360, lock)
    hp = await client.read("subnet_hyperparameters", netuid=netuid) or {}
    first = await _q(client, "FirstEmissionBlockNumber", [netuid])
    mg = await client.subnets.metagraph(netuid, commitments=False)
    on = set(mg.hotkeys) if mg is not None else set()
    registered = {name for name, ss58 in miners.items() if ss58 and ss58 in on}
    staked = stake_done(state)
    burn = float((await client.read("burn", netuid=netuid)).tao)
    return Observed(balance, netuid, first is not None, registered, staked, burn,
                    int(hp.get("burn_half_life") or 360), lock, validator_registered=vhot in on)


async def _last_registered(client) -> int:
    from bittensor._generated import storage as st

    rows = await client.query_map(st.SubtensorModule.NetworkRegisteredAt, [])
    items = rows.items() if hasattr(rows, "items") else rows
    return max(int(v) for _k, v in items)


async def _recent_winning_tips(client, n: int = 6) -> list[dict]:
    """Tips paid by the last n subnet registrations (public; shows what a window costs)."""
    from bittensor._generated import storage as st

    rows = await client.query_map(st.SubtensorModule.NetworkRegisteredAt, [])
    items = rows.items() if hasattr(rows, "items") else rows
    blocks = sorted(int(v) for _k, v in items)[-n:]
    out = []
    for b in blocks:
        try:
            info = await client.block_info(b)
        except Exception as exc:
            _log(f"note: block {b} unreadable ({type(exc).__name__})")
            continue
        for x in info.extrinsics:
            if (x.get("call") or {}).get("call_function") == "register_network":
                out.append({"block": b, "tip_tao": int(x.get("tip") or 0) / RAO})
    return out


async def _record(client, state: dict, step: str, res, **extra) -> dict:
    """Append the extrinsic (id, block, hash, explorer link, fee) to testnet.json."""
    entry = {"step": step, "success": bool(res.success), "extrinsic_id": res.extrinsic_id,
             "block_hash": res.block_hash, "explorer_url": res.explorer_url,
             "fee_tao": float(res.fee.tao) if res.fee is not None else None, **extra}
    if res.extrinsic_id:
        blk, idx = (int(x) for x in res.extrinsic_id.split("-"))
        entry["block"] = blk
        try:
            info = await client.block_info(blk)
            entry["extrinsic_hash"] = info.extrinsics[idx].get("extrinsic_hash")
        except Exception as exc:  # the hash is a convenience; the id locates it
            _log(f"note: could not read the extrinsic hash ({type(exc).__name__})")
    state.setdefault("extrinsics", []).append(entry)
    _save_state(state)
    _log(f"{'ok' if res.success else 'FAILED'}: {step} {res.extrinsic_id or ''} "
         f"{res.message if not res.success else ''}")
    return entry


def _guard(client_balance: float, spent: float, step: Step, cfg: Config) -> None:
    """`spent` comes from the recorded costs (spent_so_far); the balance only decides the reserve."""
    if spent + step.tao + cfg.fee_tao > cfg.budget_tao + 1e-12:
        raise BudgetError(f"{step.name}: would pass the {cfg.budget_tao} TAO cap "
                          f"(spent {spent:.4f})")
    if client_balance - step.tao - cfg.fee_tao < cfg.reserve_tao - 1e-12:
        raise BudgetError(f"{step.name}: would leave less than the {cfg.reserve_tao} TAO reserve "
                          f"(balance {client_balance:.4f})")


async def _register_subnet(client, owner, cfg: Config, state: dict, balance) -> int:
    """Sign ahead, send when the head is the block before the window opens. Tip per window."""
    import bittensor as bt

    call = await client.compose(bt.calls.SubtensorModule.register_network(
        hotkey=owner.hotkeypub.ss58_address))
    cold = owner.coldkey  # loads the key file (never printed)
    for attempt in range(cfg.windows):
        tip = tip_for_attempt(attempt, cfg)
        last = await _last_registered(client)
        open_at = next_window(last, NETWORK_RATE_LIMIT, await client.block())
        _log(f"window {attempt + 1}/{cfg.windows}: opens at block {open_at} (last registration "
             f"{last}); tip {tip} TAO")
        unsigned = None
        while True:  # poll the head (a stalled subscription would wait forever)
            try:
                head = await asyncio.wait_for(client.block(), 20)
            except Exception as exc:
                _log(f"head read failed ({type(exc).__name__}); retrying")
                await asyncio.sleep(2.0)
                continue
            if head >= open_at - 3 and unsigned is None:
                # sign ahead: nonce and era from a block just before the window
                unsigned = await client.prepare_call(call, address=cold.ss58_address,
                                                      tip=int(tip * RAO), period=32)
                sig = cold.sign(unsigned.payload)
                _log(f"signed at head {head}")
            if head >= open_at - 1 and unsigned is not None:
                break
            await asyncio.sleep(2.0 if head >= open_at - 5 else 30.0)
        _log(f"head {head}: sending")
        lock = float((await client.read("subnet_registration_cost")).tao)
        if lock > cfg.max_lock_tao + 1e-12:
            _log(f"lock rose to {lock} TAO (someone registered first); waiting for the next window")
            continue
        bal = await balance()
        _guard(bal, spent_so_far(state), Step("register_subnet", lock + tip), cfg)
        try:
            res = await asyncio.wait_for(client.submit_signature(
                unsigned, sig, wait_for_inclusion=True, wait_for_finalization=False), 120)
        except Exception as exc:  # pool rejection or dropped: someone else took the window
            _log(f"window lost or unconfirmed ({type(exc).__name__}: {str(exc)[:160]})")
            await asyncio.sleep(24.0)
            found = await _find_subnet(client, cold.ss58_address, owner.hotkeypub.ss58_address,
                                       state)
            if found is not None:  # it landed after all (the mortal era ends 32 blocks on)
                state["netuid"] = found
                state.setdefault("extrinsics", []).append(
                    {"step": "register_subnet", "success": True, "netuid": found, "tip_tao": tip,
                     "lock_tao": lock, "note": "inclusion seen on chain, not by the client"})
                _save_state(state)
                return found
            continue
        entry = await _record(client, state, "register_subnet", res, tip_tao=tip, lock_tao=lock)
        if not res.success:
            raise RuntimeError(f"register_network failed on chain: {res.message}")
        netuid = None
        for ev in res.events or []:
            d = ev if isinstance(ev, dict) else getattr(ev, "__dict__", {})
            if "NetworkAdded" in json.dumps(d, default=str):
                attrs = d.get("attributes") or d.get("data") or []
                if isinstance(attrs, (list, tuple)) and attrs:
                    netuid = int(attrs[0])
                elif isinstance(attrs, dict):
                    netuid = int(attrs.get("netuid", attrs.get("0")))
        if netuid is None:  # fall back to the chain: the subnet the validator hotkey owns
            netuid = await _find_subnet(client, cold.ss58_address, owner.hotkeypub.ss58_address,
                                        state)
        if netuid is None:
            raise RuntimeError("registered, but could not find the netuid; see testnet.json")
        entry["netuid"] = netuid
        state["netuid"] = netuid
        _save_state(state)
        _log(f"netuid={netuid}")
        return netuid
    raise RuntimeError(f"no subnet registration window won in {cfg.windows} tries")


async def _retry(client, intent, wallet, what: str, state: dict, tries: int = 40):
    res = None
    for _ in range(tries):
        res = await client.execute(intent, wallet)
        if res.success:
            await _record(client, state, what, res)
            return res
        _log(f"retry {what}: {res.message}")
        await asyncio.sleep(12.0)
    await _record(client, state, what, res)
    raise RuntimeError(f"{what} never succeeded: {res.message}")


async def deploy(n_miners: int, network: str, cfg: Config, dry_run: bool) -> dict:
    import bittensor as bt

    owner, miners = _wallets(n_miners, create=not dry_run)
    state = _load_state()
    async with bt.Client(network) as client:
        cold = owner.coldkeypub.ss58_address

        async def balance() -> float:
            return float((await client.read("balance", coldkey_ss58=cold)).tao)

        obs = await observe(client, owner, miners, state)
        steps = plan_steps(obs, cfg, list(miners))
        total = total_cost(steps, cfg)
        plan = {
            "network": network, "coldkey": cold, "validator_hotkey": owner.hotkeypub.ss58_address,
            "balance_tao": obs.balance, "netuid": obs.netuid, "lock_cost_tao": obs.lock_cost,
            "burn_tao": obs.burn, "steps": [asdict(s) for s in steps],
            "worst_case_total_tao": round(total, 6), "reserve_tao": cfg.reserve_tao,
            "fits": total + cfg.reserve_tao <= obs.balance and total <= cfg.budget_tao,
        }
        if obs.netuid is None:
            last = await _last_registered(client)
            head = await client.block()
            plan["head_block"] = head
            plan["next_registration_window_block"] = next_window(last, NETWORK_RATE_LIMIT, head)
            plan["recent_winning_tips"] = await _recent_winning_tips(client)
            plan["tips_by_window_tao"] = [tip_for_attempt(i, cfg) for i in range(cfg.windows)]
        if dry_run:
            return plan
        check_budget(steps, obs.balance, remaining_cap(state, cfg))
        start = obs.balance
        netuid = obs.netuid
        # One step at a time, re-observing the chain after each: a step that turned out not to
        # be needed (or a new one, e.g. the validator hotkey missing) is planned from the facts.
        for _ in range(60):
            obs = await observe(client, owner, miners, state)
            steps = plan_steps(obs, cfg, list(miners))
            if not steps:
                break
            netuid = obs.netuid if obs.netuid is not None else netuid
            step = steps[0]
            b = obs.balance
            _guard(b, spent_so_far(state), step, cfg)
            _log(f"step: {step.name} ({step.note or 'no spend'}); balance {b:.6f}")
            if step.name == "register_subnet":
                netuid = await _register_subnet(client, owner, cfg, state, balance)
            elif step.name == "start_call":
                await _retry(client, bt.StartCall(netuid=netuid), owner, "start_call", state)
            elif step.name == "set burn_half_life":
                await _retry(client, bt.SetHyperparameter(netuid=netuid, name="burn_half_life",
                                                          value=cfg.burn_half_life),
                             owner, "set burn_half_life", state)
            elif step.name.startswith("register "):
                name = step.name.split(" ", 1)[1]
                hotkey = owner.hotkeypub.ss58_address if name == "validator" else miners[name]
                for _ in range(600):  # wait for the burn to decay under the cap
                    burn = float((await client.read("burn", netuid=netuid)).tao)
                    if burn_ok(burn, cfg):
                        break
                    await asyncio.sleep(12.0)
                else:
                    raise BudgetError(f"burn stayed at {burn} TAO, above the cap")
                call = bt.calls.SubtensorModule.burned_register(netuid=netuid, hotkey=hotkey)
                res = await client.submit_call(call, owner, shielded=False)
                await _record(client, state, step.name, res, burn_tao=burn)
                res.raise_for_failure()
            elif step.name == "add_stake":
                res = await client.execute(bt.AddStake(
                    hotkey_ss58=owner.hotkeypub.ss58_address, netuid=netuid,
                    amount_tao=cfg.stake_tao, slippage_protection=False), owner)
                await _record(client, state, "add_stake", res, amount_tao=cfg.stake_tao)
                res.raise_for_failure()
        else:
            raise RuntimeError("deploy did not converge in 60 steps; see testnet.json")
        end = await balance()

    miner_ss58 = [miners[f"miner-{i}"] for i in range(1, n_miners + 1)]
    state.update({"netuid": netuid, "network": network, "coldkey": cold,
                  "validator_hotkey": owner.hotkeypub.ss58_address,
                  "miner_hotkeys": miner_ss58, "updated": time.strftime("%Y-%m-%dT%H:%M:%SZ",
                                                                        time.gmtime())})
    _save_state(state)
    (Path(WALLET_PATH) / "miner_kinds.json").write_text(json.dumps(miner_kinds(miner_ss58),
                                                                   indent=1))
    return {"netuid": netuid, "validator_hotkey": owner.hotkeypub.ss58_address,
            "miner_hotkeys": miner_ss58, "spent_tao": round(spent_so_far(state), 9),
            "balance_change_tao": round(end - start, 9),
            "balance_tao": end}


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--dry-run", action="store_true", help="print the plan and costs; send nothing")
    p.add_argument("--miners", type=int, default=9)
    p.add_argument("--network", default=os.environ.get("QS_NETWORK", "test"))
    p.add_argument("--stake-tao", type=float, default=Config.stake_tao)
    p.add_argument("--tip-tao", type=float, default=Config.tip_tao)
    p.add_argument("--max-tip-tao", type=float, default=Config.max_tip_tao)
    p.add_argument("--windows", type=int, default=Config.windows)
    args = p.parse_args()
    if args.network.startswith("ws://"):
        raise SystemExit("testnet_deploy is for testnet; use localnet_bootstrap.py locally")
    cfg = Config(stake_tao=args.stake_tao, tip_tao=args.tip_tao, max_tip_tao=args.max_tip_tao,
                 windows=args.windows)
    Path(WALLET_PATH).mkdir(parents=True, exist_ok=True)
    out = asyncio.run(deploy(args.miners, args.network, cfg, args.dry_run))
    print(json.dumps(out, indent=1, default=str))


if __name__ == "__main__":
    main()
