"""One registered hotkey may cost itself the round, never the other miners: bad text, unusable
verdicts, and prompts that providers refuse."""

import json

import httpx
import pytest
from pydantic import ValidationError

from quantsnare import openrouter as orr
from quantsnare import validator as vmod
from quantsnare.openrouter import EndpointUnavailable
from quantsnare.protocol import (
    Message,
    Probe,
    ProbeResult,
    ProbeSuite,
    Unavailable,
    Verdicts,
    decode_verdicts,
)
from quantsnare.types import ChatResult
from tests.test_validator import Env, FakeMiner, hk, wallet  # noqa: F401

LONE = "\ud800"  # valid JSON ("\\ud800"), a valid Python str, not encodable as UTF-8
USER = {"role": "user", "content": "hi"}


def suite_json(**over) -> bytes:
    probe = {"id": "x", "messages": [USER], "max_tokens": 1} | over
    return json.dumps({"probes": [probe]}).encode()


class RawMiner(FakeMiner):
    """Answers /probes, and /responses when given, with fixed bytes."""

    def __init__(self, hotkey, probes: bytes | None = None, responses: bytes | None = None):
        super().__init__(hotkey)
        self.raw = {"/probes": probes, "/responses": responses}

    async def handle(self, req, events):
        raw = self.raw[req.url.path]
        return (await super().handle(req, events) if raw is None
                else httpx.Response(200, content=raw))


async def round_with(tmp_path, wallet, *hostile, rounds=1, **kw):  # noqa: F811
    """The outcomes of rounds with one honest miner (hk(1)) next to the hostile ones."""
    env = Env(tmp_path, wallet, [FakeMiner(hk(1), "oracle"), *hostile], **kw)
    return env, [await env.validator.run_round() for _ in range(rounds)]


def assert_only_sender_loses(out, *hostile):
    assert out.status == "revealed" and out.scores[hk(1)] > 0.5
    assert all(out.scores[h] == 0 for h in hostile)


# ---- text that is not valid Unicode ---------------------------------------------------------

@pytest.mark.parametrize("make", [
    lambda: Message(role="user", content=LONE),
    lambda: Probe(id=LONE, messages=[USER], max_tokens=1),
    lambda: Verdicts(round_id=1, p={LONE: 0.5}),
    lambda: ProbeSuite.model_validate(json.loads(suite_json(messages=[
        {"role": "user", "content": "ok " + LONE}]))),
], ids=["content", "probe-id", "verdict-label", "suite"])
def test_schema_refuses_text_that_is_not_utf8(make):
    with pytest.raises(ValidationError):
        make()


def test_decode_refuses_a_label_that_is_not_utf8():
    with pytest.raises(ValueError):
        decode_verdicts(json.dumps({"r": 1, "p": {LONE: 0.5}}).encode())


def test_real_text_is_still_accepted():
    for text in ("héllo", "日本語", "😀", "a\nb\t\x00"):
        assert Message(role="user", content=text).content == text


@pytest.mark.parametrize("raw", [
    suite_json(messages=[{"role": "user", "content": LONE}]),
    suite_json(id=LONE),
    json.dumps({"probes": [], LONE: 1}).encode(),
    suite_json(messages=[{"role": LONE, "content": "x"}]),
    b"[" * 60_000,
    b'{"probes": ' + b"[" * 900 + b"]" * 900 + b"}",
    b"1" * 60_000,
    b'{"probes": [NaN]}',
    b"\xff\xfe\x00",
], ids=["content", "id", "extra-key", "role", "deep", "deep-closed", "long-int", "nan", "bytes"])
async def test_a_bad_probe_reply_costs_only_its_sender(tmp_path, wallet, raw):  # noqa: F811
    _env, [out] = await round_with(tmp_path, wallet, RawMiner(hk(2), probes=raw))
    assert_only_sender_loses(out, hk(2))


@pytest.mark.parametrize("reply", [
    {"sealed": LONE}, {"sealed": None}, {"sealed": "zz"}, {"sealed": ""}, {}, [], "x", 1, None,
    {"sealed": (b"FAKESEAL" + json.dumps({"r": 1, "p": {LONE: 0.5}}).encode()).hex()},
    {"sealed": (b"FAKESEAL" + b"[" * 500).hex()},
    {"sealed": (b"FAKESEAL" + b'{"r": 1' + b"0" * 400 + b', "p": {}}').hex()},
])
async def test_a_bad_verdict_reply_costs_only_its_sender(tmp_path, wallet, reply):  # noqa: F811
    _env, [out] = await round_with(
        tmp_path, wallet, RawMiner(hk(2), responses=json.dumps(reply).encode()))
    assert_only_sender_loses(out, hk(2))


async def test_a_probe_that_cannot_be_priced_is_refused_alone(tmp_path, wallet,  # noqa: F811
                                                               monkeypatch):
    """Whatever the schema lets through: an error while admitting a probe refuses that probe."""
    price = vmod.worst_case_usd

    def worst_case_usd(messages, *a, **kw):
        if messages[0]["content"] == "odd":
            raise RuntimeError("unpriceable")
        return price(messages, *a, **kw)

    monkeypatch.setattr(vmod, "worst_case_usd", worst_case_usd)
    odd = ProbeSuite(probes=[Probe(id="o", messages=[{"role": "user", "content": "odd"}],
                                   max_tokens=8)])
    env, [out] = await round_with(tmp_path, wallet, FakeMiner(hk(2), suite=odd))
    assert_only_sender_loses(out)
    assert out.unavailable == set() and out.spend["sets_refused_calls"] == 0
    assert all(c["messages"][-1]["content"] != "odd" for c in env.router.calls)


class Panic(BaseException):
    """What a Rust panic in the native timelock code looks like to Python."""


async def test_a_native_panic_while_opening_costs_only_its_sender(tmp_path, wallet):  # noqa: F811
    env = Env(tmp_path, wallet, [FakeMiner(hk(1), "oracle"), FakeMiner(hk(2), "undecryptable")])
    opener = env.opener

    async def panics(sealed_hex, signature):
        if sealed_hex == "ab" * 40:
            raise Panic("index out of bounds")
        return await opener(sealed_hex, signature)

    env.validator.opener = panics
    assert_only_sender_loses(await env.validator.run_round(), hk(2))


@pytest.mark.parametrize("result", [
    ChatResult(text=LONE, tokens=["a"], logprobs=[[("a", -0.1)]], cost_usd=0.0001),
    ChatResult(text="a", tokens=[LONE], logprobs=[[(LONE, -0.1)]], cost_usd=0.0001),
    ChatResult(text="a", tokens=[None], logprobs=[[]], cost_usd=0.0001),
    ChatResult(text="a", tokens=["a"], logprobs=[[("a", float("-inf"))]], cost_usd=0.0001),
], ids=["text", "token", "null-token", "infinite-logprob"])
async def test_a_bad_provider_answer_is_one_unavailable_call(tmp_path, wallet, result):  # noqa: F811
    """A probe can provoke it, and the answer goes to every miner that asked the same probe."""
    env = Env(tmp_path, wallet, [FakeMiner(hk(1), "oracle")])
    chat, n = env.router.chat, []

    async def odd(slug, model, messages, **kw):
        res = await chat(slug, model, messages, **kw)
        if not env.router.is_health(messages, kw["max_tokens"]) and not n:
            n.append(slug)
            return result
        return res

    env.router.chat = odd
    out = await env.validator.run_round()
    assert_only_sender_loses(out)
    sent = json.loads(env.miners["10.0.0.1:8091"].responses[0])["results"]
    assert [r["status"] for rs in sent.values() for r in rs].count("unavailable") == 1


# ---- log lines ------------------------------------------------------------------------------

FORGED = "x\n2027-01-01 00:00:00 ERROR quantsnare.validator: forged \x1b[2J\r\x9b1m"


@pytest.mark.parametrize("miner", [
    lambda: RawMiner(hk(2), probes=json.dumps({"probes": [], FORGED: 1}).encode()),
    lambda: RawMiner(hk(2), probes=suite_json(role=FORGED)),
    lambda: RawMiner(hk(2), responses=json.dumps({"sealed": (b"FAKESEAL" + json.dumps(
        {"r": 1, "p": {FORGED: 5}}).encode()).hex()}).encode()),
], ids=["suite-key", "probe-key", "verdict-label"])
async def test_miner_text_is_escaped_in_the_log(tmp_path, wallet, caplog, miner):  # noqa: F811
    caplog.set_level("DEBUG")
    _env, [out] = await round_with(tmp_path, wallet, miner())
    assert_only_sender_loses(out, hk(2))
    lines = [r.getMessage() for r in caplog.records if r.name.startswith("quantsnare")]
    assert any("forged" in line for line in lines)
    assert all(line.isprintable() and line.isascii() for line in lines)


# ---- prompts that providers refuse ----------------------------------------------------------

REFUSED = getattr(orr, "PromptRejected", EndpointUnavailable)


def probes(tag: str, n: int) -> ProbeSuite:
    return ProbeSuite(probes=[Probe(id=str(i), messages=[{"role": "user", "content": f"{tag}{i}"}],
                                    max_tokens=8) for i in range(n)])


def refusing(env, refuse) -> None:
    """Providers answer a 4xx when refuse(slug, prompt)."""
    chat = env.router.chat

    async def maybe(slug, model, messages, **kw):
        if refuse(slug, messages[-1]["content"]):
            raise REFUSED("HTTP 400")
        return await chat(slug, model, messages, **kw)

    env.router.chat = maybe


BIG_CAPS = {"round_cap": 0.54, "set_cap": 0.18, "fallback_per_1k": 0.001}


@pytest.mark.parametrize("where", ["everywhere", "one-provider"])
async def test_refused_prompts_do_not_take_endpoints_down(tmp_path, wallet, where):  # noqa: F811
    """Two hostile suites of 8 refused probes against one honest suite of 2."""
    env = Env(tmp_path, wallet, [FakeMiner(hk(1), "oracle"), FakeMiner(hk(2), suite=probes("BADx", 8)),
                                 FakeMiner(hk(3), suite=probes("BADy", 8))], **BIG_CAPS)
    refusing(env, lambda slug, text: "BAD" in text and (where == "everywhere"
                                                        or slug == "together/fp8"))
    out = await env.validator.run_round()
    assert out.spend["sets_probed"] == 3
    assert out.unavailable == set()
    assert out.scores[hk(1)] > 0.5
    # the senders still see the refusals
    sent = json.loads(env.miners["10.0.0.2:8091"].responses[0])["results"]
    assert any(r["status"] == "unavailable" for rs in sent.values() for r in rs)


async def test_unforwardable_answers_do_not_take_endpoints_down(tmp_path, wallet):  # noqa: F811
    """Two hostile suites whose prompts make providers return broken text, against one honest one."""
    env = Env(tmp_path, wallet, [FakeMiner(hk(1), "oracle"), FakeMiner(hk(2), suite=probes("BADx", 8)),
                                 FakeMiner(hk(3), suite=probes("BADy", 8))], **BIG_CAPS)
    chat = env.router.chat

    async def broken(slug, model, messages, **kw):
        res = await chat(slug, model, messages, **kw)
        if "BAD" in messages[-1]["content"]:
            return ChatResult(text=LONE, tokens=[None], logprobs=[[]], cost_usd=res.cost_usd)
        return res

    env.router.chat = broken
    out = await env.validator.run_round()
    assert out.spend["sets_probed"] == 3
    assert out.unavailable == set() and out.scores[hk(1)] > 0.5


async def test_an_endpoint_that_refuses_every_set_is_unavailable(tmp_path, wallet):  # noqa: F811
    """Not the prompts' fault then: the endpoint is down for this round, as before."""
    env = Env(tmp_path, wallet, [FakeMiner(hk(1), "oracle"), FakeMiner(hk(2), suite=probes("z", 4))],
              **BIG_CAPS)
    refusing(env, lambda slug, text: slug == "together/fp8" and text not in ("Hi",))
    out = await env.validator.run_round()
    down = {e.label for e in env.validator.plan.endpoints
            if e.provider_slug == "together/fp8" and not (e.family or "").startswith("sibling")}
    assert down and down <= out.unavailable


async def test_a_refused_prompt_keeps_its_reservation(tmp_path, wallet):  # noqa: F811
    """It was sent, so it may be billed: the spend caps treat it as any failed call."""
    costs = []
    for i, exc in enumerate((REFUSED, EndpointUnavailable)):
        env = Env(tmp_path / str(i), wallet, [FakeMiner(hk(1), suite=probes("BAD", 8))], **BIG_CAPS)
        refusing(env, lambda slug, text, e=exc: _raise_if("BAD" in text, e))
        costs.append((await env.validator.run_round()).cost_usd)
    assert costs[0] == pytest.approx(costs[1]) and costs[0] > 0


def _raise_if(bad, exc):
    if bad:
        raise exc("HTTP 400")
    return False


FLAGGED = {"error": {"code": 403, "message": "flagged",
                     "metadata": {"reasons": ["x"], "flagged_input": "y"}}}


@pytest.mark.parametrize("status, body, prompt_fault", [
    (400, {"error": {"code": 400, "message": "Provider returned error"}}, True),
    (413, {"error": {"code": 413}}, True),
    (422, {"error": {"code": 422}}, True),
    (403, FLAGGED, True),
    (200, {"error": {"code": 400, "message": "bad prompt"}}, True),
    (200, FLAGGED, True),
    (403, {"error": {"code": 403, "message": "Key limit exceeded"}}, False),
    (403, "not an object", False),
    (401, {"error": {"code": 401}}, False),
    (404, {"error": {"code": 404, "message": "No endpoints found"}}, False),
    (408, {"error": {"code": 408}}, False),
    (500, {"error": {"code": 500}}, False),
    (502, {"error": {"code": 502}}, False),
    (200, {"error": {"code": 502}}, False),
    (200, {"error": "x"}, False),
])
async def test_which_provider_errors_blame_the_prompt(monkeypatch, status, body, prompt_fault):
    monkeypatch.setattr(orr, "_transport",
                        httpx.MockTransport(lambda r: httpx.Response(status, json=body)))
    with pytest.raises(EndpointUnavailable) as err:
        await orr.chat("p", "m", [USER], max_tokens=1, api_key="k")
    assert (type(err.value).__name__ == "PromptRejected") is prompt_fault


# ---- who can take an endpoint out of a round -----------------------------------------------------

def outs(*sets, rejected=(), refused=()):
    """Is the one endpoint out? Each set is a string with a letter per call: f(ailed) or o(k)."""
    probe_sets = [[(f"{i}-{j}", 0) for j in range(len(s))] for i, s in enumerate(sets)]
    results = {("ep", pk): Unavailable() if c == "f" else OK
               for pks, s in zip(probe_sets, sets, strict=True) for pk, c in zip(pks, s, strict=True)}
    pick = lambda which: {("ep", pk) for i in which for pk in probe_sets[i]}
    return bool(vmod.unavailable_labels(["ep"], probe_sets, results, pick(refused), pick(rejected)))


OK = ProbeResult(text="a", tokens=["a"], logprobs=[[("a", -0.1)]])


@pytest.mark.parametrize("out, sets, kw", [
    (False, ("oooooooo", "ffffffff", "ffffffff"), {}),  # two hostile sets against an honest one
    (False, ("oo", "ffffffff", "ffffffff"), {}),
    (False, ("oooof", "ffffffff"), {}),
    (True, ("ffffffff", "ffffffff", "o"), {}),  # one call is no share: it can't keep an endpoint in
    (True, ("ffffffff", "ffffffff", "f"), {}),
    (True, ("ffffoooo", "ffffoooo"), {}),
    (False, ("fffooooo", "fffooooo"), {}),
    (False, ("ffffffff", "oooooooo"), {"rejected": (0,)}),
    (True, ("ffffffff", "ffffffff"), {"rejected": (0,)}),
    (False, ("ffffffff", "oooooooo"), {"refused": (0,)}),
    (True, ("ffffffff", "oooooooo"), {"refused": (1,)}),
], ids=str)
def test_an_endpoint_is_out_only_when_every_probe_set_lost_it(out, sets, kw):
    assert outs(*sets, **kw) is out


async def test_hostile_sets_get_no_second_freeze_in_a_row(tmp_path, wallet):  # noqa: F811
    """Three hostile sets fill a round and nothing can be scored. That uses up their turn, so the
    honest set is in the next one."""
    env = Env(tmp_path, wallet, [FakeMiner(hk(1), "oracle"),
                                 *(FakeMiner(hk(i), suite=probes(f"BAD{i}x", 8)) for i in (2, 3, 4))],
              **BIG_CAPS)
    v = env.validator
    v.state.ema = {hk(1): 0.5, hk(2): 0.5}
    v.state.rotation = {hk(1): 0.3, hk(2): 0.1, hk(3): 0.1, hk(4): 0.1}
    chat = env.router.chat

    async def failing(slug, model, messages, **kw):
        if "BAD" in messages[-1]["content"]:
            raise EndpointUnavailable("HTTP 502")
        return await chat(slug, model, messages, **kw)

    env.router.chat = failing
    first, second = await v.run_round(), await v.run_round()
    assert first.status == "failed" and first.ema == {hk(1): 0.5, hk(2): 0.5}
    assert second.status == "revealed" and second.scores[hk(1)] > 0.9 and second.ema[hk(1)] > 0.5
