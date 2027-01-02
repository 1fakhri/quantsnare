import asyncio
import random
import sys
import textwrap

import pytest

from quantsnare import mutations
from quantsnare.mutations import (
    SIBLING_FALLBACK_SLUG,
    SIBLING_MODEL,
    SIBLING_SLUGS,
    SYSTEM_PROMPTS,
    Sampling,
    SiblingDilution,
    SiblingSwap,
    SystemPrompt,
    TruncateContext,
    load_families,
)
from quantsnare.types import ChatResult

DOCUMENTED = {"system_prompt", "truncate_context", "sampling", "sibling_swap", "sibling_dilution"}
MODEL = "qwen/qwen3.8-27b"
MSGS = [{"role": "user", "content": "x" * 500}]


class Rec:
    def __init__(self):
        self.calls = []

    async def __call__(self, provider_slug, model, messages, *, max_tokens, temperature=0,
                       top_p=None, extra=None, prices=None):
        self.calls.append({"slug": provider_slug, "model": model, "messages": messages,
                           "max_tokens": max_tokens, "temperature": temperature, "top_p": top_p})
        return ChatResult("ok", [], [], 0.0)


def run(fam, params, slug="cerebras", msgs=None, seed=0, rec=None):
    rec = rec or Rec()
    asyncio.run(fam.call(rec, slug, MODEL, msgs or MSGS, 32, params, random.Random(seed)))
    return rec


def test_registry_constants():
    assert SIBLING_MODEL == "qwen/qwen3.8-flash"
    assert SIBLING_SLUGS == {"alibaba", "alibaba/us-east-1"}
    assert SIBLING_FALLBACK_SLUG == "alibaba"
    assert len(SYSTEM_PROMPTS) == 12 and len(set(SYSTEM_PROMPTS)) == 12


def test_system_prompt_prepends():
    c = run(SystemPrompt(), {"prompt_idx": 3}).calls[0]
    assert c["messages"][0] == {"role": "system", "content": SYSTEM_PROMPTS[3]}
    assert c["messages"][1:] == MSGS and c["temperature"] == 0 and c["slug"] == "cerebras"
    assert MSGS[0]["role"] == "user" and len(MSGS) == 1  # input untouched


def test_system_prompt_merges_existing():
    msgs = [{"role": "system", "content": "base"}, {"role": "user", "content": "hi"}]
    c = run(SystemPrompt(), {"prompt_idx": 0}, msgs=msgs).calls[0]
    assert len(c["messages"]) == 2
    assert c["messages"][0]["content"].startswith(SYSTEM_PROMPTS[0]) and c["messages"][0]["content"].endswith("base")
    assert msgs[0]["content"] == "base"


def test_truncate_drops_prefix_of_user_content():
    msgs = [{"role": "system", "content": "s"}, {"role": "user", "content": "a" * 100},
            {"role": "assistant", "content": "b" * 100}, {"role": "user", "content": "c" * 100}]
    c = run(TruncateContext(), {"drop_permille": 500}, msgs=msgs).calls[0]["messages"]
    assert c[0]["content"] == "s" and c[2]["content"] == "b" * 100
    assert c[1]["content"] == "" and c[3]["content"] == "c" * 100  # 100 of 200 chars dropped, in order
    assert msgs[1]["content"] == "a" * 100


def test_truncate_shortens_first_user_message():
    c = run(TruncateContext(), {"drop_permille": 300}).calls[0]["messages"][0]["content"]
    assert len(c) == 350


def test_sampling():
    c = run(Sampling(), {"temperature_milli": 900, "top_p_milli": 800}).calls[0]
    assert c["temperature"] == 0.9 and c["top_p"] == 0.8


def test_sibling_swap_same_or_fallback():
    assert run(SiblingSwap(), {}, slug="alibaba/us-east-1").calls[0]["slug"] == "alibaba/us-east-1"
    c = run(SiblingSwap(), {}, slug="cerebras").calls[0]
    assert c["slug"] == SIBLING_FALLBACK_SLUG and c["model"] == SIBLING_MODEL


@pytest.mark.parametrize("permille", [250, 400, 600])
def test_dilution_fraction(permille):
    fam, rec, rng = SiblingDilution(), Rec(), random.Random(7)
    for _ in range(400):
        asyncio.run(fam.call(rec, "together", MODEL, MSGS, 8, {"sibling_permille": permille}, rng))
    frac = sum(c["model"] == SIBLING_MODEL for c in rec.calls) / 400
    assert abs(frac - permille / 1000) <= 0.08
    assert all(c["slug"] == SIBLING_FALLBACK_SLUG for c in rec.calls if c["model"] == SIBLING_MODEL)
    assert all(c["slug"] == "together" for c in rec.calls if c["model"] == MODEL)


@pytest.mark.parametrize("fam", [SystemPrompt(), TruncateContext(), Sampling(), SiblingSwap(), SiblingDilution()])
def test_sample_params_in_range_int_str(fam):
    rng = random.Random(3)
    for _ in range(200):
        p = fam.sample_params(rng)
        assert all(type(v) in (int, str) for v in p.values())
        if fam.name == "system_prompt": assert 0 <= p["prompt_idx"] <= 11
        if fam.name == "truncate_context": assert 200 <= p["drop_permille"] <= 600
        if fam.name == "sampling": assert 600 <= p["temperature_milli"] <= 1200 and 700 <= p["top_p_milli"] <= 950
        if fam.name == "sibling_swap": assert p == {}
        if fam.name == "sibling_dilution": assert 250 <= p["sibling_permille"] <= 600
    assert not fam.withheld


def test_withheld_absent_ok(monkeypatch):
    monkeypatch.setattr(mutations, "WITHHELD_MODULE", "quantsnare_no_such_pkg._withheld")
    assert {f.name for f in load_families(include_withheld=True)} == DOCUMENTED
    assert len(load_families(include_withheld=False)) == 5


def test_withheld_loaded_when_present(tmp_path, monkeypatch):
    pkg = tmp_path / "quantsnare_fake"
    (pkg / "_withheld").mkdir(parents=True)
    (pkg / "__init__.py").write_text("")
    (pkg / "_withheld" / "__init__.py").write_text(textwrap.dedent("""
        class Secret:
            name = "secret_family"; withheld = True
            def sample_params(self, rng): return {}
            async def call(self, *a, **k): raise NotImplementedError
        def families(): return [Secret()]
    """))
    monkeypatch.syspath_prepend(str(tmp_path))
    monkeypatch.setattr(mutations, "WITHHELD_MODULE", "quantsnare_fake._withheld")
    fams = load_families(include_withheld=True)
    assert len(fams) == 6 and fams[-1].withheld and fams[-1].name not in DOCUMENTED
    assert len(load_families(include_withheld=False)) == 5


def test_withheld_other_import_error_propagates(tmp_path, monkeypatch):
    pkg = tmp_path / "quantsnare_bad"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("import nonexistent_dep_xyz\n")
    monkeypatch.syspath_prepend(str(tmp_path))
    monkeypatch.setattr(mutations, "WITHHELD_MODULE", "quantsnare_bad")
    with pytest.raises(ImportError):
        load_families(include_withheld=True)
    sys.modules.pop("quantsnare_bad", None)


def test_second_providers_of_the_documented_families():
    fams = {f.name: f for f in load_families(include_withheld=False)}
    other = (SIBLING_FALLBACK_SLUG, SIBLING_MODEL)
    for name, fam in fams.items():
        params = fam.sample_params(random.Random(1))
        found = mutations.second_provider(fam, "cerebras", params, MODEL)
        assert found == (other if name.startswith("sibling") else None), name
        rec = run(fam, params, seed=3)  # it is the one the family really calls
        assert {(c["slug"], c["model"]) for c in rec.calls} <= {("cerebras", MODEL), found}
    assert mutations.second_providers(fams.values(), ["cerebras", "alibaba/us-east-1"], MODEL) == {
        other, ("alibaba/us-east-1", SIBLING_MODEL)}


def test_a_slug_param_names_a_second_provider():
    class Fam:
        def sample_params(self, rng):
            return {"n": 1, "fp4_slug": rng.choice(["a/fp4", "b/fp4"])}

    assert mutations.second_provider(Fam(), "x", {"fp4_slug": "a/fp4"}, "m") == ("a/fp4", "m")
    assert mutations.second_providers([Fam()], ["x"], "m") == {("a/fp4", "m"), ("b/fp4", "m")}
