"""scripts/calibrate_reference.py: v2 labels, multi-suite collection and evaluation metrics.
No network: the registry and chat are faked."""

import gzip
import importlib.util
import json
from pathlib import Path

import pytest

from quantsnare import openrouter
from quantsnare.types import ChatResult, ProviderInfo

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "calibrate_reference.py"


@pytest.fixture(scope="module")
def cal():
    spec = importlib.util.spec_from_file_location("calibrate_reference", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# --- labels (lead ruling: plants 1, controls 0 w3, low-bit declared targets 1, rest excluded) ---

@pytest.mark.parametrize("quant,low", [("fp4", True), ("int4", True), ("int3", True), ("fp3", True),
                                       ("int2", True), ("fp8", False), ("fp6", False), ("int8", False),
                                       ("fp16", False), ("bf16", False), ("unknown", False), ("", False)])
def test_low_bit(cal, quant, low):
    assert cal.is_low_bit(quant) is low


@pytest.mark.parametrize("role,quant,want", [
    ("plant", "fp8", (1.0, 1.0)),
    ("plant", "fp4", (1.0, 1.0)),
    ("plant", "unknown", (1.0, 1.0)),
    ("control", "fp8", (0.0, 3.0)),
    ("control", "fp16", (0.0, 3.0)),
    ("control", "unknown", (0.0, 3.0)),  # legacy rounds: drawn before the control-pool fix
    ("control", "fp4", (1.0, 1.0)),  # legacy: an fp4 control is degraded by the B2 ruling
    ("target", "fp4", (1.0, 1.0)),
    ("target", "int4", (1.0, 1.0)),
    ("target", "fp8", None),
    ("target", "unknown", None),
])
def test_label(cal, role, quant, want):
    assert cal.label({"role": role, "declared_quant": quant}) == want



def test_label_needs_declared_quant(cal):
    with pytest.raises(KeyError):
        cal.label({"role": "target"})


# --- metrics -----------------------------------------------------------------------------------

def _row(rd, suite, lb, kind, y, w, family=None):
    return {"round": rd, "suite": suite, "label": lb, "kind": kind, "y": y, "w": w, "family": family}


def test_subnet_score_matches_the_scoring_rule(cal):
    from quantsnare.scoring import _brier_success
    items = [(0.9, "plant"), (0.2, "plant"), (0.1, "control"), (0.7, "control")]
    s = _brier_success(items)
    s0 = _brier_success([(0.5, r) for _, r in items])
    want = max(0.0, (s - s0) / (1 - s0))
    got = cal.subnet_score([(0.9, 1.0, 1.0), (0.2, 1.0, 1.0), (0.1, 0.0, 3.0), (0.7, 0.0, 3.0)])
    assert got == pytest.approx(want)
    assert cal.subnet_score([(0.5, 1.0, 1.0), (0.5, 0.0, 3.0)]) == 0.0


def test_metrics_report_fp4_controls_skill_and_suite_spread(cal):
    rs = [
        _row(0, 0, "a", "plant", 1.0, 1.0, "sampling"), _row(0, 1, "a", "plant", 1.0, 1.0, "sampling"),
        _row(0, 0, "b", "control", 0.0, 3.0), _row(0, 1, "b", "control", 0.0, 3.0),
        _row(0, 0, "c", "low_bit", 1.0, 1.0), _row(0, 1, "c", "low_bit", 1.0, 1.0),
    ]
    ps = [0.9, 0.7, 0.1, 0.7, 0.8, 0.4]
    m = cal.metrics(rs, ps)
    assert m["low_bit_mean_p"] == pytest.approx(0.6)
    assert m["low_bit_flagged"] == "1/2"
    assert m["false_accusation_at_0.6"] == "1/2"
    assert m["detection_at_0.6"] == {"sampling": "2/2"}
    assert m["plant_catch_at_0.6"] == "2/2"
    # per-label spread across suites: |0.9-0.7|/2, |0.1-0.7|/2, |0.8-0.4|/2 (population SD)
    assert m["suite_sd_p"] == pytest.approx(((0.1 ** 2 + 0.3 ** 2 + 0.2 ** 2) / 3) ** 0.5, abs=1e-4)
    wb = sum(w * (p - y) ** 2 for (y, w), p in zip([(1, 1), (1, 1), (0, 3), (0, 3), (1, 1), (1, 1)], ps)) / 6
    wb0 = sum(w * 0.25 for w in (1, 1, 3, 3, 1, 1)) / 6
    assert m["brier_skill"] == pytest.approx(1 - wb / wb0, abs=1e-4)
    s0 = cal.subnet_score([(0.9, 1.0, 1.0), (0.1, 0.0, 3.0)])
    s1 = cal.subnet_score([(0.7, 1.0, 1.0), (0.7, 0.0, 3.0)])
    assert m["subnet_score_mean"] == pytest.approx((s0 + s1) / 2, abs=1e-4)
    assert m["suite_sd_subnet_score"] == pytest.approx(abs(s0 - s1) / 2, abs=1e-4)


# --- multi-suite collection (no network) ---------------------------------------------------------

REG = [
    ProviderInfo("cerebras/fp16", "Cerebras", "fp16", True),
    ProviderInfo("a/fp8", "A", "fp8", False),
    ProviderInfo("b/fp8", "B", "fp8", False),
    ProviderInfo("c/fp4", "C", "fp4", False),
]


@pytest.fixture
def fake_router(monkeypatch):
    calls = []

    async def registry(model):
        return list(REG)

    async def chat(provider_slug, model, messages, max_tokens=16, temperature=0.0, top_p=None, api_key=""):
        calls.append((provider_slug, model, messages[-1]["content"][:40]))
        return ChatResult(text="x", tokens=["x"], logprobs=[[("x", -0.1)]], cost_usd=0.0001)

    monkeypatch.setattr(openrouter, "fetch_registry", registry)
    monkeypatch.setattr(openrouter, "chat", chat)
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")
    return calls


def _args(cal, out, **kw):
    ns = cal.parser().parse_args([])
    ns.out = str(out)
    for k, v in kw.items():
        setattr(ns, k, v)
    return ns


async def test_collect_writes_one_record_per_suite_with_shared_plan(cal, fake_router, tmp_path):
    await cal.collect(_args(cal, tmp_path, rounds=1, start=3, suites=3, budget=1.0))
    files = sorted(p.name for p in tmp_path.glob("round_*.json.gz"))
    assert files == ["round_03.json.gz", "round_03_s1.json.gz", "round_03_s2.json.gz"]
    recs = [json.loads(gzip.decompress((tmp_path / f).read_bytes())) for f in files]
    assert [r["suite"] for r in recs] == [0, 1, 2]
    assert all(r["round_index"] == 3 for r in recs)
    assert recs[0]["meta"] == recs[1]["meta"] == recs[2]["meta"]  # one plan, three suites
    assert len({json.dumps(r["spec"], sort_keys=True) for r in recs}) == 3  # different secrets
    assert all("declared_quant" in m for m in recs[0]["meta"].values())
    # suite 0 is the legacy suite: same secret and seed as the single-suite rounds
    from quantsnare.miner.reference import build_suite
    assert recs[0]["spec"] == build_suite(cal.suite_secret(0), cal.round_seed(_args(cal, tmp_path), 3)).model_dump()
    assert cal.suite_secret(0) == b"calibration"


async def test_withheld_collection_refuses_the_training_directory(cal, fake_router, tmp_path):
    with pytest.raises(SystemExit):
        await cal.collect(_args(cal, cal.DATA, rounds=1, withheld=True))


async def test_withheld_collection_includes_a_withheld_plant_when_available(cal, fake_router, tmp_path,
                                                                            monkeypatch):
    class Hidden:
        name = "hidden_family"
        withheld = True

        def sample_params(self, rng):
            return {}

        async def call(self, chat_fn, provider_slug, model, messages, max_tokens, params, rng):
            return await chat_fn(provider_slug, model, messages, max_tokens=max_tokens)

    real = cal.load_families
    monkeypatch.setattr(cal, "load_families",
                        lambda include_withheld: real(False) + ([Hidden()] if include_withheld else []))
    await cal.collect(_args(cal, tmp_path, rounds=1, withheld=True))
    rec = json.loads(gzip.decompress((tmp_path / "round_00.json.gz").read_bytes()))
    assert any(m["family"] == "hidden_family" for m in rec["meta"].values())


# --- fix round 1 -----------------------------------------------------------------------------------

def test_lambda_search_has_a_floor(cal):
    """I-1: below ~0.01 the L2 does nothing and collinear features flip sign (text_div went
    negative at 0.001); the LORO search never goes below the floor."""
    assert cal.LAMBDA_FLOOR == 0.01
    assert min(cal.LAMBDAS) >= cal.LAMBDA_FLOOR


def test_metrics_report_the_low_bit_target_mean_separately(cal):
    rs = [dict(_row(0, 0, "a", "plant", 1.0, 1.0, "sampling"), role="plant"),
          dict(_row(0, 0, "b", "control", 0.0, 3.0), role="control"),
          dict(_row(0, 0, "c", "low_bit", 1.0, 1.0), role="target"),
          dict(_row(0, 0, "d", "low_bit", 1.0, 1.0), role="target"),
          dict(_row(0, 0, "e", "low_bit", 1.0, 1.0), role="control")]  # legacy fp4 control
    m = cal.metrics(rs, [0.9, 0.1, 0.8, 0.5, 0.2])
    assert m["low_bit_mean_p"] == pytest.approx(0.5)
    assert m["low_bit_target_mean_p"] == pytest.approx(0.65)
    assert m["low_bit_target_flagged"] == "1/2"


@pytest.mark.parametrize("inside", ["scripts/blind", "tests/fixtures/blind", "../blind"])
async def test_withheld_collection_refuses_any_path_inside_the_repo(cal, fake_router, inside):
    """M-3: withheld rounds name the withheld family in meta: never anywhere they could be committed."""
    with pytest.raises(SystemExit):
        await cal.collect(_args(cal, cal.ROOT / inside, rounds=1, withheld=True))


def test_v1_comparison_script_runs(tmp_path):
    """M-2: scripts/compare_detector_v1.py reproduces the report's v1 column. Smoke run on two
    saved rounds, with the current features.py standing in for v1's."""
    import shutil
    import subprocess
    import sys
    root = SCRIPT.parent.parent
    data = tmp_path / "data"
    data.mkdir()
    for f in ("round_00.json.gz", "round_01.json.gz"):
        shutil.copy(root / "scripts" / "calibration_data" / f, data / f)
    out = subprocess.run(
        [sys.executable, str(root / "scripts" / "compare_detector_v1.py"),
         "--v1-features", str(root / "quantsnare" / "miner" / "features.py"), "--data", str(data)],
        capture_output=True, text=True, timeout=300, check=True)
    rep = json.loads(out.stdout)
    assert set(rep) == {"v1", "v2"}
    for side in rep.values():
        assert {"lambda", "loro"} <= set(side)
        assert {"low_bit_target_mean_p", "false_accusation_at_0.6", "suite_sd_subnet_score",
                "brier_skill", "plant_catch_at_0.6"} <= set(side["loro"])


# --- polish batch 1: collect mode draws the validator's pools -----------------------------------

async def test_collect_passes_the_excluded_clean_providers_to_make_plan(cal, fake_router, tmp_path,
                                                                         monkeypatch):
    """Newly collected rounds must match the validator's pools: an owner-excluded provider
    (QS_EXCLUDED_CLEAN_PROVIDERS) is never a control or a plant base, only a target."""
    monkeypatch.setenv("QS_EXCLUDED_CLEAN_PROVIDERS", "b/fp8")
    seen = []
    real = cal.make_plan

    def spy(*a, **kw):
        seen.append(kw.get("excluded"))
        return real(*a, **kw)

    monkeypatch.setattr(cal, "make_plan", spy)
    await cal.collect(_args(cal, tmp_path, rounds=4, budget=1.0))
    assert seen == [frozenset({"b/fp8"})] * 4
    for f in tmp_path.glob("round_*.json.gz"):
        meta = json.loads(gzip.decompress(f.read_bytes()))["meta"]
        assert all(m["role"] == "target" for m in meta.values() if m["provider_slug"] == "b/fp8")


# --- detector v3: recalibrated probability, public families only ----------------------------------

def _rec(rd, kind, x, slug="a/fp8", quant="fp8", suite=0):
    """A row whose single informative feature is `x`."""
    from quantsnare.miner import features as F
    f = {n: 0.0 for n in F.FEATURES} | {"lp_div": x}
    return {"round": rd, "suite": suite, "label": f"{kind}{x}", "kind": kind, "y": float(kind != "control"),
            "w": 3.0 if kind == "control" else 1.0, "role": kind, "family": None, "slug": slug, "quant": quant, "f": f}


def test_scored_pool_keeps_only_controls_the_validator_can_draw(cal, monkeypatch):
    monkeypatch.delenv("QS_EXCLUDED_CLEAN_PROVIDERS", raising=False)
    keep = [_rec(0, "control", 0.0), _rec(0, "control", 0.0, "c/fp16", "fp16"),
            _rec(0, "plant", 0.0, "wafer/fp8"), _rec(0, "plant", 0.0, "m", "unknown"),
            _rec(0, "low_bit", 0.0, "d/fp4", "fp4")]
    drop = [_rec(0, "control", 0.0, "wafer/fp8"), _rec(0, "control", 0.0, "m", "unknown")]
    assert cal.scored_pool(keep + drop) == keep


def test_recalibration_recovers_a_known_slope_and_intercept(cal):
    import math
    # at each logit x, rows of both classes weighted by the true probability sigmoid(2x + 1)
    rs, ps = [], []
    for x in (-3.0, -2.0, -1.0, -0.5, 0.0, 0.5, 1.0):
        q = 1 / (1 + math.exp(-(2 * x + 1)))
        for y, w in ((1.0, q), (0.0, 1 - q)):
            rs.append({"round": 0, "suite": 0, "y": y, "w": w})
            ps.append(1 / (1 + math.exp(-x)))
    slope, intercept = cal.fit_recalibration(rs, ps)
    assert (slope, intercept) == (pytest.approx(2.0, abs=1e-6), pytest.approx(1.0, abs=1e-6))


def test_fold_is_the_same_map_on_the_final_probability(cal):
    """The recalibration lives in the coefficients: the miner's code does not change."""
    import math

    from quantsnare.miner.reference import load_coeffs, p_mutated
    c = load_coeffs()
    new = cal.fold(c, 1.7, 0.9)
    for feats in ({}, {"lp_div": -1.5, "lp_tail": -0.4}, {"off_argmax": 0.1, "lp_div_max": None}):
        p = p_mutated(feats, c)
        want = 1 / (1 + math.exp(-(1.7 * math.log(p / (1 - p)) + 0.9)))
        assert p_mutated(feats, new) == pytest.approx(want, abs=1e-9)
    assert (new.neutral, new.mean, new.scale) == (c.neutral, c.mean, c.scale)


def test_held_out_round_never_shapes_its_own_recalibration(cal):
    rs = [_rec(rd, k, x) for rd in range(4) for k, x in (("control", 0.0), ("plant", 1.0), ("control", 0.6),
                                                         ("plant", 0.4))]
    ps = [0.1 + 0.05 * rd + 0.5 * r["f"]["lp_div"] for rd in range(4) for r in rs[:4]]
    a = cal.loro_recalibrated(rs, ps)
    flipped = [dict(r, y=1.0 - r["y"]) if r["round"] == 2 else r for r in rs]
    b = cal.loro_recalibrated(flipped, ps)
    for i, r in enumerate(rs):
        if r["round"] == 2:
            assert a[i] == b[i]
    assert a != b  # the other rounds' maps did see round 2


def test_refit_refuses_rounds_with_an_undocumented_family(cal):
    """The detector is never trained on the withheld family."""
    ok = {"round_index": 0, "suite": 0, "meta": {"ep-01": {"family": "sampling"}, "ep-02": {"family": None}}}
    cal.check_public([ok])
    with pytest.raises(SystemExit):
        cal.check_public([ok, {**ok, "meta": {"ep-01": {"family": "hidden_family"}}}])


def test_committed_coefficients_are_the_refit_of_the_committed_public_rounds(cal, tmp_path, monkeypatch):
    committed = json.loads(cal.COEFFS_PATH.read_text("utf-8"))
    monkeypatch.delenv("QS_EXCLUDED_CLEAN_PROVIDERS", raising=False)
    monkeypatch.setattr(cal, "COEFFS_PATH", tmp_path / "coeffs.json")
    monkeypatch.setattr(cal, "FIXTURE", tmp_path / "fixture.json")
    cal.refit(cal.parser().parse_args(["--refit"]))
    got = json.loads((tmp_path / "coeffs.json").read_text("utf-8"))
    assert got["weights"] == pytest.approx(committed["weights"], rel=1e-6)
    assert got["bias"] == pytest.approx(committed["bias"], rel=1e-6)
    rep = committed["fit"]
    assert rep["detector"] == 3
    assert rep["recalibration"]["slope"] > 0  # monotone: the order of endpoints never changes
    before, after = rep["leave_one_round_out"]["before"], rep["leave_one_round_out"]["after"]
    assert after["weighted_brier"] < before["weighted_brier"]
    assert after["false_accusation_at_0.6"].startswith("0/")
