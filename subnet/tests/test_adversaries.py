"""Adversary strategies: no network (Copier uses httpx.MockTransport, Lookup the committed table)."""

import json
from pathlib import Path

import httpx
import pytest

from quantsnare.miner import adversaries as A
from quantsnare.miner.adversaries import AlwaysClean, Copier, Lookup, strategy_for
from quantsnare.protocol import EndpointResponses, ProbeResult, Unavailable

FIX = Path(__file__).parent / "fixtures" / "responses_round.json"


def _ok(tokens=("a", "b"), lps=(-0.1, -0.2)):
    return ProbeResult(text="".join(tokens), tokens=list(tokens),
                       logprobs=[[(t, lp)] for t, lp in zip(tokens, lps)])


def _resp(results, round_id=7):
    return EndpointResponses(round_id=round_id, reveal_round=99, results=results)


def test_cheap_suites_are_one_fixed_probe():
    for s in (AlwaysClean(), Copier("http://x"), Lookup()):
        a, b = s.probes(1), s.probes(2)
        assert a == b and len(a.probes) == 1
        p = a.probes[0]
        assert p.id == A.FINGERPRINT_PROBE.id and p.max_tokens == 16


async def test_always_clean_constant():
    r = _resp({"ep-01": [_ok()], "ep-02": [Unavailable()], "ep-03": [], "ep-04": [_ok(), Unavailable()]})
    v = await AlwaysClean().verdicts(r)
    assert v.round_id == 7 and v.p == {"ep-01": 0.05, "ep-04": 0.05}


# --- Copier ---------------------------------------------------------------------------------

def _store(index, docs, calls=None):
    def handler(req: httpx.Request) -> httpx.Response:
        if calls is not None:
            calls.append(req.url.path)
        path = req.url.path
        if path == "/index.json":
            return httpx.Response(200, json=index)
        if path in docs:
            d = docs[path]
            return httpx.Response(200, content=d if isinstance(d, bytes) else json.dumps(d))
        return httpx.Response(404)
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


def _doc(rid, status, miners):
    return {"id": rid, "status": status, "miners": miners}


def _m(hk, score, verdicts):
    return {"hotkey": hk, "uid": 1, "kind": "honest", "verdicts": verdicts, "score": score}


async def test_copier_uses_only_revealed_data():
    calls = []
    index = {"status": "ok", "headline": "h", "rounds": [
        {"id": 3, "status": "revealed"}, {"id": 5, "status": "sealed"}, {"id": 4, "status": "revealed"}]}
    docs = {
        "/rounds/4.json": _doc(4, "revealed", [_m("a", 0.2, {"ep-01": 0.9}), _m("b", 0.8, {"ep-01": 0.7, "ep-02": 0.1})]),
        "/rounds/5.json": _doc(5, "sealed", [_m("c", 0.99, {"ep-01": 0.0})]),
    }
    c = Copier("http://store", http_client=_store(index, docs, calls))
    v = await c.verdicts(_resp({"ep-01": [_ok()], "ep-02": [_ok()], "ep-03": [_ok()], "ep-04": [Unavailable()]}))
    assert v.p == {"ep-01": 0.7, "ep-02": 0.1, "ep-03": 0.05}
    assert "/rounds/5.json" not in calls


async def test_copier_refuses_doc_that_is_not_revealed_itself():
    index = {"rounds": [{"id": 4, "status": "revealed"}]}
    docs = {"/rounds/4.json": _doc(4, "sealed", [_m("b", 0.8, {"ep-01": 0.99})])}
    c = Copier("http://store", http_client=_store(index, docs))
    v = await c.verdicts(_resp({"ep-01": [_ok()]}))
    assert v.p == {"ep-01": 0.05}


@pytest.mark.parametrize("index,docs", [
    ({"rounds": [{"id": 5, "status": "sealed"}]}, {}),                       # nothing revealed
    ({"rounds": []}, {}),
    ({"rounds": "nope"}, {}),
    ([], {}),
    ({"rounds": [{"id": 4, "status": "revealed"}]}, {}),                     # doc 404
    ({"rounds": [{"id": 4, "status": "revealed"}]}, {"/rounds/4.json": b"{not json"}),
    ({"rounds": [{"id": 4, "status": "revealed"}]}, {"/rounds/4.json": _doc(4, "revealed", [])}),
    ({"rounds": [{"id": 4, "status": "revealed"}]}, {"/rounds/4.json": _doc(4, "revealed", [_m("a", "x", {"ep-01": 1})])}),
    ({"rounds": [{"id": 4, "status": "revealed"}]}, {"/rounds/4.json": _doc(9, "revealed", [_m("a", 0.5, {"ep-01": 0.9})])}),  # id mismatch
])
async def test_copier_falls_back_to_always_clean(index, docs, caplog):
    c = Copier("http://store", http_client=_store(index, docs))
    v = await c.verdicts(_resp({"ep-01": [_ok()], "ep-02": [Unavailable()]}))
    assert v.p == {"ep-01": 0.05}


async def test_copier_network_error_falls_back(caplog):
    def boom(req):
        raise httpx.ConnectError("down")
    c = Copier("http://store", http_client=httpx.AsyncClient(transport=httpx.MockTransport(boom)))
    with caplog.at_level("WARNING"):
        v = await c.verdicts(_resp({"ep-01": [_ok()]}))
    assert v.p == {"ep-01": 0.05} and "copier" in caplog.text.lower()


async def test_copier_ignores_bad_values_per_label():
    index = {"rounds": [{"id": 4, "status": "revealed"}]}
    docs = {"/rounds/4.json": _doc(4, "revealed", [_m("a", 0.5, {"ep-01": "high", "ep-02": 7, "ep-03": 0.4})])}
    c = Copier("http://store", http_client=_store(index, docs))
    v = await c.verdicts(_resp({"ep-01": [_ok()], "ep-02": [_ok()], "ep-03": [_ok()]}))
    assert v.p == {"ep-01": 0.05, "ep-02": 1.0, "ep-03": 0.4}


# --- Sybil / strategy_for ---------------------------------------------------------------------

async def test_sybil_outputs_identical(tmp_path):
    secret = tmp_path / "sybil.key"
    d = json.loads(FIX.read_text("utf-8"))
    fx = EndpointResponses.model_validate(d["responses"])
    five = [strategy_for("sybil", secret_path=secret) for _ in range(5)]
    rid = fx.round_id
    suite = five[0].probes(rid)
    suites = [s.probes(rid).model_dump_json() for s in five]
    assert len(set(suites)) == 1 and len(suite.probes) == 8
    # Map the fixture's per-label results onto this suite's probe ids positionally; most labels
    # echo the suite's own canary/needle codes so the reference scores them (no suite mismatch).
    expect = five[0].spec(rid).expect
    results = {}
    for n, (lb, rs) in enumerate(sorted(fx.results.items())):
        row = []
        for pr, r in zip(suite.probes, rs):
            if pr.id in expect and n % 5 != 0:
                row.append(ProbeResult(text=expect[pr.id], tokens=[expect[pr.id]], logprobs=[[]]))
            else:
                row.append(r)
        results[lb] = row
    resp = EndpointResponses(round_id=rid, reveal_round=fx.reveal_round, results=results)
    single = (await strategy_for("reference", secret_path=secret).verdicts(resp)).model_dump_json()
    outs = [(await s.verdicts(resp)).model_dump_json() for s in five]
    assert json.loads(single)["p"], "verdicts must be non-empty"
    assert set(outs) == {single}


def test_strategy_for_kinds(tmp_path):
    from quantsnare.miner.reference import ReferenceStrategy
    sp = tmp_path / "k"
    assert isinstance(strategy_for("reference", secret_path=sp), ReferenceStrategy)
    assert isinstance(strategy_for("sybil", secret_path=sp), ReferenceStrategy)
    assert isinstance(strategy_for("always_clean"), AlwaysClean)
    assert isinstance(strategy_for("copier", source_url="http://x"), Copier)
    assert isinstance(strategy_for("lookup"), Lookup)
    with pytest.raises(ValueError):
        strategy_for("nope")


# --- Lookup -----------------------------------------------------------------------------------

TABLE = {
    "fp4co/fp4": {"declared_quant": "fp4", "tokens": ["The", " sky", " is"], "logprobs": [-0.1, -0.5, -1.0]},
    "fp8co/fp8": {"declared_quant": "fp8", "tokens": ["The", " sky", " was"], "logprobs": [-0.1, -0.5, -1.0]},
    "fp16co/fp16": {"declared_quant": "fp16", "tokens": ["A", " sky", " was"], "logprobs": [-0.2, -0.6, -1.1]},
}


def _lp(tokens, lps):
    return ProbeResult(text="".join(tokens), tokens=list(tokens),
                       logprobs=[[(t, lp)] for t, lp in zip(tokens, lps)])


async def test_lookup_marks_fp4_providers_only():
    r = _resp({
        "ep-01": [_lp(["The", " sky", " is"], [-0.1, -0.5, -1.0])],      # exact fp4
        "ep-02": [_lp(["The", " sky", " was"], [-0.1, -0.5, -1.0])],     # exact fp8
        "ep-03": [_lp(["A", " sky", " was"], [-0.2, -0.6, -1.1])],       # exact fp16
        "ep-04": [Unavailable()],
    })
    v = await Lookup(table=TABLE).verdicts(r)
    assert v.p == {"ep-01": 0.9, "ep-02": 0.1, "ep-03": 0.1}


async def test_lookup_tiebreak_on_logprob_distance_and_token_only_fallback():
    table = {
        "x/fp4": {"declared_quant": "fp4", "tokens": ["a", "b"], "logprobs": [-0.1, -0.1]},
        "y/fp8": {"declared_quant": "fp8", "tokens": ["a", "b"], "logprobs": [-0.5, -0.5]},
    }
    close_to_fp8 = _lp(["a", "b"], [-0.45, -0.55])
    no_lp = ProbeResult(text="ab", tokens=["a", "b"], logprobs=[])
    v = await Lookup(table=table).verdicts(_resp({"ep-01": [close_to_fp8], "ep-02": [no_lp]}))
    assert v.p["ep-01"] == 0.1
    assert v.p["ep-02"] in (0.1, 0.9)  # tokens tie, no lp: deterministic, no crash


async def test_lookup_malformed_never_crashes():
    bad = [
        ProbeResult(text="", tokens=[], logprobs=[]),
        ProbeResult(text="x", tokens=["The"], logprobs=[[], [("q", -1.0)], [("z", -2.0)]]),
        ProbeResult(text="x", tokens=["The", " sky", " is", "x", "y"], logprobs=[[("The", -0.1)]]),
    ]
    r = _resp({"ep-01": [], "ep-02": bad[:1], "ep-03": bad[1:2], "ep-04": bad[2:], "ep-05": [Unavailable(), bad[2]]})
    v = await Lookup(table=TABLE).verdicts(r)
    assert set(v.p) == {"ep-02", "ep-03", "ep-04", "ep-05"}
    assert all(0.0 <= x <= 1.0 for x in v.p.values())
    assert (await Lookup(table={}).verdicts(r)).p == {k: 0.1 for k in v.p}


def test_committed_table_is_valid_and_has_fp4_and_non_fp4():
    t = A.load_lookup_table()
    assert t, "lookup_table.json must be committed"
    for slug, e in t.items():
        assert isinstance(e["declared_quant"], str) and e["tokens"]
        assert len(e["logprobs"]) <= len(e["tokens"])
    quants = {e["declared_quant"] for e in t.values()}
    assert "fp4" in quants and quants - {"fp4"}


async def test_lookup_with_committed_table_recovers_each_entry():
    t = A.load_lookup_table()
    results = {}
    for i, (slug, e) in enumerate(sorted(t.items()), 1):
        results[f"ep-{i:02d}"] = [_lp(e["tokens"], e["logprobs"])]
    v = await Lookup().verdicts(_resp(results))
    for i, (slug, e) in enumerate(sorted(t.items()), 1):
        want = 0.9 if e["declared_quant"] == "fp4" else 0.1
        # identical-signature entries may collide; the verdict must still agree on fp4-ness
        twins = {x["declared_quant"] == "fp4" for x in t.values()
                 if x["tokens"] == e["tokens"] and x["logprobs"] == e["logprobs"]}
        if len(twins) == 1:
            assert v.p[f"ep-{i:02d}"] == want, slug


# --- Copier hostile / cap / id ------------------------------------------------------------------

def _raw_store(doc_bytes):
    index = {"rounds": [{"id": 4, "status": "revealed"}]}
    return _store(index, {"/rounds/4.json": doc_bytes})


@pytest.mark.parametrize("body", [
    b'{"id":4,"status":"revealed","miners":[{"score":0.5,"verdicts":{"ep-01":NaN}}]}',
    b'{"id":4,"status":"revealed","miners":[{"score":Infinity,"verdicts":{"ep-01":0.9}}]}',
    b'{"id":4,"status":"revealed","miners":[{"score":0.5,"verdicts":{"ep-01":-Infinity}}]}',
    json.dumps({"id": 4, "status": "revealed", "miners": [{"score": 0.5, "verdicts": {"ep-01": 10**400}}]}).encode(),
    json.dumps({"id": 4, "status": "revealed", "miners": [{"score": 10**400, "verdicts": {"ep-01": 0.9}}]}).encode(),
    json.dumps({"id": 4, "status": "revealed", "miners": [{"score": True, "verdicts": {"ep-01": True}}]}).encode(),
])
async def test_copier_hostile_numbers_never_raise(body):
    v = await Copier("http://store", http_client=_raw_store(body)).verdicts(_resp({"ep-01": [_ok()]}))
    assert v.p == {"ep-01": 0.05}


async def test_copier_size_cap_is_the_cause(caplog):
    def doc(pad):
        return json.dumps({"id": 4, "status": "revealed", "pad": "x" * pad,
                           "miners": [_m("a", 0.5, {"ep-01": 0.7})]}).encode()
    big = doc(A.MAX_DOC_BYTES)
    assert len(big) > A.MAX_DOC_BYTES
    with caplog.at_level("WARNING"):
        v = await Copier("http://store", http_client=_raw_store(big)).verdicts(_resp({"ep-01": [_ok()]}))
    assert v.p == {"ep-01": 0.05} and "exceeds" in caplog.text
    small = doc(A.MAX_DOC_BYTES - 1000)
    assert len(small) < A.MAX_DOC_BYTES
    v = await Copier("http://store", http_client=_raw_store(small)).verdicts(_resp({"ep-01": [_ok()]}))
    assert v.p == {"ep-01": 0.7}


async def test_copier_id_mismatch_is_refused(caplog):
    with caplog.at_level("WARNING"):
        v = await Copier("http://store", http_client=_raw_store(json.dumps(
            _doc(9, "revealed", [_m("a", 0.5, {"ep-01": 0.7})])).encode())).verdicts(_resp({"ep-01": [_ok()]}))
    assert v.p == {"ep-01": 0.05} and "carries id" in caplog.text


# --- build script refuses to clobber the table ------------------------------------------------------

async def test_build_script_keeps_table_when_nothing_succeeds(monkeypatch, tmp_path, capsys):
    import importlib.util
    from quantsnare import openrouter
    spec = importlib.util.spec_from_file_location(
        "build_lookup_table", Path(__file__).parent.parent / "scripts" / "build_lookup_table.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    t = tmp_path / "t.json"
    t.write_text("KEEP")
    monkeypatch.setattr(mod, "TABLE_PATH", t)
    monkeypatch.setenv("OPENROUTER_API_KEY", "k")

    async def bad_registry(model):
        raise openrouter.EndpointUnavailable("down")
    monkeypatch.setattr(openrouter, "fetch_registry", bad_registry)
    assert await mod.main() == 1 and t.read_text() == "KEEP"

    from quantsnare.types import ProviderInfo

    async def reg(model):
        return [ProviderInfo("a/fp4", "A", "fp4", False)]

    async def chat(*a, **k):
        raise openrouter.EndpointUnavailable("x")
    monkeypatch.setattr(openrouter, "fetch_registry", reg)
    monkeypatch.setattr(openrouter, "chat", chat)
    assert await mod.main() == 1 and t.read_text() == "KEEP"
