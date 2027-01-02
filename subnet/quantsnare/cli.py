"""`quantsnare` command line.

  quantsnare validator [--once]          the round loop (refuses missing or example secrets)
  quantsnare miner --kind K [--hotkey H] [--port P]
                                         one miner: reference | always_clean | copier | sybil | lookup
  quantsnare miners                      local demo: every hotkey of QS_WALLET_NAME that the
                                         kinds file labels, one uvicorn app each on
                                         QS_PORT, QS_PORT+1, ... in this one process
  quantsnare verify --round N [--validator SS58] [--base-url URL]
                                         recompute the revealed plan's sha256 and compare it
                                         with the validator's on-chain commitment; the round
                                         document is read through the site proxy
                                         (https://quantsnare.vercel.app/data) by default
  quantsnare rescore --from N [--to M] [--base-url URL]
                                         recompute every score, headline, moving average and
                                         weight of revealed rounds N to M from their public
                                         documents; needs no chain access
  quantsnare blob-selftest               one PUT, public GET and delete of _selftest/<random>.json
                                         (manual only; charged to the 30-day write budget)
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import logging
import os
import re
import socket
import sys
from dataclasses import asdict, dataclass
from pathlib import Path

import httpx

from .axon_policy import AxonPolicy
from .config import SITE_DATA_URL, WALLETS_DIR, Settings, is_local_chain_endpoint, load_settings
from .rescore import Malformed, check_round
from .store import MAX_ROUNDS
from .untrusted import NO_COMPRESSION, BodyRefused, miner_client, printable, read_body

log = logging.getLogger("quantsnare.cli")

SERVE_RETRIES = 6
SERVE_RETRY_S = 20.0
MAX_DOC_BYTES = 2_000_000
# Waiting out "not revealed yet": the site proxy serves a round only once its cached index lists
# it revealed, and the validator's revalidate ping expires that cache at the reveal and again ~65 s
# later (web/lib/data.ts). 90 s covers the second expiry (and a direct store read's 60 s CDN TTL).
VERIFY_WAIT_S = 90.0
VERIFY_POLL_S = 10.0


# ---- verify -----------------------------------------------------------------------------

async def _fetch_json(http: httpx.AsyncClient, url: str) -> tuple[int, object, str]:
    """(status code, parsed JSON or None, note). Network errors count as status 0. The size cap
    is enforced while reading, so an oversized document is never held in memory."""
    try:
        async with http.stream("GET", url, timeout=15.0, headers=NO_COMPRESSION) as resp:
            if resp.status_code != 200:
                return resp.status_code, None, f"HTTP {resp.status_code}"
            body = await read_body(resp, MAX_DOC_BYTES, allow_gzip=True)
    except BodyRefused as exc:
        return 200, None, str(exc)
    except httpx.HTTPError as exc:
        return 0, None, f"unreachable ({type(exc).__name__})"
    try:
        return 200, json.loads(body), ""
    except (ValueError, RecursionError):  # not JSON, or nested absurdly deep
        return 200, None, "not JSON"


def _revealed_fields(doc: dict) -> tuple[dict, int, str, int]:
    """(plan, netuid, validator_ss58, plan_commit_block); TypeError if any is missing or mistyped."""
    plan, netuid = doc.get("plan"), doc.get("netuid")
    validator, block = doc.get("validator_ss58"), doc.get("plan_commit_block")
    if not isinstance(plan, dict):
        raise TypeError("plan is not an object")
    if type(netuid) is not int or type(block) is not int:
        raise TypeError("netuid / plan_commit_block is not an integer")
    if not isinstance(validator, str) or not validator:
        raise TypeError("validator_ss58 is missing")
    return plan, netuid, validator, block


async def _not_servable(http: httpx.AsyncClient, base: str,
                        round_id: int) -> tuple[str, bool] | None:
    """After a 404, read index.json once: (why waiting for this round would not help, whether a
    mirror could serve it), or None (it may still be revealed soon, or the index is unreadable).

    The site proxy serves a round only while its cached index lists it revealed, and the index
    keeps the last MAX_ROUNDS (50): an id below the oldest listed one has left the window, an id
    the index already lists revealed is waiting on the site cache, and an id listed failed or
    paused_credit, or missing inside the window, will never be revealed (review N2). Only a
    sealed id, or one newer than the newest listed, is worth the wait."""
    _status, index, _note = await _fetch_json(http, f"{base}/index.json")
    rounds = index.get("rounds") if isinstance(index, dict) else None
    if not isinstance(rounds, list):
        return None
    listed = {r.get("id"): r.get("status") for r in rounds
              if isinstance(r, dict) and type(r.get("id")) is int}
    if not listed:
        return None
    oldest, newest = min(listed), max(listed)
    if round_id < oldest:
        return (f"outside the site's window: it serves only the last {MAX_ROUNDS} rounds "
                f"(now {oldest}-{newest})"), True
    if round_id > newest:
        return None
    status = listed.get(round_id)
    if status == "revealed":
        return ("listed as revealed but not served yet (not yet in the site cache); try again "
                "in a few minutes"), True
    if status == "sealed":
        return None
    return (f"was not revealed (status {printable(status or 'not listed')})", False)


async def verify_round(round_id: int, *, base_url: str, chain, http: httpx.AsyncClient,
                       validator: str | None = None, wait_s: float = VERIFY_WAIT_S,
                       poll_s: float = VERIFY_POLL_S) -> int:
    """MATCH (exit 0), MISMATCH (1), or 2: not revealed, unreachable, malformed, or UNVERIFIABLE.

    The current on-chain commitment is read first: it decides (MATCH only if its commit block
    equals the document's plan_commit_block and the hashes are equal) when it is from that
    block. Otherwise (a newer round replaced it) the chain state at plan_commit_block is read;
    a node that pruned that state gives UNVERIFIABLE, never MISMATCH. `validator`, if given,
    must equal the document's validator_ss58. "Not revealed yet" is retried for up to `wait_s`
    (the site proxy and the Blob CDN cache documents).
    """
    base = base_url.rstrip("/")
    url = f"{base}/rounds/{round_id}.json"
    loop = asyncio.get_running_loop()
    end = loop.time() + wait_s
    index_read = False
    while True:
        status, doc, note = await _fetch_json(http, url)
        if isinstance(doc, dict) and doc.get("status") == "revealed" and "plan" in doc:
            break
        if status == 503:  # the site proxy's feed_unavailable: waiting would not help
            print(f"round {round_id}: site feed unavailable (HTTP 503) at {url}; try again later")
            return 2
        if status == 404 and not index_read:
            index_read = True
            found = await _not_servable(http, base, round_id)
            if found:
                reason, mirror = found
                if mirror:
                    print(f"round {round_id}: {reason}")
                    print("to verify it, pass --base-url (or QS_VERIFY_BASE_URL) with a mirror of "
                          "the validator's documents")
                else:
                    print(f"round {round_id} {reason}: there is nothing to verify")
                return 2
        if loop.time() >= end:
            what = f"status {printable(repr(doc.get('status')))}" if isinstance(doc, dict) else note
            print(f"round {round_id}: not revealed yet ({what}) at {url}")
            return 2
        await asyncio.sleep(min(poll_s, max(0.0, end - loop.time())))

    try:
        plan, netuid, doc_validator, block = _revealed_fields(doc)
        canon = json.dumps(plan, sort_keys=True, separators=(",", ":")).encode()
    except (ValueError, TypeError) as exc:
        print(f"round {round_id}: malformed round document at {url} ({printable(exc)})")
        return 2
    recomputed = hashlib.sha256(canon).hexdigest()
    print(f"round      {round_id}")
    shown = printable(doc_validator)  # from the document: must not be able to forge a result line
    print(f"validator  {shown} (netuid {netuid}), plan committed at block {block}")
    if validator is not None and validator != doc_validator:
        print(f"expected validator {validator}, but the document is signed off by "
              f"{shown}")
        print("MISMATCH")
        return 1
    print(f"plan sha256 (recomputed) {recomputed}")
    if plan.get("round_id") != round_id:
        print(f"the stored plan is for round {printable(repr(plan.get('round_id')))}")
        print("MISMATCH")
        return 1

    try:
        current, current_block = await chain.plan_commitment(netuid, doc_validator)
    except Exception as exc:
        current, current_block = None, None
        print(f"note: could not read the current commitment ({type(exc).__name__})")
    if current is not None:
        print(f"on-chain commitment (current, committed at block {current_block}) {current}")
        if current_block == block:
            ok = current == recomputed
            print("MATCH" if ok else "MISMATCH")
            return 0 if ok else 1
        print(f"note: the current commitment is from another block; reading state at block "
              f"{block}")
    try:
        at_block, _committed = await chain.plan_commitment(netuid, doc_validator, block=block)
    except Exception:
        at_block = None
    if at_block is None:
        print("UNVERIFIABLE (chain state pruned; verify the latest round)")
        return 2
    print(f"on-chain commitment (state at block {block}) {at_block}")
    ok = at_block == recomputed
    print("MATCH" if ok else "MISMATCH")
    return 0 if ok else 1


# ---- rescore ----------------------------------------------------------------------------

async def rescore_rounds(first: int, last: int, *, base_url: str, http: httpx.AsyncClient,
                         pause_s: float = 0.0) -> int:
    """Re-score revealed rounds first..last. 0: everything was checked and matches, 1: something differs,
    2: nothing differs, but something could not be checked (each is named).

    A moving average needs the revealed round before, so rounds before `first` are read back to one. Only
    the index can say that a round failed (the site answers 404 for a failed round too). A failed round
    scores nobody and is passed over; after any other round that can't be read, the next one's averages
    stay unchecked. Averages start at 0 in the first round of all and in the first one on the chain that the
    index names, once every round before it was read and none was on that chain. A round that merely claims
    another chain or validator doesn't get that excuse."""
    base = base_url.rstrip("/")
    _status, index, _note = await _fetch_json(http, f"{base}/index.json")
    rows = index.get("rounds") if isinstance(index, dict) else None
    listed = {r["id"]: r.get("status") for r in (rows if isinstance(rows, list) else [])
              if isinstance(r, dict) and type(r.get("id")) is int}

    async def read(n: int) -> tuple[dict | None, bool, str]:
        """(the revealed document or None, whether the round failed, why there is none)"""
        status, doc, note = await _fetch_json(http, f"{base}/rounds/{n}.json")
        await asyncio.sleep(pause_s)
        state = doc.get("status") if isinstance(doc, dict) else None
        if state == "revealed":
            return (doc, False, "") if doc.get("id") == n else (None, False, "document of another round")
        if (status == 404 or state is not None) and listed.get(n) in ("failed", "paused_credit"):
            return None, True, ""
        return None, False, note or f"status {state!r}"

    def source(doc: dict) -> tuple:
        return tuple(doc.get(k) for k in ("network", "netuid", "validator_ss58"))

    current = source(index)[:2] if isinstance(index, dict) else None  # it names no validator
    shown: tuple | None = None

    # (the last revealed round, whether rounds after it were unreadable)
    async def read_back(n: int, chain: tuple | None = None) -> tuple[dict | None, bool]:
        """(the newest revealed round up to n, on `chain` if given; whether a round on the way was unreadable)"""
        for i in range(n, 0, -1):
            doc, failed, _why = await read(i)
            if doc is not None and chain in (None, source(doc)[:2]):
                return doc, False
            if doc is None and not failed:
                return None, True
        return None, False

    prev, lost = await read_back(first - 1)

    checked = differing = partly = unread = 0
    for n in range(first, last + 1):
        doc, failed, why = await read(n)
        if doc is None:
            print(f"round {n}: " + ("failed, nobody was scored" if failed
                                    else f"NOT CHECKED ({printable(why)})"))
            unread += not failed
            lost = lost or not failed
            continue
        if prev is not None and source(prev)[:2] != source(doc)[:2] == current:
            prev, lost = await read_back(n - 1, current)  # one odd round between must not reset the averages
        moved = prev is not None and source(prev) != source(doc)
        begins = not lost and prev is None
        if source(doc) != shown:
            shown = source(doc)
            print("network {}, netuid {}, validator {}".format(*(printable(str(x))[:60] for x in shown)))
        try:
            res = check_round(doc, None if lost or moved else prev, first=begins)
        except Malformed as exc:
            unread += 1
            lost = True
            print(f"round {n}: NOT CHECKED (malformed document: {exc})")
            continue
        if begins:
            res.notes.append("the first round by this validator on this chain: averages start at 0")
        checked += 1
        differing += bool(res.bad)
        partly += bool(res.unchecked and not res.bad)
        print(f"round {n}: " + ("MISMATCH" if res.bad else f"MATCH  {', '.join(res.did)}"))
        for line in [*res.bad[:20], *(f"NOT CHECKED: {u}" for u in res.unchecked),
                     *(f"note: {x}" for x in res.notes)]:
            print(f"  {line}")
        prev, lost = doc, False
    print(f"{checked - differing} of {checked} rounds match"
          + (f", {partly} of them only in part" if partly else "")
          + (f"; {unread} could not be checked" if unread else ""))
    return 1 if differing else 2 if unread or partly or not checked else 0


async def run_rescore(first: int, last: int | None, base_url: str | None = None) -> int:
    base = (base_url or Settings().verify_base_url or SITE_DATA_URL).strip()
    async with httpx.AsyncClient() as http:
        # the site allows 120 reads a minute per IP
        return await rescore_rounds(first, first if last is None else last, base_url=base, http=http,
                                    pause_s=0.5)


# ---- miners -----------------------------------------------------------------------------

@dataclass(frozen=True)
class MinerSpec:
    kind: str
    hotkey: str  # wallet hotkey name
    port: int


def build_strategy(kind: str, settings: Settings):
    from .miner.adversaries import strategy_for

    if kind == "reference":
        return strategy_for(kind, secret_path=settings.reference_secret_path)
    if kind == "sybil":
        same = (os.path.realpath(settings.sybil_secret_path)
                == os.path.realpath(settings.reference_secret_path))
        if same:
            raise SystemExit("QS_SYBIL_SECRET_PATH must differ from QS_REFERENCE_SECRET_PATH: "
                             "a Sybil holding the reference secret would copy its suite")
        return strategy_for(kind, secret_path=settings.sybil_secret_path)
    if kind == "copier":
        if not settings.copier_source_url:
            raise SystemExit("copier needs QS_COPIER_SOURCE_URL or BLOB_BASE_URL")
        return strategy_for(kind, source_url=settings.copier_source_url)
    return strategy_for(kind)


def container_ip() -> str:
    return socket.gethostbyname(socket.gethostname())


def advertised_ip(settings: Settings, port: int) -> str:
    """The address to publish on chain: QS_PUBLIC_IP, or this container's own on the local chain.
    On a public network the fallback would be a private address that no validator dials, so the
    miner refuses to start instead of running unreachable."""
    if is_local_chain_endpoint(settings.network):
        return settings.public_ip or container_ip()
    if not settings.public_ip:
        raise SystemExit("QS_PUBLIC_IP is required on a public network: set it to the public IPv4 "
                         "address validators can reach this miner on")
    if not AxonPolicy(allow_private=False).allows(settings.public_ip, port):
        log.warning("QS_PUBLIC_IP %s is not a public address: the validator skips this miner "
                    "unless its operator allowlisted it (QS_AXON_ALLOW)", settings.public_ip)
    return settings.public_ip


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


async def serve_miners(settings: Settings, specs: list[MinerSpec], *, ip: str | None = None,
                       stop: asyncio.Event | None = None) -> None:
    """Serve until killed, or until `stop` is set (graceful uvicorn shutdown)."""
    import bittensor as bt
    import uvicorn

    from .auth import SqliteNonceStore
    from .chain import Chain
    from .miner.server import MetagraphPermitCheck, make_miner_app, server_config

    if not specs:
        raise SystemExit("no miners to serve")
    ip = ip or advertised_ip(settings, specs[0].port)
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
        servers.append(uvicorn.Server(server_config(app, s.port)))
        log.info("miner %s (%s) %s on %s:%d", s.hotkey, s.kind, ss58, ip, s.port)

    async def announce():
        for s in specs:  # sequential: one extrinsic at a time
            await _serve_axon(chain, settings.netuid, wallets[s.hotkey], ip, s.port)

    async def watch_stop():
        if stop is not None:
            await stop.wait()
            for srv in servers:
                srv.should_exit = True

    announcer = asyncio.create_task(announce())
    try:
        await asyncio.gather(watch_stop(), *(srv.serve() for srv in servers))
    finally:
        announcer.cancel()
        await asyncio.gather(announcer, return_exceptions=True)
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
    async with miner_client() as http:
        store = Store(settings.blob_rw_token, network=settings.network, netuid=settings.netuid,
                      validator_ss58=wallet.hotkey.ss58_address, base_url=settings.blob_base_url,
                      http=http, revalidate_url=settings.web_revalidate_url,
                      revalidate_secret=settings.revalidate_secret)
        v = Validator(settings, chain, openrouter, load_families(include_withheld=True), store,
                      http, state_path=state_path(settings))
        try:
            if not once:
                await v.run_forever()
                return
            out = await v.run_round()
            print(json.dumps({
                "round_id": out.round_id, "status": out.status, "cost_usd": round(out.cost_usd, 6),
                "spend": out.spend, "unprobed": sorted(out.unprobed), "health": out.health,
                "headline": asdict(out.headline) if out.headline else None,
                "unavailable": sorted(out.unavailable), "weights_set": out.weights_set,
                "miners": [{"hotkey": hk, "kind": out.kinds.get(hk, "external"),
                            "score": round(s, 4), "ema": round(out.ema.get(hk, 0.0), 4)}
                           for hk, s in out.scores.items()],
            }, indent=2))
        finally:
            await chain.close()


def state_path(settings: Settings) -> str:
    return f"{WALLETS_DIR}/{settings.wallet_name}-state.json"


async def run_blob_selftest() -> int:
    """Manual check of the Blob API: PUT, public GET, delete (2 budgeted calls)."""
    import secrets
    import time

    from .store import BlobBudgetExhausted, BlobClient, WriteBudget
    from .validator import ValidatorState

    settings = load_settings("validator")
    state = ValidatorState(Path(state_path(settings)))
    budget = WriteBudget(settings.blob_max_writes_30d, state.blob_writes, on_change=state.save)
    base = settings.blob_base_url.rstrip("/")
    name = f"_selftest/{secrets.token_hex(6)}.json"
    async with httpx.AsyncClient(timeout=20.0) as http:
        client = BlobClient(settings.blob_rw_token, http=http, budget=budget)
        try:
            url = await client.put_json(name, {"selftest": True, "t": time.time()})
            got = await http.get(f"{base}/{name}")
            print(f"put: {'ok' if url == f'{base}/{name}' else 'unexpected url'}; public GET "
                  f"HTTP {got.status_code}, cache-control {got.headers.get('cache-control')!r}")
            await client.delete([url])
            print("delete: ok")
        except BlobBudgetExhausted as exc:
            print(f"skipped: {exc}")
            return 1
    print(f"write budget: {budget.used()}/{budget.max_writes} used in the last 30 days")
    return 0


async def run_verify(round_id: int, validator: str | None = None,
                     base_url: str | None = None) -> int:
    """Documents come through the site proxy (SITE_DATA_URL) unless --base-url or
    QS_VERIFY_BASE_URL says otherwise; the store origin is never needed or printed."""
    from .chain import Chain

    settings = Settings()
    base = (base_url or settings.verify_base_url or SITE_DATA_URL).strip()
    chain = Chain(None)
    await chain.connect(settings.network)
    try:
        async with httpx.AsyncClient() as http:
            return await verify_round(round_id, base_url=base, chain=chain, http=http,
                                      validator=validator, wait_s=VERIFY_WAIT_S)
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
    pf.add_argument("--validator", metavar="SS58",
                    help="expected validator hotkey; any other signer is a MISMATCH")
    pf.add_argument("--base-url", metavar="URL",
                    help=f"where to read rounds/<id>.json (default QS_VERIFY_BASE_URL, else "
                         f"{SITE_DATA_URL})")
    ps = sub.add_parser("rescore", help="recompute the scores of revealed rounds")
    ps.add_argument("--from", type=int, required=True, dest="first", metavar="N")
    ps.add_argument("--to", type=int, dest="last", metavar="M", help="last round (default: only N)")
    ps.add_argument("--base-url", metavar="URL", help="as for verify")
    sub.add_parser("blob-selftest", help="manual Blob API check (PUT, GET, delete)")
    args = p.parse_args(argv)
    if args.cmd in ("validator", "miner", "miners"):
        log.info("code version: %s", os.environ.get("QS_GIT_COMMIT") or "not a release build")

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
    elif args.cmd == "blob-selftest":
        sys.exit(asyncio.run(run_blob_selftest()))
    elif args.cmd == "verify":
        sys.exit(asyncio.run(run_verify(args.round_id, args.validator, args.base_url)))
    elif args.cmd == "rescore":
        if args.first < 1 or (args.last is not None and args.last < args.first):
            raise SystemExit("--from must be at least 1, and --to no smaller than --from")
        sys.exit(asyncio.run(run_rescore(args.first, args.last, args.base_url)))


if __name__ == "__main__":
    main()
