"""scripts/prediction_check.py: the published prediction is scored by its own rules."""

import importlib.util
from pathlib import Path

import pytest

_PATH = Path(__file__).resolve().parents[1] / "scripts" / "prediction_check.py"
_spec = importlib.util.spec_from_file_location("prediction_check", _PATH)
pc = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(pc)


def rows(n, flagged):
    return [{"flagged": i < flagged} for i in range(n)]


def doc(**kw):
    def ep(label, role, family=None, params=None):
        return {"label": label, "role": role, "family": family, "params": params,
                "provider_slug": f"p-{label}"}

    mix = {"fp4_permille": 400, "fp4_slug": "x/fp4"}
    return {"id": 22, "status": "revealed", "unavailable": [], "plan": {"endpoints": [
        ep("ep-01", "plant", "fp4_dilution", mix), ep("ep-02", "plant", "fp4_dilution", mix),
        ep("ep-03", "plant", "sampling", {}), ep("ep-04", "control"), ep("ep-05", "control"),
        ep("ep-06", "target"), ep("ep-07", "plant", "fp4_dilution", mix)]},
        "served": {f"ep-0{i}": {"calls": 17, "mixed": m} for i, m in ((1, 9), (2, 0), (7, 5))},
        "miners": [{"kind": "sybil", "verdicts": {"ep-04": 0.9}},
                   {"kind": "reference", "verdicts": {"ep-01": 0.6, "ep-02": 0.9, "ep-03": 0.9, "ep-04": 0.599,
                                                      "ep-05": 0.639, "ep-06": 0.9}}]} | kw


def test_it_counts_the_reference_miner_on_served_mixes_and_controls_only():
    plants, controls = pc.read_round(doc())
    assert [(r["label"], r["flagged"]) for r in plants] == [("ep-01", True), ("ep-07", False)]  # no answer: a miss
    assert [(r["label"], r["flagged"]) for r in controls] == [("ep-04", False), ("ep-05", True)]
    plants, controls = pc.read_round(doc(unavailable=["ep-01", "ep-05"]))
    assert [r["label"] for r in plants + controls] == ["ep-07", "ep-04"]


@pytest.mark.parametrize("plants, controls, says", [
    ((3, 2), (5, 1), "Not decided"), ((40, 22), (50, 1), "PASSED"), ((40, 21), (50, 0), "FAILED"),
    ((19, 0), (5, 0), "FAILED"), ((18, 0), (5, 0), "Not decided"), ((3, 3), (5, 2), "FAILED"),
    ((40, 40), (49, 0), "Not decided")])
def test_the_verdict_follows_the_published_rule(plants, controls, says):
    assert pc.verdict(rows(*plants), rows(*controls)).startswith(says)


def test_only_the_first_draws_decide():
    late = rows(40, 22) + rows(10, 0), rows(50, 1) + rows(10, 10)
    assert pc.verdict(*late) == "PASSED."


def test_the_report_names_a_flagged_control():
    text = pc.report([doc()])
    assert "- Round 22, ep-05: `p-ep-05` at 0.639" in text and "14 of 34 calls (41%)" in text
    assert pc.report([]).count("| 0 | 0 of") == 2
