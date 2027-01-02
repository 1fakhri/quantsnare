"""Write evidence/testnet-803/ROUNDS.md from the public round documents. Python 3.11+, no packages.

    python3 subnet/scripts/round_ledger.py             # from the repo root
    python3 subnet/scripts/round_ledger.py --offline   # from the recorded documents only

Reads index.json and rounds/<id>.json through the site proxy (https://quantsnare.vercel.app/data),
newest first, one request per second (the proxy allows 120 a minute per IP), and stops at the first
round that ran on another chain. The site's index lists only the last 50 rounds, so every document
is kept in <out dir>/rounds/ and the merged index in <out dir>/index.json: a round stays in the
ledger after it leaves the index, and is downloaded once. No keys, no chain access: the "verify" column comes from saved
`quantsnare verify` outputs, <out dir>/verify/round-<id>.txt, and says "not run" without one.
Every figure and every comparison in the text is computed from the documents. One thing is not: the
reason an incentive reading was 0 for every miner, which the documents don't hold. Reasons checked
on chain (scripts/chain_incentive.py) are read from <out dir>/zero-readings.json, {round id: text}.
"""

from __future__ import annotations

import argparse
import itertools
import json
import re
import time
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

SITE = "https://quantsnare.vercel.app"
DEFAULT_OUT = Path(__file__).resolve().parents[2] / "evidence" / "testnet-803" / "ROUNDS.md"
PAUSE_S = 1.0
GAP_H = 8.0  # rounds are meant to start every 6 h
KINDS = ("reference", "sybil", "copier", "always_clean", "lookup", "external")
NAMES = {"reference": "Reference detector", "sybil": "Sybil group", "copier": "Copier",
         "always_clean": "Always-clean", "lookup": "Lookup", "external": "External"}
FAULTS = {"system_prompt": "Hidden system prompt", "truncate_context": "Context truncation",
          "sampling": "Sampling settings changed", "sibling_swap": "Sibling model, every call",
          "sibling_dilution": "Sibling model, some calls",
          "fp4_dilution": "Partial 4-bit mixing (withheld: its code is not in this repo)",
          "withheld": "Another withheld fault"}
FLAG_P = 0.6  # quantsnare/scoring.py FLAG_THRESHOLD
RESULTS = ("MATCH", "MISMATCH", "UNVERIFIABLE")
Fetch = Callable[[str], dict]


# ---- reading ----------------------------------------------------------------------------

def http_fetch(base: str, pause: float) -> Fetch:
    def fetch(path: str) -> dict:
        time.sleep(pause)
        req = urllib.request.Request(f"{base.rstrip('/')}/{path}",
                                     headers={"User-Agent": "quantsnare-round-ledger"})
        with urllib.request.urlopen(req, timeout=20) as resp:  # an HTTP error stops the run
            return json.load(resp)
    return fetch


def load_recorded(folder: Path) -> tuple[dict | None, dict[int, dict]]:
    """(merged index, documents by round id) as save_recorded left them; (None, {}) at first."""
    path = folder / "index.json"
    if not path.exists():
        return None, {}
    docs = [json.loads(p.read_text("utf-8")) for p in (folder / "rounds").glob("*.json")]
    return json.loads(path.read_text("utf-8")), {d["id"]: d for d in docs}


def save_recorded(folder: Path, index: dict, docs: dict[int, dict]) -> None:
    def write(path: Path, obj: dict) -> None:
        path.write_text(json.dumps(obj, separators=(",", ":")) + "\n", "utf-8", newline="\n")

    (folder / "rounds").mkdir(parents=True, exist_ok=True)
    for rid, doc in docs.items():
        if not (folder / "rounds" / f"{rid}.json").exists():  # a revealed round never changes
            write(folder / "rounds" / f"{rid}.json", doc)
    write(folder / "index.json", {k: index[k] for k in ("updated_at", "rounds", "incentive")})


def merge_index(old: dict | None, new: dict) -> dict:
    """`new` plus what only `old` still has: rounds and incentive readings that left the window.
    A stale copy of the index never turns a recorded revealed round back into a sealed one."""
    if old is None:
        return new
    rounds = {r["id"]: r for r in old["rounds"]}
    for r in new["rounds"]:
        if rounds.get(r["id"], {}).get("status") != "revealed" or r["status"] == "revealed":
            rounds[r["id"]] = r
    incentive = {}
    for kind in {**old["incentive"], **(new.get("incentive") or {})}:
        points = {p["round_id"]: p for index in (old, new)
                  for p in (index.get("incentive") or {}).get(kind, [])}
        incentive[kind] = [points[r] for r in sorted(points)]
    return {**new, "updated_at": max(old["updated_at"], new["updated_at"]), "incentive": incentive,
            "rounds": [rounds[r] for r in sorted(rounds, reverse=True)]}


def collect(fetch: Fetch, *, network: str, netuid: int, old: dict | None = None,
            recorded: dict[int, dict] | None = None) -> tuple[dict, dict[int, dict]]:
    """(index cut to this chain's rounds, revealed documents by round id), merged with what an
    earlier run recorded."""
    index = merge_index(old, fetch("index.json"))
    recorded = recorded or {}
    entries, docs = [], {}
    for entry in index["rounds"] if old else sorted(index["rounds"], key=lambda r: -r["id"]):
        if entry["status"] == "revealed":
            doc = recorded.get(entry["id"]) or fetch(f"rounds/{entry['id']}.json")
            if (doc["network"], doc["netuid"]) != (network, netuid):
                break  # round ids continue from an older chain: everything below is not ours
            docs[entry["id"]] = doc
        entries.append(entry)
    while entries and entries[-1]["id"] not in docs:
        entries.pop()  # unrevealed, older than our first document: chain unknown
    return {**index, "rounds": entries}, docs


def read_verify(folder: Path) -> dict[int, str]:
    out = {}
    for path in folder.glob("round-*.txt"):
        m = re.fullmatch(r"round-(\d+)", path.stem)
        lines = path.read_text("utf-8").split("\n")
        words = [ln.split()[0] for ln in lines if ln.split() and ln.split()[0] in RESULTS]
        if m:
            out[int(m[1])] = words[-1] if words else "no result"
    return out


def read_notes(path: Path) -> dict[int, str]:
    if not path.exists():
        return {}
    return {int(k): v for k, v in json.loads(path.read_text("utf-8")).items()}


# ---- figures ----------------------------------------------------------------------------

@dataclass(frozen=True)
class KindStats:
    kind: str
    hotkeys: int
    rounds: int  # rounds in which the kind was probed and scored
    scored_above_zero: list[int]
    mean_score: float  # the kind's hotkeys added up, averaged over `rounds`
    mean_incentive: float | None  # over the rounds with a non-zero reading for anyone


def incentive_by_round(index: dict) -> dict[int, dict[str, float]]:
    out: dict[int, dict[str, float]] = {}
    for kind, series in (index.get("incentive") or {}).items():
        for point in series:
            out.setdefault(point["round_id"], {})[kind] = point["value"]
    return out


def group_score(doc: dict, kind: str) -> float | None:
    """The round scores of a kind's hotkeys added up; None when none of them was probed."""
    scores = [m["score"] for m in doc["miners"] if m["kind"] == kind and not m.get("unprobed")]
    return sum(scores) if scores else None


def readings(index: dict, docs: dict[int, dict]) -> tuple[dict[int, dict[str, float]], list[int]]:
    """(incentive readings with anything above 0, rounds that read 0 for every miner)."""
    inc = {r: v for r, v in incentive_by_round(index).items() if r in docs}
    return ({r: v for r, v in sorted(inc.items()) if any(v.values())},
            sorted(r for r, v in inc.items() if not any(v.values())))


def attack_stats(docs: list[dict], index: dict) -> list[KindStats]:
    live, _zero = readings(index, {d["id"]: d for d in docs})
    present = {m["kind"] for d in docs for m in d["miners"]}
    out = []
    for kind in [k for k in KINDS if k in present]:
        scores = {d["id"]: s for d in docs if (s := group_score(d, kind)) is not None}
        inc = [v.get(kind, 0.0) for v in live.values()]
        out.append(KindStats(
            kind, max(sum(m["kind"] == kind for m in d["miners"]) for d in docs), len(scores),
            sorted(r for r, s in scores.items() if s > 0),
            sum(scores.values()) / len(scores) if scores else 0.0,
            sum(inc) / len(inc) if inc else None))
    return out


def flagged(doc: dict, label: str) -> bool:
    """The network's combined answer on one endpoint, as scoring.headline computes it."""
    votes = [(m["score"], m["verdicts"][label]) for m in doc["miners"]
             if m["score"] > 0 and label in (m.get("verdicts") or {})]
    total = sum(w for w, _p in votes)
    return total > 0 and sum(w * p for w, p in votes) / total >= FLAG_P


def by_fault(docs: dict[int, dict]) -> dict[str, tuple[int, int]]:
    """{fault: (caught, planted)}. A fault this repo doesn't document counts as withheld."""
    out: dict[str, tuple[int, int]] = {}
    for doc in docs.values():
        for e in doc["plan"]["endpoints"]:
            if e["role"] == "plant" and e["label"] not in doc.get("unavailable", []):
                name = e["family"] if e["family"] in FAULTS else "withheld"
                hit, n = out.get(name, (0, 0))
                out[name] = (hit + flagged(doc, e["label"]), n + 1)
    return out


def by_declared(docs: dict[int, dict]) -> dict[str, tuple[int, int]]:
    """{declared precision: (flagged, answered)} over the real providers. Not scored: nobody
    knows the truth about them."""
    out: dict[str, tuple[int, int]] = {}
    for doc in docs.values():
        for e in doc["plan"]["endpoints"]:
            if (e["role"] == "target" and e["label"] not in doc.get("unavailable", [])
                    and any(m["score"] > 0 for m in doc["miners"])):
                quant = e.get("declared_quant", "unknown")
                name = ("4-bit" if "fp4" in quant or "int4" in quant
                        else "none" if quant == "unknown" else quant)
                hit, n = out.get(name, (0, 0))
                out[name] = (hit + flagged(doc, e["label"]), n + 1)
    return out


def distinct_answers(doc: dict, kind: str) -> int:
    """Different answers among a kind's hotkeys, compared as the scorer does: plants and controls
    that were available, 3 decimals, 0.5 for a missing one (quantsnare/scoring.py)."""
    labels = sorted(e["label"] for e in doc["plan"]["endpoints"]
                    if e["role"] != "target" and e["label"] not in doc.get("unavailable", []))
    return len({tuple(round(m["verdicts"].get(lb, 0.5), 3) for lb in labels)
                for m in doc["miners"] if m["kind"] == kind and m.get("verdicts")})


# ---- text -------------------------------------------------------------------------------

def _count(pct: float, n: int) -> str:
    return f"{round(pct * n / 100)}/{n} ({pct:.1f}%)"


def _ids(ids: list[int]) -> str:
    return ", ".join(map(str, ids)) if ids else "none"


def _rounds(ids: list[int]) -> str:
    return f"round{'s' if len(ids) != 1 else ''} {_ids(ids)}"


def _when(iso: str) -> datetime:
    return datetime.fromisoformat(iso)


def round_table(index: dict, docs: dict[int, dict], verify: dict[int, str]) -> list[str]:
    inc = incentive_by_round(index)
    present = {m["kind"] for d in docs.values() for m in d["miners"]}
    kinds = [k for k in KINDS if k in present]
    head = ["Round", "Started (UTC)", "Plants caught", "False accusations", "Cost", "Weights set",
            "`verify`", "Incentive read (UTC)", *(f"Incentive: {NAMES[k].lower()}" for k in kinds)]
    lines = ["| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
    starts = {e["id"]: e["started_at"] for e in index["rounds"]}
    for entry in index["rounds"]:
        rid = entry["id"]
        doc = docs.get(rid)
        if doc is None:
            cells = [str(rid), f"{_when(entry['started_at']):%Y-%m-%d %H:%M}", entry["status"]]
            lines.append("| " + " | ".join(cells + ["—"] * (len(head) - 3)) + " |")
            continue
        h = doc["headline"]
        caught, false = ("no valid verdicts", "—") if h is None else (
            _count(h["caught_pct"], h["n_plants"]),
            _count(h["false_accusation_pct"], h["n_controls"]))
        weights = "yes" if any(m.get("weight", 0) > 0 for m in doc["miners"]) else "no"
        reads = [f"{inc[rid].get(k, 0.0):.4f}" if rid in inc else "not read" for k in kinds]
        cells = [f"[{rid}]({SITE}/rounds/{rid})", f"{_when(doc['started_at']):%Y-%m-%d %H:%M}",
                 caught, false, f"${doc['cost_usd']:.4f}", weights, verify.get(rid, "not run"),
                 f"{_when(starts[rid + 1]):%Y-%m-%d %H:%M}" if rid in inc and rid + 1 in starts
                 else "—", *reads]
        lines.append("| " + " | ".join(cells) + " |")
    return lines


def totals(docs: dict[int, dict], verify: dict[int, str]) -> list[str]:
    heads = [d["headline"] for d in docs.values() if d["headline"]]
    plants, controls = sum(h["n_plants"] for h in heads), sum(h["n_controls"] for h in heads)
    caught = sum(round(h["caught_pct"] * h["n_plants"] / 100) for h in heads)
    false = sum(round(h["false_accusation_pct"] * h["n_controls"] / 100) for h in heads)
    weights = sum(any(m.get("weight", 0) > 0 for m in d["miners"]) for d in docs.values())
    ran = [verify[r] for r in docs if r in verify]
    tally = ", ".join(f"{w} {ran.count(w)}" for w in (*RESULTS, "no result") if w in ran)
    n = len(docs)
    return [
        f"- Revealed rounds: {n} ({min(docs)} to {max(docs)}).",
        (f"- Plants caught: {caught} of {plants} ({100 * caught / plants:.1f}%). "
         f"False accusations: {false} of {controls} controls.") if plants and controls else
        "- No round has valid verdicts yet.",
        (f"- Inference cost: ${sum(d['cost_usd'] for d in docs.values()):.4f} in total, "
        f"${sum(d['cost_usd'] for d in docs.values()) / n:.4f} per round."),
        f"- Weights set in {weights} of {n} rounds.",
        f"- `quantsnare verify` was run on {len(ran)} of {n} rounds" + (f": {tally}." if ran
                                                                      else "."),
    ]


def gaps(docs: dict[int, dict], now: str) -> list[str]:
    ids = sorted(docs)
    out = []
    for a, b in itertools.pairwise(ids):
        hours = (_when(docs[b]["started_at"]) - _when(docs[a]["started_at"])).total_seconds() / 3600
        if hours > GAP_H:
            out.append(f"- Round {a} to round {b}: {hours:.1f} h")
    hours = (_when(now) - _when(docs[ids[-1]]["started_at"])).total_seconds() / 3600
    if hours > GAP_H:
        out.append(f"- Round {ids[-1]} to the time this file was generated: {hours:.1f} h")
    return out


def attack_table(stats: list[KindStats]) -> list[str]:
    ref = next((s for s in stats if s.kind == "reference"), None)
    lines = [("| Miner | Hotkeys | Mean round score, hotkeys added up | Rounds scored above 0 | "
             "Mean incentive, hotkeys added up | Per hotkey | Against the reference |"),
             "|---|---|---|---|---|---|---|"]
    for s in stats:
        if s.mean_incentive is None:
            earned = ["not read", "not read", "—"]
        else:
            against = (f"{s.mean_incentive / ref.mean_incentive:.4f}×"
                       if ref and ref.mean_incentive else "—")
            earned = [f"{s.mean_incentive:.4f}", f"{s.mean_incentive / s.hotkeys:.4f}", against]
        lines.append(f"| {NAMES[s.kind]} | {s.hotkeys} | {s.mean_score:.4f} | "
                     f"{len(s.scored_above_zero)} of {s.rounds} | " + " | ".join(earned) + " |")
    return lines


def findings(index: dict, docs: dict[int, dict], stats: list[KindStats],
             notes: dict[int, str]) -> list[str]:
    """What the numbers say, computed. A cause is given only for a zero reading with a note."""
    live, zero = readings(index, docs)
    by_kind = {s.kind: s for s in stats}
    out = []
    for r in zero:
        out.append(f"- Round {r} read 0 for every miner, the reference included, so its incentive is "
                   f"left out of the table above. {notes.get(r, "The documents don't say why.")}")
    if "sybil" in by_kind:
        split = [r for r in sorted(docs) if distinct_answers(docs[r], "sybil") > 1]
        n = by_kind["sybil"].hotkeys
        if split:
            out.append(f"- The {n} Sybil hotkeys' answers were not identical in {_rounds(split)}, "
                       "so they were not one group there.")
        else:
            out.append(f"- The {n} Sybil hotkeys gave one identical answer on the scored endpoints "
                       f"in every round, so they share one score, split {n} ways. They run the "
                       "reference detector with a different secret (different probe texts), so "
                       "the group is a working detector on five hotkeys, not a bad one.")
        both = {r: v for r, v in live.items() if v.get("reference") or v.get("sybil")}
        s_sum = sum(v.get("sybil", 0.0) for v in both.values())
        r_sum = sum(v.get("reference", 0.0) for v in both.values())
        if r_sum:
            ahead = [r for r, v in both.items() if v.get("sybil", 0.0) > v.get("reference", 0.0)]
            out.append(
                f"- Added up, the Sybil group took more incentive than the reference in "
                f"{len(ahead)} of {len(both)} rounds ({_ids(ahead)}). Over those {len(both)} rounds "
                f"it earned {s_sum / r_sum:.4f} times the reference's incentive "
                f"({s_sum:.4f} against {r_sum:.4f}).")
        pairs = {r: (group_score(d, "sybil"), group_score(d, "reference"))
                 for r, d in sorted(docs.items())}
        pairs = {r: p for r, p in pairs.items() if None not in p}
        ahead = [r for r, (s, ref) in pairs.items() if s > ref]
        out.append(f"- On round score, the group added up beat the reference in {len(ahead)} of "
                   f"{len(pairs)} rounds ({_ids(ahead)}). Its mean was {by_kind['sybil'].mean_score:.4f}"
                   + (f" against {by_kind['reference'].mean_score:.4f}." if "reference" in by_kind
                      else "."))
    last = docs[max(docs)]
    if {"sybil", "reference"} <= by_kind.keys():
        now = {k: sum(m.get("weight", 0) for m in last["miners"] if m["kind"] == k)
               for k in ("sybil", "reference")}
        mark = {k: group_score(last, k) for k in now}
        if None not in mark.values():
            out.append(f"- In round {last['id']}, the latest, the group scored {mark['sybil']:.4f} "
                       f"against {mark['reference']:.4f}. After it, the group holds "
                       f"{now['sybil']:.4f} of the weights and the reference {now['reference']:.4f}.")
    for s in stats:
        if s.kind in ("reference", "sybil"):
            continue
        weight = sum(m.get("weight", 0) for m in last["miners"] if m["kind"] == s.kind)
        if not s.scored_above_zero:
            out.append(f"- {NAMES[s.kind]} scored 0 in all {s.rounds} rounds"
                       + (" and earned no incentive." if not s.mean_incentive else "."))
        else:
            text = (f"- {NAMES[s.kind]} scored above 0 in {_rounds(s.scored_above_zero)} "
                    f"({len(s.scored_above_zero)} of {s.rounds})")
            if weight > 0 and last["id"] not in s.scored_above_zero:
                text += (f". It still held {weight:.4f} of the weights after round {last['id']}, "
                         "because weights follow a moving average (30% this round, 70% before)")
            elif weight > 0:
                text += f". It held {weight:.4f} of the weights after round {last['id']}"
            out.append(text + ".")
    return out


def render(index: dict, docs: dict[int, dict], verify: dict[int, str], notes: dict[int, str], *,
           now: str) -> str:
    if not docs:
        raise SystemExit("no revealed round on this network: nothing to write")
    last = docs[max(docs)]
    stats = attack_stats([docs[r] for r in sorted(docs)], index)
    found, faults = gaps(docs, now), by_fault(docs)
    live, _zero = readings(index, docs)
    lines = [
        f"# Testnet round ledger, netuid {last['netuid']}",
        "",
        ("Generated by `subnet/scripts/round_ledger.py`. Don't edit it by hand: run "
        "`python3 subnet/scripts/round_ledger.py` from the repo root."),
        "",
        (f"- Source: the public round documents at {SITE}/data/index.json and "
        "`/data/rounds/<N>.json`. Copies are in `rounds/`: the site lists only the last 50."),
        (f"- Generated {_when(now):%Y-%m-%d %H:%M} UTC. The index was last updated "
        f"{_when(index['updated_at']):%Y-%m-%d %H:%M} UTC."),
        f"- Validator: `{last['validator_ss58']}`.",
        "",
        "## Totals",
        "",
        *totals(docs, verify),
        "",
        "## Rounds",
        "",
        *round_table(index, docs, verify),
        "",
        "How to read it:",
        "",
        ("- **Plants caught** and **false accusations** are the network's combined answer: each "
        "miner's probability weighted by its round score, flagged at 0.6 or more. Endpoints that "
        "were unavailable are left out, so some rounds have fewer than 10 plants."),
        ("- **Weights set** means the validator's `set_weights` call succeeded in that round. "
        "Between rounds it re-sends the same weights; those are not listed here."),
        ("- **Incentive** is read from the chain at the start of the next round, because "
        "timelocked weights take effect later. It is shown as recorded, zeros included, and added "
        "up over all hotkeys of a kind. The documents hold no time for the reading itself, so "
        "**incentive read** shows when that next round started, shortly after the reading. The "
        "newest round is \"not read\" until the next one starts."),
        ("- **`verify`** is the last line of the saved output in `verify/round-<N>.txt`. It compares "
        "the published plan's hash with the one committed on chain. It does not check the scores."),
        "",
        "## Plants caught by fault",
        "",
        "| Fault | Caught | Planted |",
        "|---|---|---|",
        *(f"| {FAULTS[k]} | {faults[k][0]} | {faults[k][1]} |" for k in FAULTS if k in faults),
        "",
        "## Real providers, by declared precision",
        "",
        ("These endpoints are not scored: nobody knows for certain what they serve. A provider "
        "drawn twice in one round counts twice."),
        "",
        "| Declares | Flagged | Answered |",
        "|---|---|---|",
        *(f"| {k} | {hit} | {n} |" for k, (hit, n) in sorted(by_declared(docs).items())),
        "",
        "## Gaps",
        "",
        *([f"Rounds are meant to start every 6 h. Starts more than {GAP_H:.0f} h apart:", "", *found]
          if found else [f"No gap between round starts was longer than {GAP_H:.0f} h."]),
        "",
        "## What each attack earned",
        "",
        "All of these are our own demo miners"
        + (", except the external ones" if any(s.kind == "external" for s in stats) else "")
        + ". A score of 1 is a perfect answer; 0 is no better than answering 0.5 everywhere. The "
        "incentive columns use only rounds whose reading was above 0 for someone"
        + (f" ({_rounds(sorted(live))})." if live else "; there is none yet."),
        "",
        *attack_table(stats),
        "",
        *findings(index, docs, stats, notes),
        "",
    ]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    p.add_argument("--base-url", default=f"{SITE}/data")
    p.add_argument("--network", default="test")
    p.add_argument("--netuid", type=int, default=803)
    p.add_argument("--out", type=Path, default=DEFAULT_OUT)
    p.add_argument("--offline", action="store_true", help="use the recorded documents only")
    args = p.parse_args(argv)
    old, recorded = load_recorded(args.out.parent)
    if args.offline and old is None:
        raise SystemExit(f"nothing recorded in {args.out.parent}")
    fetch = http_fetch(args.base_url, PAUSE_S)
    index, docs = collect((lambda _path: old) if args.offline else fetch, network=args.network,
                          netuid=args.netuid, old=old, recorded=recorded)
    save_recorded(args.out.parent, index, docs)
    text = render(index, docs, read_verify(args.out.parent / "verify"),
                  read_notes(args.out.parent / "zero-readings.json"),
                  now=datetime.now(UTC).isoformat())
    args.out.write_text(text, encoding="utf-8", newline="\n")
    print(f"wrote {args.out}: {len(docs)} rounds")


if __name__ == "__main__":
    main()
