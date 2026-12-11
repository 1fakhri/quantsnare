"""`quantsnare` command line.

  quantsnare validator [--once]          the round loop (refuses missing or example secrets)
  quantsnare miner --kind K [--hotkey H] [--port P]
                                         one miner: reference | always_clean | copier | sybil | lookup
  quantsnare miners                      local demo: every hotkey of QS_WALLET_NAME that the
                                         kinds file labels, one uvicorn app each on
                                         QS_PORT, QS_PORT+1, ... in this one process
  quantsnare verify --round N            recompute the revealed plan's sha256 and compare it
                                         with the validator's on-chain commitment
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import logging
import re
import socket
import sys
from dataclasses import asdict, dataclass
from pathlib import Path

import httpx

from .config import WALLETS_DIR, Settings, load_settings

log = logging.getLogger("quantsnare.cli")

SERVE_RETRIES = 6
SERVE_RETRY_S = 20.0
MAX_DOC_BYTES = 2_000_000


# ---- verify -----------------------------------------------------------------------------

async def verify_round(round_id: int, *, base_url: str, chain, http: httpx.AsyncClient) -> int:
    """Print MATCH (0) or MISMATCH (1); 2 when the round is missing or not revealed."""
    url = f"{base_url.rstrip('/')}/rounds/{round_id}.json"
    try:
        resp = await http.get(url, timeout=15.0)
    except httpx.HTTPError as exc:
        print(f"round {round_id}: could not fetch {url} ({type(exc).__name__})")
        return 2
    if resp.status_code != 200 or len(resp.content) > MAX_DOC_BYTES:
        print(f"round {round_id}: {url} returned HTTP {resp.status_code}")
        return 2
    doc = resp.json()
    if doc.get("status") != "revealed" or "plan" not in doc:
        print(f"round {round_id}: not revealed yet (status {doc.get('status')!r})")
        return 2
    canon = json.dumps(doc["plan"], sort_keys=True, separators=(",", ":")).encode()
    recomputed = hashlib.sha256(canon).hexdigest()
    block = doc.get("plan_commit_block")
    try:
        onchain = await chain.read_plan_commitment(doc["netuid"], doc["validator_ss58"],
                                                   block=block)
        where = f"block {block}"
    except Exception as exc:  # state at that block pruned on this node
        print(f"note: state at block {block} unavailable ({type(exc).__name__}); "
              "comparing with the current commitment")
        onchain = await chain.read_plan_commitment(doc["netuid"], doc["validator_ss58"])
        where = "chain head"
    ok = onchain == recomputed and doc["plan"].get("round_id") == round_id
    print(f"round      {round_id}")
    print(f"validator  {doc['validator_ss58']} (netuid {doc['netuid']})")
    print(f"plan sha256 (recomputed) {recomputed}")
    print(f"on-chain commitment ({where}) {onchain}")
    print("MATCH" if ok else "MISMATCH")
    return 0 if ok else 1


# ---- miners -----------------------------------------------------------------------------

@dataclass(frozen=True)
class MinerSpec:
    kind: str
    hotkey: str  # wallet hotkey name
    port: int


def build_strategy(kind: str, settings: Settings):
    from .miner.adversaries import strategy_for

    if kind in ("reference", "sybil"):
        path = settings.reference_secret_path
        if kind == "sybil" and path == Settings.model_fields["reference_secret_path"].default:
            path = f"{WALLETS_DIR}/sybil.secret"  # sybils share one secret, never the reference's
        return strategy_for(kind, secret_path=path)
    if kind == "copier":
        if not settings.copier_source_url:
            raise SystemExit("copier needs QS_COPIER_SOURCE_URL or BLOB_BASE_URL")
        return strategy_for(kind, source_url=settings.copier_source_url)
    return strategy_for(kind)


def container_ip() -> str:
    return socket.gethostbyname(socket.gethostname())


def demo_specs(settings: Settings) -> list[MinerSpec]:
    """Hotkeys of QS_WALLET_NAME labelled in the kinds file, in natural name order."""
    import bittensor as bt

    kinds = json.loads(Path(settings.miner_kinds_path).read_text("utf-8"))
    hk_dir = Path(WALLETS_DIR) / settings.wallet_name / "hotkeys"
    names = sorted((p.name for p in hk_dir.iterdir() if p.is_file() and not p.name.endswith(".txt")),
                   key=lambda s: [int(t) if t.isdigit() else t for t in re.split(r"(\d+)", s)])
    specs = []
    for name in names:
        ss58 = bt.Wallet(settings.wallet_name, name).hotkeypub.ss58_address
        if ss58 in kinds:
            specs.append(MinerSpec(kinds[ss58], name, settings.port + len(specs)))
    return specs


async def _serve_axon(chain, netuid: int, wallet, ip: str, port: int) -> None:
    for attempt in range(SERVE_RETRIES):
        try:
            current = {n.hotkey: (n.ip, n.port) for n in await chain.miners(netuid)}
            if current.get(wallet.hotkey.ss58_address) == (ip, port):
                log.info("axon %s:%d already on chain", ip, port)
                return
            ok, msg = await chain.serve_axon(netuid, ip, port, wallet)
        except Exception as exc:
            ok, msg = False, f"{type(exc).__name__}: {exc}"[:200]
        if ok:
            log.info("served axon %s:%d", ip, port)
            return
        log.warning("serve_axon %s:%d failed (%s); retry %d/%d", ip, port, msg[:160],
                    attempt + 1, SERVE_RETRIES)
        await asyncio.sleep(SERVE_RETRY_S)
    log.error("could not serve axon %s:%d; validators cannot reach this miner", ip, port)


async def serve_miners(settings: Settings, specs: list[MinerSpec], *, ip: str | None = None) -> None:
    import bittensor as bt
    import uvicorn

    from .auth import SqliteNonceStore
    from .chain import Chain
    from .miner.server import MetagraphPermitCheck, make_miner_app

    if not specs:
        raise SystemExit("no miners to serve")
    ip = ip or settings.public_ip or container_ip()
    wallets = {s.hotkey: bt.Wallet(settings.wallet_name, s.hotkey) for s in specs}
    chain = Chain(next(iter(wallets.values())))
    await chain.connect(settings.network)
    permit = MetagraphPermitCheck(chain, settings.netuid, settings.min_validator_stake)
    servers = []
    for s in specs:
        ss58 = wallets[s.hotkey].hotkey.ss58_address
        state_dir = Path(WALLETS_DIR) / ss58
        state_dir.mkdir(parents=True, exist_ok=True)
        app = make_miner_app(build_strategy(s.kind, settings), ss58, permit,
                             SqliteNonceStore(str(state_dir / "nonces.sqlite")))
        servers.append(uvicorn.Server(uvicorn.Config(app, host="0.0.0.0", port=s.port,
                                                     log_level="warning")))
        log.info("miner %s (%s) %s on %s:%d", s.hotkey, s.kind, ss58, ip, s.port)

    async def announce():
        for s in specs:  # sequential: one extrinsic at a time
            await _serve_axon(chain, settings.netuid, wallets[s.hotkey], ip, s.port)

    try:
        await asyncio.gather(announce(), *(srv.serve() for srv in servers))
    finally:
        await chain.close()


# ---- validator --------------------------------------------------------------------------

async def run_validator(once: bool) -> None:
    import bittensor as bt

    from . import openrouter
    from .chain import Chain
    from .mutations import load_families
    from .store import Store
    from .validator import Validator

    settings = load_settings("validator")
    wallet = bt.Wallet(settings.wallet_name, settings.hotkey)
    chain = Chain(wallet)
    await chain.connect(settings.network)
    async with httpx.AsyncClient() as http:
        store = Store(settings.blob_rw_token, network=settings.network, netuid=settings.netuid,
                      validator_ss58=wallet.hotkey.ss58_address, base_url=settings.blob_base_url,
                      http=http)
        v = Validator(settings, chain, openrouter, load_families(include_withheld=True), store,
                      http, state_path=f"{WALLETS_DIR}/{settings.wallet_name}-state.json")
        try:
            if not once:
                await v.run_forever()
                return
            out = await v.run_round()
            print(json.dumps({
                "round_id": out.round_id, "status": out.status, "cost_usd": round(out.cost_usd, 6),
                "headline": asdict(out.headline) if out.headline else None,
                "unavailable": sorted(out.unavailable), "weights_set": out.weights_set,
                "miners": [{"hotkey": hk, "kind": out.kinds.get(hk, "external"),
                            "score": round(s, 4), "ema": round(out.ema.get(hk, 0.0), 4)}
                           for hk, s in out.scores.items()],
            }, indent=2))
        finally:
            await chain.close()


async def run_verify(round_id: int) -> int:
    from .chain import Chain

    settings = Settings()
    if not settings.blob_base_url:
        raise SystemExit("BLOB_BASE_URL is required")
    chain = Chain(None)
    await chain.connect(settings.network)
    try:
        async with httpx.AsyncClient() as http:
            return await verify_round(round_id, base_url=settings.blob_base_url, chain=chain,
                                      http=http)
    finally:
        await chain.close()


def main(argv: list[str] | None = None) -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    p = argparse.ArgumentParser(prog="quantsnare")
    sub = p.add_subparsers(dest="cmd", required=True)
    pv = sub.add_parser("validator", help="run the validator round loop")
    pv.add_argument("--once", action="store_true", help="run a single round and print a summary")
    pm = sub.add_parser("miner", help="run one miner")
    pm.add_argument("--kind", choices=["reference", "always_clean", "copier", "sybil", "lookup"])
    pm.add_argument("--hotkey", help="wallet hotkey name (default QS_HOTKEY)")
    pm.add_argument("--port", type=int, help="listen port (default QS_PORT)")
    sub.add_parser("miners", help="local demo: serve every labelled hotkey in one process")
    pf = sub.add_parser("verify", help="check a revealed round against the chain")
    pf.add_argument("--round", type=int, required=True, dest="round_id")
    args = p.parse_args(argv)

    if args.cmd == "validator":
        asyncio.run(run_validator(args.once))
    elif args.cmd == "miner":
        settings = load_settings("miner")
        kind = args.kind or settings.miner_kind
        if not kind:
            raise SystemExit("--kind or QS_MINER_KIND is required")
        spec = MinerSpec(kind, args.hotkey or settings.hotkey, args.port or settings.port)
        asyncio.run(serve_miners(settings, [spec]))
    elif args.cmd == "miners":
        settings = load_settings("miner")
        asyncio.run(serve_miners(settings, demo_specs(settings)))
    elif args.cmd == "verify":
        sys.exit(asyncio.run(run_verify(args.round_id)))


if __name__ == "__main__":
    main()
