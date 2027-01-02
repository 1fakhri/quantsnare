"""scripts/round_ledger.py: the generated testnet ledger, on small synthetic round documents."""

import importlib.util
import json
import sys
from pathlib import Path

import pytest

_PATH = Path(__file__).resolve().parents[1] / "scripts" / "round_ledger.py"
_spec = importlib.util.spec_from_file_location("round_ledger", _PATH)
rl = importlib.util.module_from_spec(_spec)
sys.modules["round_ledger"] = rl  # dataclasses look the module up
_spec.loader.exec_module(rl)

PLAN = {"endpoints": [
    {"label": "ep-01", "role": "plant", "family": "sampling"},
    {"label": "ep-02", "role": "plant", "family": "secret_one"},
    {"label": "ep-03", "role": "control"}, {"label": "ep-04", "role": "target"}]}
GOOD = {"ep-01": 0.9, "ep-02": 0.8, "ep-03": 0.1, "ep-04": 0.3}
SYB = {"ep-01": 0.8, "ep-02": 0.8, "ep-03": 0.2, "ep-04": 0.5}


def miner(kind, score, verdicts=GOOD, weight=0.1, ema=0.1, **kw):
    return {"hotkey": f"5{kind}{kw.pop('n', 0)}", "uid": 1, "kind": kind, "score": score, "ema": ema,
            "weight": weight, "verdicts": verdicts, **kw}


def doc(rid, *, ref=0.8, syb=0.16, network="test", weight=0.1, started="2026-12-27T19:00:00Z",
        syb_verdicts=None, **kw):
    sybils = [miner("sybil", syb, (syb_verdicts or [SYB] * 5)[i], weight, n=i) for i in range(5)]
    return {"id": rid, "status": "revealed", "network": network, "netuid": 803 if network == "test"
            else 2, "validator_ss58": "5VAL", "started_at": started, "plan_commit_block": 1000 + rid,
            "plan": PLAN, "unavailable": [], "cost_usd": 0.03,
            "headline": {"caught_pct": 50.0, "false_accusation_pct": 0.0, "n_plants": 2,
                         "n_controls": 1},
            "miners": [miner("reference", ref, GOOD, weight), miner("always_clean", 0.0, weight=0.0),
                       *sybils], **kw}


def index(ids, incentive=None, status=None):
    return {"updated_at": "2026-12-29T06:48:30Z", "network": "test", "netuid": 803,
            "incentive": incentive or {},
            "rounds": [{"id": i, "status": (status or {}).get(i, "revealed"),
                        "started_at": "2026-12-28T00:00:00Z"} for i in ids]}


def inc(**kinds):
    return {k: [{"round_id": r, "value": v} for r, v in vals.items()] for k, vals in kinds.items()}


def render(idx, docs, verify=None, notes=None):
    return rl.render(idx, {d["id"]: d for d in docs}, verify or {}, notes or {},
                     now="2026-12-30T08:00:00Z")


def row(text, start):
    return next(line for line in text.splitlines() if line.startswith(start))


def test_round_row_has_counts_cost_weights_and_verify():
    idx = index([11], inc(reference={11: 0.5}, sybil={11: 0.4}, always_clean={11: 0.0}))
    r = row(render(idx, [doc(11)], {11: "MATCH"}), "| [11]")
    assert "1/2 (50.0%)" in r and "0/1 (0.0%)" in r and "$0.0300" in r
    assert "2026-12-27 19:00" in r and "| yes |" in r and "| MATCH |" in r
    assert "0.5000" in r and "0.4000" in r


def test_verify_is_never_claimed_without_a_recorded_run():
    assert "| not run |" in row(render(index([11]), [doc(11)]), "| [11]")


def test_weights_not_set_when_every_weight_is_zero():
    assert "| no |" in row(render(index([11]), [doc(11, weight=0.0)]), "| [11]")


def test_missing_incentive_reading_is_not_shown_as_zero():
    r = row(render(index([11]), [doc(11)]), "| [11]")
    assert "not read" in r and "0.0000" not in r


def test_incentive_reading_carries_the_time_it_was_read():
    idx = index([12, 11], inc(reference={11: 0.5}))
    idx["rounds"][0]["started_at"] = "2026-12-28T01:30:00Z"
    text = render(idx, [doc(11), doc(12)])
    assert "| 2026-12-28 01:30 |" in row(text, "| [11]")  # read as round 12 starts


def test_zero_reading_is_shown_as_recorded_with_its_checked_reason():
    idx = index([12, 11], inc(reference={11: 0.0, 12: 0.4}, sybil={11: 0.0, 12: 0.5}))
    docs = [doc(11), doc(12)]
    assert "0.0000 | 0.0000" in row(render(idx, docs), "| [11]")
    assert "The documents don't say why" in render(idx, docs)
    text = render(idx, docs, notes={11: "No epoch had run yet."})
    assert "left out of the table above. No epoch had run yet." in text
    assert "don't say why" not in text


def test_failed_round_is_listed():
    idx = index([13, 12, 11], status={12: "failed"})
    text = render(idx, [doc(11), doc(13)])
    assert "failed" in row(text, "| 12 ")


def test_no_valid_verdicts_round_is_not_a_zero_catch():
    r = row(render(index([11]), [doc(11, headline=None)]), "| [11]")
    assert "no valid verdicts" in r and "0.0%" not in r


def test_attack_rows_sum_the_group_and_compare_with_the_reference():
    idx = index([12, 11], inc(reference={11: 0.0, 12: 0.4}, sybil={11: 0.0, 12: 0.6},
                              always_clean={11: 0.0, 12: 0.0}))
    stats = {s.kind: s for s in rl.attack_stats([doc(11), doc(12)], idx)}
    assert stats["sybil"].hotkeys == 5
    assert stats["sybil"].mean_score == pytest.approx(0.8)  # the five shares added up
    assert stats["reference"].mean_score == pytest.approx(0.8)
    # round 11 read 0 for everyone: kept out of the mean, and said so in the text
    assert stats["sybil"].mean_incentive == pytest.approx(0.6)
    text = render(idx, [doc(11), doc(12)])
    assert "Round 11 read 0 for every miner" in text


def test_a_sybil_group_that_beats_the_reference_is_said_plainly():
    idx = index([12, 11], inc(reference={11: 0.4, 12: 0.55}, sybil={11: 0.6, 12: 0.45}))
    text = render(idx, [doc(11), doc(12, started="2026-12-28T01:00:00Z")])
    assert "more incentive than the reference in 1 of 2 rounds (11)" in text
    assert "1.1053 times" in text


def test_sybil_answers_are_compared_on_scored_endpoints_only():
    same = [SYB, SYB, SYB, SYB, {**SYB, "ep-04": 0.9}]  # differs on a target only
    assert rl.distinct_answers(doc(11, syb_verdicts=same), "sybil") == 1
    other = [SYB, SYB, SYB, SYB, {**SYB, "ep-01": 0.1}]
    assert rl.distinct_answers(doc(11, syb_verdicts=other), "sybil") == 2
    assert "not identical in round 11" in render(index([11]), [doc(11, syb_verdicts=other)])


def test_an_attacker_that_scored_in_the_latest_round_is_reported_with_its_weight():
    d = doc(12)
    d["miners"][1].update(score=0.28, weight=0.05)
    text = render(index([12, 11]), [doc(11), d])
    assert "Always-clean scored above 0 in round 12 (1 of 2). It held 0.0500 of the weights" in text


def test_unprobed_rounds_are_left_out_of_the_mean():
    d = doc(12)
    d["miners"][0].update(score=0.0, unprobed=True)
    stats = {s.kind: s for s in rl.attack_stats([doc(11), d], index([12, 11]))}
    assert stats["reference"].mean_score == pytest.approx(0.8) and stats["reference"].rounds == 1


def test_catches_per_fault_use_the_headline_rule_and_never_name_an_unknown_fault():
    low = {**GOOD, "ep-02": 0.3}
    d = doc(11, ref=0.8, syb=0.0)
    d["miners"][0]["verdicts"] = low
    assert rl.by_fault({11: d}) == {"sampling": (1, 1), "withheld": (0, 1)}
    d["unavailable"] = ["ep-02"]
    assert rl.by_fault({11: d}) == {"sampling": (1, 1)}
    d["miners"][0]["score"] = 0.0  # nobody scored: no combined answer, nothing caught
    assert rl.by_fault({11: d}) == {"sampling": (0, 1)}
    text = render(index([11]), [doc(11)])
    assert "secret_one" not in text and "Another withheld fault" in text


def test_real_providers_are_counted_by_declared_precision():
    d = doc(11)
    target = {"role": "target", "family": None}
    d["plan"] = {"endpoints": [
        {"label": "ep-01", "declared_quant": "nvfp4", **target},
        {"label": "ep-03", "declared_quant": "fp4", **target},
        {"label": "ep-04", "declared_quant": "fp8", **target},
        {"label": "ep-02", "declared_quant": "fp8", "role": "control", "family": None}]}
    assert rl.by_declared({11: d}) == {"4-bit": (1, 2), "fp8": (0, 1)}
    d["unavailable"] = ["ep-03"]
    assert rl.by_declared({11: d})["4-bit"] == (1, 1)


def test_the_latest_round_of_the_sybil_group_is_stated():
    text = render(index([11]), [doc(11, ref=0.7, syb=0.17)])
    assert "the latest, the group scored 0.8500 against 0.7000" in text
    assert "holds 0.5000 of the weights and the reference 0.1000" in text


def test_gaps_are_listed():
    text = render(index([12, 11]), [doc(11), doc(12, started="2026-12-28T11:00:00Z")])
    assert "Round 11 to round 12: 16.0 h" in text
    # generated at 08:00 on the 30th: an outage that is still going on is not hidden
    assert "Round 12 to the time this file was generated: 45.0 h" in text


def test_collect_stops_at_the_first_round_from_another_chain():
    docs = {12: doc(12), 11: doc(11), 10: doc(10, network="ws://chain:9944"), 9: doc(9)}
    asked = []

    def fetch(path):
        asked.append(path)
        return index([12, 11, 10, 9]) if path == "index.json" else docs[int(path[7:-5])]

    idx, got = rl.collect(fetch, network="test", netuid=803)
    assert sorted(got) == [11, 12] and [r["id"] for r in idx["rounds"]] == [12, 11]
    assert asked == ["index.json", "rounds/12.json", "rounds/11.json", "rounds/10.json"]


def test_rounds_that_left_the_index_are_kept(tmp_path):
    first = {"index.json": index([12, 11], inc(reference={11: 0.5, 12: 0.4})),
             "rounds/12.json": doc(12), "rounds/11.json": doc(11)}
    idx, docs = rl.collect(first.__getitem__, network="test", netuid=803)
    rl.save_recorded(tmp_path, idx, docs)
    old, recorded = rl.load_recorded(tmp_path)
    # round 11 has left the window, 13 is new, and 12 comes back sealed from a stale cache
    later = {"index.json": index([13, 12], inc(reference={12: 0.45}), status={12: "sealed"}),
             "rounds/13.json": doc(13)}
    idx, docs = rl.collect(later.__getitem__, network="test", netuid=803, old=old,
                           recorded=recorded)  # a KeyError here would be a needless download
    assert sorted(docs) == [11, 12, 13]
    assert [(r["id"], r["status"]) for r in idx["rounds"]] == [
        (13, "revealed"), (12, "revealed"), (11, "revealed")]
    assert rl.incentive_by_round(idx) == {11: {"reference": 0.5}, 12: {"reference": 0.45}}


def test_offline_needs_a_record_and_then_no_network(tmp_path, monkeypatch):
    def no_network(base, pause):
        def fetch(path):
            raise AssertionError(path)
        return fetch

    monkeypatch.setattr(rl, "http_fetch", no_network)
    out = tmp_path / "ROUNDS.md"
    with pytest.raises(SystemExit, match="nothing recorded"):
        rl.main(["--offline", "--out", str(out)])
    rl.save_recorded(tmp_path, index([11]), {11: doc(11)})
    rl.main(["--offline", "--out", str(out)])
    assert "| [11]" in out.read_text("utf-8")


def test_verify_outputs_are_read_from_their_last_line(tmp_path):
    (tmp_path / "round-11.txt").write_text("round      11\nMATCH\n")
    (tmp_path / "round-12.txt").write_text("UNVERIFIABLE (chain state pruned; verify the latest)\n")
    (tmp_path / "round-13.txt").write_text("Traceback\n")
    assert rl.read_verify(tmp_path) == {11: "MATCH", 12: "UNVERIFIABLE", 13: "no result"}


def test_notes_are_optional_and_keyed_by_round(tmp_path):
    assert rl.read_notes(tmp_path / "zero-readings.json") == {}
    (tmp_path / "zero-readings.json").write_text('{"11": "why"}')
    assert rl.read_notes(tmp_path / "zero-readings.json") == {11: "why"}


def test_main_writes_the_ledger(tmp_path, monkeypatch):
    docs = {"index.json": index([11]), "rounds/11.json": doc(11)}
    monkeypatch.setattr(rl, "http_fetch", lambda base, pause: lambda p: json.loads(json.dumps(docs[p])))
    out = tmp_path / "ev" / "ROUNDS.md"
    rl.main(["--out", str(out)])
    assert "| [11]" in out.read_text("utf-8")
