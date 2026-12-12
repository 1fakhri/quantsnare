"""Reference detector. Detection tests replay a real recorded round (tests/fixtures/
responses_round.json, captured by scripts/calibrate_reference.py): no network anywhere.

That round is one of the calibration rounds the coefficients were fitted on, so the fixture
detection tests are in-sample regression tests (they pin behaviour), not evidence of
generalisation; the leave-one-round-out numbers live in reference_coeffs.json."""

import asyncio
import json
import math
import os
from pathlib import Path

import pytest

from quantsnare.miner import features as F
from quantsnare.miner.reference import (
    FLAG_P,
    ReferenceStrategy,
    SuiteSpec,
    build_suite,
    load_coeffs,
    load_reference_secret,
    p_mutated,
    score_round,
)
from quantsnare.protocol import (
    MAX_PROBE_TOKENS,
    MAX_PROBES,
    EndpointResponses,
    ProbeResult,
    Unavailable,
)

FIX = Path(__file__).parent / "fixtures" / "responses_round.json"
K = b"k" * 32


@pytest.fixture(scope="module")
def rnd():
    d = json.loads(FIX.read_text("utf-8"))
    spec = SuiteSpec.model_validate(d["spec"])
    resp = EndpointResponses.model_validate(d["responses"])
    return spec, resp, d["meta"]


def _labels(meta, *, role=None, family=None):
    return sorted(
        lb for lb, m in meta.items()
        if (role is None or m["role"] == role) and (family is None or m["family"] == family)
    )


def _p(spec, resp):
    return score_round(spec, resp, load_coeffs()).p


# --- suite ---------------------------------------------------------------------------------

def test_suite_is_exactly_eight_valid_probes():
    spec = build_suite(b"seed", 1)
    ids = [p.id for p in spec.probes.probes]
    assert len(ids) == MAX_PROBES == 8 and len(set(ids)) == 8
    assert ids[:7] == ["canary_echo", "needle_first", "det_repeat_a", "det_repeat_b",
                       "ref_lp_1", "ref_lp_2", "ref_lp_3"]
    assert ids[7] in ("canary_echo_2", "needle_first_2")
    assert all(1 <= p.max_tokens <= MAX_PROBE_TOKENS for p in spec.probes.probes)
    a, b = spec.probes.probes[2], spec.probes.probes[3]
    assert a.messages == b.messages and a.max_tokens == b.max_tokens
    for pid, code in spec.expect.items():
        assert pid.startswith(("canary_echo", "needle_first"))
        msg = next(p for p in spec.probes.probes if p.id == pid).messages[-1].content
        assert code in msg


def test_needle_sits_in_first_15_percent():
    for r in range(20):
        spec = build_suite(b"s", r)
        for p in spec.probes.probes:
            if p.id.startswith("needle_first"):
                text = p.messages[-1].content
                assert text.index(spec.expect[p.id]) + len(spec.expect[p.id]) <= 0.15 * len(text)


def test_suite_randomized_per_round_and_stable_per_round():
    assert build_suite(b"s", 5) == build_suite(b"s", 5)
    a, b = build_suite(b"s", 5), build_suite(b"s", 6)
    for pa, pb in zip(a.probes.probes[:7], b.probes.probes[:7]):
        assert pa.messages != pb.messages
    assert build_suite(b"other", 5) != a
    extras = {build_suite(b"s", r).probes.probes[7].id for r in range(30)}
    assert extras == {"canary_echo_2", "needle_first_2"}


def test_strategy_remembers_bounded_suites():
    s = ReferenceStrategy(K)
    first = s.probes(1)
    for r in range(2, 200):
        s.probes(r)
    assert len(s._suites) <= 64
    # evicted rounds are rebuilt from the instance seed: same suite, verdicts still map back
    assert s.spec(1).probes == first


# --- features (synthetic) ------------------------------------------------------------------

def _res(tokens, lps=None, text=None):
    return ProbeResult(text="".join(tokens) if text is None else text, tokens=tokens,
                       logprobs=lps if lps is not None else [])


def test_off_argmax_ignores_stale_lists_and_counts_sampled_tokens():
    lp0, lp1 = [("a", -0.1), ("b", -2.5)], [("a", -0.2), ("b", -2.0)]
    stale = [("x", -0.1), ("y", -3.0)]  # token not in its own list: provider bug, ignored
    r = _res(["a", "b", "q"], [lp0, lp1, stale])
    assert F.off_argmax([r]) == pytest.approx(0.5)  # 2 valid positions, 1 off-argmax
    assert F.off_argmax([_res(["a"], [])]) is None


def test_stale_copy_of_previous_list_is_ignored():
    lp = [("a", -0.1), ("b", -2.5)]
    # position 1 repeats position 0's list verbatim (speculative-decoding bug): "b" looks
    # off-argmax but the list is stale, so it is not evidence of sampling
    assert F.off_argmax([_res(["a", "b"], [lp, list(lp)])]) == 0.0


def test_jeffreys_zero_on_identical_and_positive_on_shift():
    a = [("x", -0.1), ("y", -2.4)]
    assert F.jeffreys(a, a) == 0
    assert F.jeffreys(a, [("y", -0.1), ("x", -2.4)]) > 1.0


def test_choose_reference_is_majority_agreer():
    spec = build_suite(b"s", 1)
    ids = [p.id for p in spec.probes.probes]
    lp = lambda toks: [[(t, -0.01)] for t in toks]
    major, minor = ["a", "b", "c"], ["a", "z", "z"]
    res = {}
    for lb, toks in (("ep-01", minor), ("ep-02", major), ("ep-03", major), ("ep-04", minor[:1])):
        res[lb] = [_res(toks, lp(toks)) for _ in ids]
    assert F.choose_reference(spec, res) == "ep-02"
    assert F.rank_references(spec, res) == ["ep-02", "ep-03", "ep-01", "ep-04"]


# --- v2: several references, tail logprobs ---------------------------------------------------------

CLEAN_LP = [[("a", -0.05), ("b", -3.0), ("c", -4.0)], [("b", -0.05), ("a", -3.2), ("c", -4.1)],
            [("c", -0.05), ("a", -3.1), ("b", -4.2)]]


def _shift(lps, d):
    """Same top-1 tokens, tail logprobs moved by d (what a lower-precision copy looks like)."""
    return [[(t, lp if k == 0 else lp + d) for k, (t, lp) in enumerate(pos)] for pos in lps]


def _round(spec, per_label):
    return {lb: [_res(["a", "b", "c"], lps, text=spec.expect.get(p.id, "abc")) for p in spec.probes.probes]
            for lb, lps in per_label.items()}


def test_tail_diff_sees_tail_shifts_the_jeffreys_term_barely_weighs():
    a = CLEAN_LP[0]
    assert F.tail_diff(a, a) == 0.0
    shifted = _shift([a], -1.5)[0]
    assert F.tail_diff(a, shifted) == pytest.approx((0 + 1.5 + 1.5) / 3)
    assert F.jeffreys(a, shifted) < 0.15  # tail mass is tiny: the divergence hardly moves
    assert F.tail_diff([("a", -0.1)], [("b", -0.1)]) is None  # no shared token: no evidence
    assert F.tail_diff([("a", math.nan)], [("a", -0.1)]) is None


def test_reference_features_take_the_median_of_several_references():
    """One off reference (it agrees on every token, so it ranks first) no longer drags every
    clean label's divergence up: the reference-relative features are medians over N_REFS."""
    spec = build_suite(b"s", 1)
    labels = {f"ep-{i:02d}": CLEAN_LP for i in range(2, 8)}
    labels["ep-01"] = _shift(CLEAN_LP, -2.0)  # first in the ranking on ties (smallest label)
    feats = F.round_features(spec, _round(spec, labels))
    assert F.rank_references(spec, F.usable(spec, _round(spec, labels)))[0] == "ep-01"
    for lb in labels:
        if lb != "ep-01":
            assert feats[lb]["lp_tail"] == pytest.approx(math.log10(F.LOG_EPS)), lb
            assert feats[lb]["lp_div"] == pytest.approx(math.log10(F.LOG_EPS)), lb
    assert feats["ep-01"]["lp_tail"] > math.log10(F.LOG_EPS + 1.0)


def test_a_label_is_never_its_own_reference():
    spec = build_suite(b"s", 1)
    labels = {"ep-01": _shift(CLEAN_LP, -2.0), "ep-02": CLEAN_LP, "ep-03": CLEAN_LP}
    feats = F.round_features(spec, _round(spec, labels))
    assert feats["ep-01"]["lp_tail"] > math.log10(F.LOG_EPS + 1.0)  # compared with ep-02, ep-03
    assert F.references_for("ep-02", ["ep-01", "ep-02", "ep-03"]) == ["ep-01", "ep-03"]
    assert len(F.references_for("ep-01", [f"ep-{i:02d}" for i in range(1, 20)])) == F.N_REFS


@pytest.mark.parametrize("bad", [1000.0, math.inf, -math.inf, math.nan], ids=["positive", "+inf", "-inf", "nan"])
def test_a_label_with_impossible_logprobs_is_never_a_reference(bad):
    spec = build_suite(b"s", 1)
    labels = {f"ep-{i:02d}": CLEAN_LP for i in range(1, 6)}
    res = _round(spec, labels)
    res["ep-01"] = [r.model_copy(update={"logprobs": [[(t, bad) for t, _ in pos] for pos in r.logprobs]})
                    for r in res["ep-01"]]
    assert "ep-01" not in F.rank_references(spec, res)


def test_coeffs_are_versioned(tmp_path):
    from quantsnare.miner.reference import COEFFS_VERSION
    c = load_coeffs()
    assert c.version == COEFFS_VERSION == 2
    old = json.loads(Path(load_coeffs.__wrapped__.__defaults__[0]).read_text("utf-8"))
    old.pop("version")  # a v1 file (no version key) is refused, even with matching features
    p = tmp_path / "v1.json"
    p.write_text(json.dumps(old), "utf-8")
    with pytest.raises(ValueError, match="version"):
        load_coeffs.__wrapped__(p)


def test_repeat_div_is_retired():
    """Temperature-0 repeats differ on several clean providers (batch nondeterminism): v2 drops
    the feature; sampling is caught by off_argmax."""
    assert "repeat_div" not in F.FEATURES
    assert {"lp_div", "lp_div_max", "lp_tail", "text_div", "off_argmax", "needle_miss",
            "canary_miss"} == set(F.FEATURES)
    assert set(F.REFERENCE_FEATURES) == {"lp_div", "lp_div_max", "lp_tail", "text_div"}


# --- detection on the recorded round ---------------------------------------------------------

def test_flags_system_prompt_fixture(rnd):
    spec, resp, meta = rnd
    p = _p(spec, resp)
    labels = [lb for lb in _labels(meta, family="system_prompt") if lb in p]
    assert labels
    for lb in labels:
        assert p[lb] >= FLAG_P, (lb, p[lb])


def test_flags_truncation_fixture(rnd):
    spec, resp, meta = rnd
    p = _p(spec, resp)
    labels = [lb for lb in _labels(meta, family="truncate_context") if lb in p]
    assert labels
    for lb in labels:
        assert p[lb] >= FLAG_P, (lb, p[lb])


def test_flags_sibling_swap_fixture(rnd):
    spec, resp, meta = rnd
    p = _p(spec, resp)
    labels = [lb for lb in _labels(meta, family="sibling_swap") if lb in p]
    assert labels
    for lb in labels:
        assert p[lb] >= FLAG_P, (lb, p[lb])


def test_clean_fixture_low(rnd):
    spec, resp, meta = rnd
    p = _p(spec, resp)
    labels = [lb for lb in _labels(meta, role="control") if lb in p]
    assert labels
    for lb in labels:
        assert p[lb] <= 0.3, (lb, p[lb])


def test_unavailable_endpoint_gets_no_verdict(rnd):
    spec, resp, meta = rnd
    before = set(_p(spec, resp))
    gone = _labels(meta, role="control")[0]
    assert gone in before
    results = dict(resp.results)
    results[gone] = [Unavailable()] + list(results[gone][1:])
    v = score_round(spec, resp.model_copy(update={"results": results}), load_coeffs())
    assert gone not in v.p
    assert set(v.p) == before - {gone}
    # the recorded round already has endpoints that errored live: they have no verdict either
    assert before < set(resp.results)


def test_missing_logprobs_fall_back_to_neutral(rnd):
    spec, resp, meta = rnd
    lb = _labels(meta, role="control")[-1]
    stripped = [r.model_copy(update={"logprobs": []}) for r in resp.results[lb]]
    results = dict(resp.results)
    results[lb] = stripped
    feats = F.round_features(spec, results)
    for name in F.LP_FEATURES:
        assert feats[lb][name] is None
    v = score_round(spec, resp.model_copy(update={"results": results}), load_coeffs())
    assert 0.0 <= v.p[lb] <= 1.0 and math.isfinite(v.p[lb])


def test_strategy_verdicts_pure_and_mapped_by_round(rnd):
    spec, resp, _ = rnd
    s = ReferenceStrategy(K)
    s._remember(resp.round_id, spec)
    v1 = asyncio.run(s.verdicts(resp))
    v2 = asyncio.run(s.verdicts(resp))
    assert v1 == v2 and v1.round_id == resp.round_id
    assert v1.p == score_round(spec, resp, load_coeffs()).p


# --- malformed logprobs (fix round 1, I1) --------------------------------------------------------

BAD = [1000.0, math.inf, -math.inf, math.nan]


@pytest.mark.parametrize("bad", BAD, ids=["positive", "+inf", "-inf", "nan"])
def test_bad_logprob_values_are_clamped_or_dropped(bad):
    cleaned = F._lp([("a", bad), ("b", -1.0)])
    if math.isfinite(bad):
        assert cleaned == {"a": 0.0, "b": -1.0}  # clamped to [LP_FLOOR, 0]
    else:
        assert cleaned == {"b": -1.0}  # non-finite entries are dropped
    d = F.jeffreys([("a", bad), ("b", -1.0)], [("a", -0.1), ("b", -2.4)])
    assert math.isfinite(d) and d >= 0
    assert F.jeffreys([("a", bad)], [("a", -0.1)]) >= 0
    # a token whose only entry is non-finite makes the position invalid (not evidence)
    r = _res(["a", "a"], [[("a", -0.1), ("b", -2.0)], [("a", bad), ("b", -2.0)]])
    off = F.off_argmax([r])
    assert off == 0.0


@pytest.mark.parametrize("bad", BAD, ids=["positive", "+inf", "-inf", "nan"])
def test_one_malformed_endpoint_leaves_other_verdicts_intact(rnd, bad):
    spec, resp, _ = rnd
    before = _p(spec, resp)
    ok = F.usable(spec, resp.results)
    # v2: every label's references come from the top N_REFS + 1 of the ranking; poison a label
    # outside them (poisoning drops a label from the ranking, so a reference would be replaced)
    pool = F.rank_references(spec, ok)[:F.N_REFS + 1]
    lb = next(x for x in sorted(ok) if x not in pool)
    poisoned = [r.model_copy(update={"logprobs": [[(t, bad) for t, _ in pos] for pos in r.logprobs]})
                for r in resp.results[lb]]
    results = dict(resp.results)
    results[lb] = poisoned
    after = score_round(spec, resp.model_copy(update={"results": results}), load_coeffs()).p
    assert set(after) == set(before)
    assert all(math.isfinite(x) and 0.0 <= x <= 1.0 for x in after.values())
    assert {k: v for k, v in after.items() if k != lb} == {k: v for k, v in before.items() if k != lb}


# --- persistent secret and suite-mismatch safety net (fix round 1, I2) ---------------------------

def test_reference_secret_created_once_private_and_reused(tmp_path):
    path = tmp_path / ".wallets" / "qs-miner-1" / "reference.secret"
    s1 = load_reference_secret(path)
    assert len(s1) == 32 and path.read_bytes() == s1
    if os.name == "posix":
        assert path.stat().st_mode & 0o777 == 0o600
    assert load_reference_secret(path) == s1


@pytest.mark.parametrize("content", [b"", b"x" * 31])
def test_empty_or_short_secret_refused(tmp_path, content):
    path = tmp_path / "reference.secret"
    path.write_bytes(content)
    with pytest.raises(ValueError):
        load_reference_secret(path)
    with pytest.raises(ValueError):
        ReferenceStrategy(content)


def _clean_answers(spec, n=5):
    """n identical, well-behaved endpoints that answer every canary/needle correctly."""
    lp = [[("x", -0.01), ("y", -5.0)], [("y", -0.02), ("x", -4.0)]]
    out = {}
    for k in range(1, n + 1):
        out[f"ep-{k:02d}"] = [
            _res(["x", "y"], lp, text=spec.expect.get(p.id, "xy")) for p in spec.probes.probes
        ]
    return out


def test_restart_with_same_secret_file_reproduces_suite_and_verdicts(tmp_path):
    path = tmp_path / "reference.secret"
    before_restart = ReferenceStrategy(load_reference_secret(path))
    suite = before_restart.probes(77)
    responses = EndpointResponses(round_id=77, reveal_round=1,
                                  results=_clean_answers(before_restart.spec(77)))
    v1 = asyncio.run(before_restart.verdicts(responses))
    after_restart = ReferenceStrategy(load_reference_secret(path))  # new process, same file
    assert after_restart.probes(77) == suite
    v2 = asyncio.run(after_restart.verdicts(responses))
    assert v1 == v2 and len(v1.p) == 5 and all(p <= 0.3 for p in v1.p.values())


def test_mismatched_secret_returns_no_verdicts_not_mass_accusation(rnd, caplog):
    good = ReferenceStrategy(K)
    responses = EndpointResponses(round_id=77, reveal_round=1, results=_clean_answers(good.spec(77)))
    assert len(asyncio.run(good.verdicts(responses)).p) == 5
    rotated = ReferenceStrategy(b"z" * 32)  # restarted with a different secret
    with caplog.at_level("WARNING"):
        assert asyncio.run(rotated.verdicts(responses)).p == {}
    assert "suite mismatch" in caplog.text
    _, resp, _ = rnd  # real recorded round answered a different suite: no verdicts either
    assert asyncio.run(rotated.verdicts(resp)).p == {}


# --- too few labels for a reference (fix round 1, M3) ---------------------------------------------

def _subset(resp, labels):
    return resp.model_copy(update={"results": {lb: resp.results[lb] for lb in labels}})


def test_two_disagreeing_labels_use_neutral_reference_features(rnd):
    spec, resp, meta = rnd
    ok = F.usable(spec, resp.results)
    ctl = next(lb for lb in _labels(meta, role="control") if lb in ok)
    swap = next(lb for lb in _labels(meta, family="sibling_swap") if lb in ok)
    trunc = next(lb for lb in _labels(meta, family="truncate_context") if lb in ok)
    c = load_coeffs()
    ps = []
    for partner in (swap, trunc):
        sub = _subset(resp, [ctl, partner])
        feats = F.round_features(spec, sub.results)
        for lb in (ctl, partner):
            for name in F.REFERENCE_FEATURES:
                assert feats[lb][name] is None
        v = score_round(spec, sub, c)
        assert set(v.p) == {ctl, partner}
        assert v.p[ctl] == p_mutated(feats[ctl], c)
        ps.append(v.p[ctl])
    # the control's verdict does not depend on which disagreeing peer it was paired with
    assert ps[0] == ps[1] and ps[0] <= 0.3


def test_single_label_gets_neutral_reference_features(rnd):
    spec, resp, meta = rnd
    ok = F.usable(spec, resp.results)
    ctl = next(lb for lb in _labels(meta, role="control") if lb in ok)
    sub = _subset(resp, [ctl])
    feats = F.round_features(spec, sub.results)
    assert all(feats[ctl][n] is None for n in F.REFERENCE_FEATURES)
    v = score_round(spec, sub, load_coeffs())
    assert set(v.p) == {ctl} and math.isfinite(v.p[ctl])


# --- detector v2, fix round 1 ----------------------------------------------------------------------

def test_fitted_weights_are_all_non_negative():
    """I-1: every feature is "bigger = more suspicious", so no fitted weight may be negative
    (a negative weight is a monotonicity hole a degraded provider could drift into)."""
    c = load_coeffs()
    assert all(w >= 0 for w in c.weights), dict(zip(c.features, c.weights))


@pytest.mark.parametrize("bad", BAD, ids=["positive", "+inf", "-inf", "nan"])
def test_poisoned_top_reference_moves_other_verdicts_little(rnd, bad):
    """M-1: a provider in the reference pool returning impossible logprobs drops out of the
    ranking; the medians over the remaining references keep every other verdict close."""
    spec, resp, _ = rnd
    before = _p(spec, resp)
    top = F.rank_references(spec, F.usable(spec, resp.results))[0]
    results = dict(resp.results)
    results[top] = [r.model_copy(update={"logprobs": [[(t, bad) for t, _ in pos] for pos in r.logprobs]})
                    for r in resp.results[top]]
    after = score_round(spec, resp.model_copy(update={"results": results}), load_coeffs()).p
    assert set(after) == set(before)
    for lb in before:
        if lb == top:
            continue
        assert abs(after[lb] - before[lb]) < 0.2, (lb, before[lb], after[lb])
        assert (after[lb] >= FLAG_P) == (before[lb] >= FLAG_P), (lb, before[lb], after[lb])


def test_no_label_qualifies_as_a_reference(caplog):
    """M-5: every label carries an impossible logprob, so none can be a reference: every
    reference-relative feature is neutral, nobody is accused, and the round logs a warning."""
    spec = build_suite(b"s", 1)
    res = _round(spec, {f"ep-{i:02d}": CLEAN_LP for i in range(1, 6)})
    for lb in res:
        res[lb] = [r.model_copy(update={"logprobs": [[(t, math.nan) for t, _ in pos] for pos in r.logprobs]})
                   for r in res[lb]]
    assert F.rank_references(spec, res) == []
    with caplog.at_level("WARNING", logger="quantsnare.miner.features"):
        feats = F.round_features(spec, res)
    assert "no label qualifies as a reference" in caplog.text
    for f in feats.values():
        assert all(f[n] is None for n in F.REFERENCE_FEATURES)
    v = score_round(spec, EndpointResponses(round_id=1, reveal_round=1, results=res), load_coeffs())
    assert len(v.p) == 5 and all(p <= 0.3 for p in v.p.values())


def test_verdicts_are_scored_off_the_event_loop(rnd, monkeypatch):
    """M-4: scoring is CPU-bound (~0.2 s a round, more for long top-k lists): it runs in a
    worker thread so the miner's event loop keeps serving."""
    import threading

    import quantsnare.miner.reference as ref
    spec, resp, _ = rnd
    seen = []
    real = ref.score_round

    def spy(*a, **kw):
        seen.append(threading.get_ident())
        return real(*a, **kw)

    monkeypatch.setattr(ref, "score_round", spy)
    s = ReferenceStrategy(K)
    s._remember(resp.round_id, spec)
    v = asyncio.run(s.verdicts(resp))
    assert seen and seen[0] != threading.get_ident()
    assert v.p == real(spec, resp, load_coeffs()).p
