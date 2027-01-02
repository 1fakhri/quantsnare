"""`quantsnare rescore`: a published round is recomputed, and every altered figure is named."""

import copy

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
    return {"id": rid, "network": "test", "netuid": 803, "status": "revealed", "unavailable": [],
            "plan": {"round_id": rid, "model": "m", "nonce_hex": "00", "endpoints": EPS},
            # every EMA was 0.5 before: 0.3 x score + 0.35, which add up to 1.9736. uid 4 did not answer.
            "miners": [miner(1, answers(1, 0, 0.9), 1.0, 0.65, 0.329347),
                       miner(2, answers(0.8, 0.1, 0.2), 0.456, 0.4868, 0.246656),
                       miner(3, answers(0.8, 0.1, 0.2), 0.456, 0.4868, 0.246656),
                       miner(4, {}, 0.0, 0.35, 0.177341)],
            "headline": {"caught_pct": 100.0, "false_accusation_pct": 0.0, "n_plants": 10, "n_controls": 5},
            # (1 x .9 + 2 x .456 x .2) / 1.912
            "real_target_verdicts": {f"p{i}/fp8": 0.5661 for i in range(15, 20)}} | kw


def before(**emas) -> dict:
    return {"id": 4, "network": "test", "netuid": 803, "status": "revealed",
            "miners": [{"hotkey": f"hk{i}", "ema": emas.get(f"hk{i}", 0.5)} for i in range(1, 5)]}


def test_a_round_worked_out_by_hand_matches():
    assert check_round(round_doc(), before()) == ([], True)
    assert check_round(round_doc(), None) == ([], False)


@pytest.mark.parametrize("path, value, names", [
    (("miners", 1, "score"), 0.457, "uid 2 score"),
    (("miners", 0, "ema"), 0.66, "uid 1 moving average"),
    (("miners", 3, "weight"), 0.2, "uid 4 weight"),
    (("miners", 2, "score"), None, "uid 3 score"),
    (("miners", 2, "score"), float("nan"), "uid 3 score"),
    (("miners", 0, "score"), True, "uid 1 score"),
    (("headline", "caught_pct"), 90.0, "caught_pct"),
    (("headline", "false_accusation_pct"), 20.0, "false_accusation_pct"),
    (("headline",), None, "caught_pct"),
    (("real_target_verdicts", "p15/fp8"), 0.9, "verdict on p15/fp8"),
    (("real_target_verdicts", "extra"), 0.9, "verdict on extra")])
def test_an_altered_figure_is_named(path, value, names):
    doc = copy.deepcopy(round_doc())
    at = doc
    for key in path[:-1]:
        at = at[key]
    at[path[-1]] = value
    bad, _ = check_round(doc, before())
    assert any(line.startswith(names + ":") for line in bad)


def test_an_altered_answer_or_role_changes_the_scores():
    doc = copy.deepcopy(round_doc())
    doc["miners"][1]["verdicts"]["ep-00"] = 0.1  # 2 and 3 no longer share an answer either
    assert {line[:11] for line in check_round(doc, None)[0]} >= {"uid 2 score", "uid 3 score"}
    doc = copy.deepcopy(round_doc())
    doc["plan"]["endpoints"][0]["role"] = "control"
    assert check_round(doc, None)[0]


def test_an_unprobed_miner_keeps_its_average_and_a_round_may_set_no_weights():
    doc = copy.deepcopy(round_doc())
    doc["miners"][3] |= {"unprobed": True, "ema": 0.5}
    for m in doc["miners"]:
        m["weight"] = 0.0
    assert check_round(doc, before()) == ([], True)


@pytest.mark.parametrize("broken", [
    {"plan": None}, {"miners": None}, {"miners": [{}]}, {"unavailable": 3}, {"real_target_verdicts": 1},
    {"miners": round_doc()["miners"] * 2},
    {"miners": [round_doc()["miners"][0] | {"verdicts": {"ep-00": 7}}]}])
def test_a_document_that_cannot_be_scored_is_malformed(broken):
    with pytest.raises(Malformed):
        check_round(round_doc(**broken), None)


async def run(docs: dict[int, dict], first: int, last: int, index=None) -> int:
    def route(request):
        name = request.url.path.rsplit("/", 1)[-1]
        if name == "index.json":
            return httpx.Response(200, json=index or {"rounds": []})
        doc = docs.get(int(name.removesuffix(".json")))
        return httpx.Response(404) if doc is None else httpx.Response(200, json=doc)
    async with httpx.AsyncClient(transport=httpx.MockTransport(route)) as http:
        return await rescore_rounds(first, last, base_url="https://x", http=http)


async def test_a_failed_round_leaves_the_average_alone(capsys):
    index = {"rounds": [{"id": 6, "status": "revealed"}, {"id": 5, "status": "failed"},
                        {"id": 4, "status": "revealed"}]}
    assert await run({4: round_doc(4) | before(), 6: round_doc(6)}, 5, 6, index) == 0
    assert capsys.readouterr().out.startswith("round 5: failed, nobody was scored\nround 6: MATCH  scores, "
                                              "headline, moving averages, weights\n")


async def test_after_a_round_that_cannot_be_read_the_average_is_not_checked(capsys):
    assert await run({4: round_doc(4) | before(), 6: round_doc(6)}, 5, 6) == 2
    out = capsys.readouterr().out
    assert "round 5: not checked (HTTP 404)" in out and "round 6: MATCH  scores, headline (no round" in out


async def test_results_and_exit_codes(capsys):
    good, prev = round_doc(5), round_doc(4) | {"miners": [m | {"ema": 0.5} for m in round_doc()["miners"]]}
    assert await run({4: prev, 5: good}, 5, 5) == 0
    assert "round 5: MATCH  scores, headline, moving averages, weights\n1 of 1 rounds match" in capsys.readouterr().out
    wrong = copy.deepcopy(good)
    wrong["miners"][0]["score"] = 0.9
    assert await run({4: prev, 5: wrong}, 5, 5) == 1
    assert "round 5: MISMATCH\n  uid 1 score: published 0.9, recomputed 1.000000" in capsys.readouterr().out
    assert await run({}, 5, 5) == 2
    assert await run({5: good | {"id": 6}}, 5, 5) == 2
    assert await run({5: round_doc(5, plan=None)}, 5, 5) == 2
    assert await run({4: prev | {"network": "local"}, 5: good}, 5, 5) == 0  # another chain: not its average
    assert "no round before it" in capsys.readouterr().out


async def test_text_from_a_document_cannot_forge_a_line(capsys):
    doc = copy.deepcopy(round_doc())
    doc["miners"][0]["score"] = "1\nround 5: MATCH"
    assert await run({5: doc}, 5, 5) == 1
    assert not any(line.startswith("round 5: MATCH") for line in capsys.readouterr().out.splitlines())


@pytest.mark.parametrize("argv", [["--from", "0"], ["--from", "5", "--to", "4"]])
def test_a_bad_range_is_refused(argv):
    with pytest.raises(SystemExit, match="--from"):
        main(["rescore", *argv])
