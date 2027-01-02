"""`quantsnare rescore`: a published round is recomputed, and every altered figure is named."""

import copy
import json

import httpx
import pytest

from quantsnare.cli import main, rescore_rounds
from quantsnare.rescore import Malformed, check_round

ROLES = ["plant"] * 10 + ["control"] * 5 + ["target"] * 5
EPS = [{"label": f"ep-{i:02d}", "provider_slug": f"p{i}/fp8", "declared_quant": "fp8", "role": role,
        "family": "sampling" if role == "plant" else None, "params": {} if role == "plant" else None}
       for i, role in enumerate(ROLES)]


def answers(plant: float, control: float, target: float) -> dict[str, float]:
    return {e["label"]: {"plant": plant, "control": control, "target": target}[e["role"]] for e in EPS}


def round_doc(rid=5, **kw) -> dict:
    """uid 1 is perfect and uids 2 and 3 share one answer, so by hand: S0 = 1 - (10 x .25 + 5 x .75) / 15
    = 0.583333; S(2) = 1 - (10 x .04 + 5 x .03) / 15 = 0.963333, a score of 0.912, 0.456 each."""
    def miner(uid, verdicts, score, ema, weight):
        return {"hotkey": f"hk{uid}", "uid": uid, "kind": "x", "verdicts": verdicts, "score": score,
                "ema": ema, "weight": weight}
    return {"id": rid, "network": "test", "netuid": 803, "validator_ss58": "v", "status": "revealed", "unavailable": [],
            "plan": {"round_id": rid, "model": "m", "nonce_hex": "00", "endpoints": EPS},
            # every EMA was 0.5 before: 0.3 x score + 0.35, which add up to 1.9736. uid 4 did not answer.
            "miners": [miner(1, answers(1, 0, 0.9), 1.0, 0.65, 0.329347),
                       miner(2, answers(0.8, 0.1, 0.2), 0.456, 0.4868, 0.246656),
                       miner(3, answers(0.8, 0.1, 0.2), 0.456, 0.4868, 0.246656),
                       miner(4, {}, 0.0, 0.35, 0.177341)],
            "headline": {"caught_pct": 100.0, "false_accusation_pct": 0.0, "n_plants": 10, "n_controls": 5},
            # (1 x .9 + 2 x .456 x .2) / 1.912
            "real_target_verdicts": {f"p{i}/fp8": 0.5661 for i in range(15, 20)}} | kw


def before(**kw) -> dict:
    """Round 4, after which every average was 0.5."""
    return {"id": 4, "network": "test", "netuid": 803, "validator_ss58": "v", "status": "revealed",
            "miners": [{"hotkey": f"hk{i}", "uid": i, "ema": 0.5} for i in range(1, 5)]} | kw


def put(doc: dict, path: tuple, value) -> dict:
    doc = at = copy.deepcopy(doc)
    for key in path[:-1]:
        at = at[key]
    at[path[-1]] = value
    return doc


ALL = ["scores", "headline", "moving averages", "weights"]


def test_a_round_worked_out_by_hand_matches():
    res = check_round(round_doc(), before())
    assert (res.bad, res.unchecked, res.did) == ([], [], ALL)


def test_averages_are_not_claimed_without_the_round_before():
    res = check_round(round_doc(), None)
    assert res.bad == [] and res.did == ALL[:2] and "averages and weights" in res.unchecked[0]
    assert len(check_round(round_doc(), None, first=True).bad) == 4 + 4  # a first round starts at 0, not 0.5


HUGE = 10**400


@pytest.mark.parametrize("path, value, names", [
    (("miners", 1, "score"), 0.457, "uid 2 score"),
    (("miners", 0, "ema"), 0.66, "uid 1 moving average"),
    (("miners", 3, "weight"), 0.2, "uid 4 weight"),
    (("miners", 3, "weight"), None, "uid 4 weight"),
    (("miners", 2, "score"), None, "uid 3 score"),
    (("miners", 2, "score"), float("nan"), "uid 3 score"),
    (("miners", 2, "score"), HUGE, "uid 3 score"),
    (("miners", 0, "score"), True, "uid 1 score"),
    (("headline", "caught_pct"), 90.0, "caught_pct"),
    (("headline", "false_accusation_pct"), 20.0, "false_accusation_pct"),
    (("headline",), None, "caught_pct"),
    (("real_target_verdicts", "p15/fp8"), 0.9, "verdict on p15/fp8"),
    (("real_target_verdicts", "extra"), 0.9, "verdict on extra"),
    (("plan", "round_id"), 99, "the plan is for round 99"),
    (("unavailable",), [f"ep-{i:02d}" for i in range(4)], "too few plants or controls")])
def test_an_altered_figure_is_named(path, value, names):
    assert any(line.startswith(names) for line in check_round(put(round_doc(), path, value), before()).bad)


def test_an_altered_answer_or_role_changes_the_scores():
    doc = put(round_doc(), ("miners", 1, "verdicts", "ep-00"), 0.1)  # 2 and 3 no longer share an answer either
    assert {line[:11] for line in check_round(doc, None).bad} >= {"uid 2 score", "uid 3 score"}
    assert check_round(put(round_doc(), ("plan", "endpoints", 0, "role"), "control"), None).bad


def no_weights(doc: dict, value=0.0) -> dict:
    return doc | {"miners": [m | {"weight": value} for m in doc["miners"]]}


def test_a_round_without_weights_says_so():
    res = check_round(no_weights(round_doc()), before())
    assert res.bad == [] and res.did == ALL[:3] and res.unchecked == ["weights (the document says none were set)"]
    assert len(check_round(no_weights(round_doc(), None), before()).bad) == 4


def test_a_document_from_before_averages_were_published():
    old = round_doc()
    old["miners"] = [{k: v for k, v in m.items() if k not in ("ema", "weight")} for m in old["miners"]]
    assert check_round(old, before()).unchecked == ["moving averages and weights (the document has none)"]
    assert "no usable averages" in check_round(round_doc(), old).unchecked[0]


def test_an_unprobed_miner_keeps_its_average():
    doc = round_doc()
    doc["miners"][3] |= {"unprobed": True, "ema": 0.5}
    assert not [line for line in check_round(doc, before()).bad if "average" in line]


def test_a_new_miner_starts_at_zero_and_a_missing_one_is_mentioned():
    prev = before()
    prev["miners"][3]["hotkey"] = "gone"
    res = check_round(put(round_doc(), ("miners", 3, "ema"), 0.0), prev)
    assert not [line for line in res.bad if "average" in line]
    assert res.notes == ["1 miner(s) of the round before are no longer listed"]


@pytest.mark.parametrize("headline", [
    None, {"caught_pct": 0.0, "false_accusation_pct": 0.0, "n_plants": 10, "n_controls": 5}])
def test_a_round_nobody_answered(headline):
    doc = round_doc(headline=headline, real_target_verdicts={})
    doc["miners"] = [m | {"verdicts": {}, "score": 0.0, "ema": 0.35, "weight": 0.25} for m in doc["miners"]]
    assert check_round(doc, before()).bad == []


@pytest.mark.parametrize("broken", [
    {"plan": None}, {"miners": None}, {"miners": []}, {"miners": [{}]}, {"unavailable": 3},
    {"real_target_verdicts": 1}, {"miners": round_doc()["miners"] * 2},
    {"miners": [round_doc()["miners"][0] | {"verdicts": {"ep-00": 7}}]},
    {"miners": [round_doc()["miners"][0] | {"uid": "1"}]}])
def test_a_document_that_cannot_be_scored_is_malformed(broken):
    with pytest.raises(Malformed):
        check_round(round_doc(**broken), None)


@pytest.mark.parametrize("ema", [HUGE, None, "x", float("inf")])
def test_a_previous_average_that_is_no_number_is_malformed(ema):
    with pytest.raises(Malformed):
        check_round(round_doc(), put(before(), ("miners", 0, "ema"), ema))


async def run(docs: dict[int, dict], first: int, last: int, **statuses) -> int:
    """statuses: r5="failed" lists round 5 so in the index."""
    rounds = [{"id": int(k[1:]), "status": v} for k, v in statuses.items()]

    def route(request):
        name = request.url.path.rsplit("/", 1)[-1]
        if name == "index.json":
            return httpx.Response(200, json={"network": "test", "netuid": 803, "rounds": rounds})
        doc = docs.get(int(name.removesuffix(".json")))
        return httpx.Response(404) if doc is None else httpx.Response(
            200, content=doc if isinstance(doc, str) else json.dumps(doc))
    async with httpx.AsyncClient(transport=httpx.MockTransport(route)) as http:
        return await rescore_rounds(first, last, base_url="https://x", http=http)


WHO = "network test, netuid 803, validator v\n"
FULL = "MATCH  scores, headline, moving averages, weights"


async def test_exit_codes(capsys):
    assert await run({4: before(), 5: round_doc()}, 5, 5) == 0
    assert capsys.readouterr().out == f"{WHO}round 5: {FULL}\n1 of 1 rounds match\n"
    wrong = put(round_doc(), ("miners", 0, "score"), 0.9)
    assert await run({4: before(), 5: wrong}, 5, 5) == 1
    assert "round 5: MISMATCH\n  uid 1 score: published 0.9, recomputed 1.000000" in capsys.readouterr().out
    assert await run({}, 5, 5) == 2
    assert await run({4: before(), 5: round_doc(6)}, 5, 5) == 2
    assert await run({4: before(), 5: round_doc(5, plan=None)}, 5, 5) == 2
    assert await run({4: before(), 5: no_weights(round_doc())}, 5, 5) == 2
    assert "0 of 0 rounds match; 1 could not be checked" in capsys.readouterr().out


async def test_a_failed_round_is_passed_over(capsys):
    docs = {4: before(), 6: round_doc(6)}
    assert await run(docs, 5, 6, r5="failed") == 0
    assert capsys.readouterr().out.startswith(f"round 5: failed, nobody was scored\n{WHO}round 6: {FULL}\n")
    assert await run(docs, 6, 6, r5="failed") == 0  # read back past it, and say nothing of it
    assert capsys.readouterr().out.startswith(f"{WHO}round 6: {FULL}\n")
    forged = put(docs[6], ("miners", 0, "ema"), 0.7)
    assert await run({4: before(), 6: forged}, 6, 6, r5="failed") == 1


@pytest.mark.parametrize("statuses", [{}, {"r5": "revealed"}, {"r5": "sealed"}, {"r4": "revealed", "r6": "revealed"}])
@pytest.mark.parametrize("first", [5, 6])
async def test_a_round_that_cannot_be_read_is_never_taken_for_failed(capsys, statuses, first):
    assert await run({4: before(), 6: round_doc(6)}, first, 6, **statuses) == 2
    out = capsys.readouterr().out
    assert "round 6: MATCH  scores, headline\n  NOT CHECKED: moving averages and weights" in out
    assert "failed" not in out and out.count("round 5: NOT CHECKED (HTTP 404)") == (first == 5)


def from_zero(**kw) -> dict:
    """Round 5 as the first round on a chain."""
    doc = round_doc(**kw)
    for m in doc["miners"]:
        m["ema"] = round(0.3 * m["score"], 6)
        m["weight"] = round(m["score"] / 1.912, 6)
    return doc


async def test_averages_restart_only_on_the_chain_the_index_names(capsys):
    earlier = {n: before(id=n, netuid=2) for n in (1, 2, 4)}
    assert await run(earlier | {5: from_zero()}, 5, 5) == 2  # round 3 can't be read: was it on this chain?
    assert await run(earlier | {5: from_zero()}, 5, 5, r3="failed") == 0
    assert "averages start at 0" in capsys.readouterr().out
    assert await run(earlier | {5: round_doc()}, 5, 5, r3="failed") == 1  # it did not restart
    assert await run({5: from_zero()}, 5, 5) == 2  # round 4 can't be read: no proof that 5 is the first
    capsys.readouterr()
    for forged in ({"netuid": 999}, {"network": "x"}, {"validator_ss58": "x"}):
        assert await run({4: before(), 5: from_zero(**forged)}, 5, 5) == 2
        out = capsys.readouterr().out
        assert "NOT CHECKED: moving averages and weights" in out and "averages start" not in out
        assert next(iter(forged.values())) in (999, "x") and ("999" in out or " x" in out.splitlines()[0])


async def test_one_odd_round_between_does_not_reset_the_averages(capsys):
    docs = {3: before(id=3), 4: before(netuid=999), 5: from_zero()}
    assert await run(docs, 5, 5) == 1  # compared with round 3
    assert await run(docs | {5: round_doc()}, 5, 5) == 0
    assert "averages start" not in capsys.readouterr().out


async def test_json_nested_too_deep_is_not_read(capsys):
    assert await run({5: "[" * 500_000}, 5, 5) == 2
    assert "round 5: NOT CHECKED (not JSON)" in capsys.readouterr().out


async def test_text_from_a_document_cannot_forge_a_line(capsys):
    for path in (("miners", 0, "score"), ("headline", "caught_pct")):
        assert await run({4: before(), 5: put(round_doc(), path, "1\nround 5: MATCH")}, 5, 5) == 1
    assert await run({4: before(), 5: round_doc(real_target_verdicts={"a\nround 5: MATCH": 1})}, 5, 5) == 1
    assert await run({5: {"status": "x\nround 5: MATCH"}}, 5, 5) == 2
    assert not any(line.startswith("round 5: MATCH") for line in capsys.readouterr().out.splitlines())


@pytest.mark.parametrize("argv", [["--from", "0"], ["--from", "5", "--to", "4"]])
def test_a_bad_range_is_refused(argv):
    with pytest.raises(SystemExit, match="--from"):
        main(["rescore", *argv])
