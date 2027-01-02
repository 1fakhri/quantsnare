"""Only the validator's own canary calls decide which endpoints are available, and every probe set has
its own share of the provider calls: nothing a miner sends can take an endpoint out of a round, keep it in,
or use up another miner's time. Whole phases run on a simulated clock (test_uplink.py)."""

import asyncio
import itertools
import json
import random

import pytest

from quantsnare import validator as vmod
from quantsnare.mutations import load_families
from quantsnare.openrouter import EndpointUnavailable, NotConnected, PromptRejected, RateLimited
from quantsnare.plan import N_CONTROLS, N_PLANTS, N_TARGETS, Endpoint, RoundPlan
from quantsnare.protocol import ProbeResult, Unavailable
from quantsnare.types import ChatResult
from tests.test_uplink import CAPS, EMA, Net, now, sim, suite
from tests.test_validator import Env, FakeMiner, FakeRouter, hk, wallet  # noqa: F401

ROLES = ["target"] * N_TARGETS + ["control"] * N_CONTROLS + ["plant"] * N_PLANTS
# One provider per label, so that a fake can treat each endpoint on its own.
PLAN = RoundPlan(round_id=1, model="m", nonce_hex="00", endpoints=[
    Endpoint(label=f"ep-{i:02d}", provider_slug=f"p{i}", declared_quant="fp8", role=role,
             family="sampling" if role == "plant" else None,
             params={"temperature_milli": 700, "top_p_milli": 800} if role == "plant" else None)
    for i, role in enumerate(ROLES)])
LABELS = {e.label for e in PLAN.endpoints}


def ok() -> ChatResult:
    return ChatResult(text="a", tokens=["a"], logprobs=[[("a", -0.1)]], cost_usd=0.00001)


class Phase:
    """One provider phase. `reply(slug, text, is_canary)`: seconds to take, or an exception to raise
    (after 0.1 s), or both as a tuple."""

    def __init__(self, tmp_path, wallet, reply, *suites, plan=PLAN, **caps):  # noqa: F811
        env = Env(tmp_path, wallet, [], **(CAPS | caps))
        self.v, self.reply, self.plan = env.validator, reply, plan
        self.v.probe_budget_s, self.v.fail_pace_s, self.v.router = 240, 1, self
        self.sets = [vmod.probe_keys(s) for s in suites]
        self.unique = {pk: ([m.model_dump() for m in p.messages], p.max_tokens)
                       for s, keys in zip(suites, self.sets, strict=True)
                       for pk, p in zip(keys, s.probes, strict=True)}
        self.calls: list[tuple] = []  # (start, slug, text, is_canary)
        self.open = {True: 0, False: 0}
        self.most = {True: 0, False: 0}

    async def chat(self, slug, model, messages, *, max_tokens, **_kw):
        canary = FakeRouter.is_canary(messages, max_tokens)
        text = messages[-1]["content"]
        self.calls.append((now(), slug, text, canary))
        self.open[canary] += 1
        self.most[canary] = max(self.most[canary], self.open[canary])
        try:
            r = self.reply(slug, text, canary)
            seconds, exc = r if isinstance(r, tuple) else (0.1, r) if isinstance(r, Exception) else (r, None)
            await asyncio.sleep(seconds)
            if exc:
                raise exc
            return ok()
        finally:
            self.open[canary] -= 1

    def run(self):
        async def phase():
            out = await self.v._run_probes(self.plan, [], self.unique, self.sets)
            self.took = now()
            return out
        self.results, self.cost, self.refused, _n, self.unavailable, self.served = sim(phase())
        return self

    def answered(self, tag) -> float:
        """The share of calls of the probes starting with `tag` that got an answer."""
        mine = [r for (_l, pk), r in self.results.items()
                if json.loads(pk[0])["messages"][0]["content"].startswith(tag)]
        return sum(isinstance(r, ProbeResult) for r in mine) / len(mine)


# ---- what makes an endpoint unavailable --------------------------------------------------------------

@pytest.mark.parametrize("fails, out", [(0, False), (1, False), (2, False), (3, True), (5, True)])
@pytest.mark.parametrize("exc", [EndpointUnavailable("502"), PromptRejected("400"), RuntimeError("odd")])
def test_an_endpoint_is_out_when_most_of_its_canaries_fail(tmp_path, wallet, fails, out, exc):  # noqa: F811
    seen = []

    def reply(slug, _text, canary):
        if canary and slug == "p7":
            seen.append(slug)
            return exc if len(seen) <= fails else 0.5
        return 0.5

    phase = Phase(tmp_path, wallet, reply, suite("a", 8)).run()
    assert phase.unavailable == ({"ep-07"} if out else set())


def test_canaries_are_few_and_spread_over_the_phase(tmp_path, wallet):  # noqa: F811
    phase = Phase(tmp_path, wallet, lambda *_: 2, suite("a", 8)).run()
    at = [t for t, _s, _x, canary in phase.calls if canary]
    last = max(t for t, _s, _x, canary in phase.calls if not canary)
    assert len(at) == 3 * 20  # three of five good ones decide
    assert min(at) == 0 and max(at) > 0.35 * last
    assert len({x for _t, _s, x, canary in phase.calls if canary}) > 50  # a new number each time
    assert phase.most[True] <= vmod.CANARY_SLOTS and phase.most[False] <= vmod.PROBE_SLOTS


def test_endpoints_that_all_hang_are_settled_in_time(tmp_path, wallet):  # noqa: F811
    phase = Phase(tmp_path, wallet, lambda *_: 10**5, suite("a", 8), suite("b", 8), suite("c", 8)).run()
    assert phase.unavailable == LABELS and phase.took <= 240
    counts = {slug: sum(c[3] and c[1] == slug for c in phase.calls) for slug in {c[1] for c in phase.calls}}
    assert set(counts.values()) == {3} and len(counts) == 20


def test_a_plant_is_out_when_its_mutated_path_is_down(tmp_path, wallet):  # noqa: F811
    """Its base provider answers, but the sibling model that its probes go to does not."""
    plan = PLAN.model_copy(update={"endpoints": [
        e.model_copy(update={"family": "sibling_swap", "params": {}}) if e.label in ("ep-12", "ep-15") else e
        for e in PLAN.endpoints]})
    phase = Phase(tmp_path, wallet, lambda slug, *_: EndpointUnavailable("502") if slug == "alibaba" else 0.5,
                  suite("a", 4), plan=plan).run()
    assert phase.unavailable == {"ep-12", "ep-15"}


def test_an_empty_answer_is_no_sign_of_life(tmp_path, wallet):  # noqa: F811
    """As in the health check."""
    phase = Phase(tmp_path, wallet, lambda *_: 0.5, suite("a", 2))
    chat = phase.chat

    async def empty(slug, *a, **kw):
        res = await chat(slug, *a, **kw)
        return ChatResult(text="", tokens=[], logprobs=[], cost_usd=0) if slug == "p3" else res

    phase.chat = empty
    assert phase.run().unavailable == {"ep-03"}


def test_quick_sets_do_not_rush_the_canaries(tmp_path, wallet):  # noqa: F811
    """A provider dies while the slowest set still works: quick sets must not have settled it before."""
    def reply(slug, text, canary):
        if slug == "p3" and now() > 20:
            return EndpointUnavailable("502")
        return 0.2 if canary or text.startswith("quick") else 2

    phase = Phase(tmp_path, wallet, reply, suite("quick-a", 8), suite("slow", 8), suite("quick-b", 8)).run()
    assert phase.unavailable == {"ep-03"}


def test_without_probes_there_are_no_canaries(tmp_path, wallet):  # noqa: F811
    phase = Phase(tmp_path, wallet, lambda *_: 0.5).run()
    assert phase.calls == [] and phase.unavailable == set() and phase.cost == 0


# ---- what miners can do about it: nothing --------------------------------------------------------------

HOSTILE = {
    "fail": EndpointUnavailable("HTTP 502"), "fail-late": (29, EndpointUnavailable("timeout")),
    "slow": 29, "hang": 10**5, "refused": PromptRejected("HTTP 400"),
}


@pytest.mark.parametrize("how", HOSTILE)
def test_hostile_sets_change_neither_availability_nor_the_others_data(tmp_path, wallet, how):  # noqa: F811
    def reply(_slug, text, _canary):
        return HOSTILE[how] if text.startswith("evil") else 2

    phase = Phase(tmp_path, wallet, reply, suite("evil-a", 8), suite("honest", 8), suite("evil-b", 8)).run()
    assert phase.unavailable == set()
    assert phase.answered("honest") == 1.0
    assert phase.took <= 240.5


@pytest.mark.parametrize("how", HOSTILE)
def test_hostile_hotkeys_change_neither_the_scores_of_others_nor_the_round(tmp_path, wallet, how):  # noqa: F811
    def play(path, hostile):
        net = Net(tmp_path / path, wallet, call_s=1, miners=[
            FakeMiner(hk(1), "oracle", suite("honest", 8)), FakeMiner(hk(2), "ok", suite("evil-a", 8)),
            FakeMiner(hk(3), "ok", suite("evil-b", 8))])
        net.env.validator.fail_pace_s = 1
        chat = net.env.router.chat

        async def evil(slug, model, messages, **kw):
            if hostile and messages[-1]["content"].startswith("evil"):
                r = HOSTILE[how]
                seconds, exc = r if isinstance(r, tuple) else (0.1, r) if isinstance(r, Exception) else (r, None)
                await asyncio.sleep(seconds)
                if exc:
                    raise exc
            return await chat(slug, model, messages, **kw)

        net.env.router.chat = evil
        return net.run(), net

    calm, _ = play("calm", False)
    out, net = play("evil", True)
    assert out.status == "revealed" and out.unavailable == calm.unavailable == set()
    assert out.scores[hk(1)] == calm.scores[hk(1)] > 0.9 and out.ema[hk(1)] == calm.ema[hk(1)]
    assert out.ema[hk(2)] <= EMA[hk(2)] and out.ema[hk(3)] <= EMA[hk(3)]
    sent = json.loads(net.env.miners["10.0.0.1:8091"].responses[0])["results"]
    assert all(r["status"] == "ok" for rs in sent.values() for r in rs)


def test_a_miners_answers_cannot_keep_a_dead_endpoint_in(tmp_path, wallet):  # noqa: F811
    phase = Phase(tmp_path, wallet, lambda slug, _t, canary: EndpointUnavailable("502")
                  if slug == "p3" and canary else 0.5, suite("easy", 8)).run()
    assert phase.unavailable == {"ep-03"}


def test_calls_we_never_made_are_nobodys_failure(tmp_path, wallet):  # noqa: F811
    """A set too slow for the time budget, or too dear for its money: Unavailable for its own miners."""
    phase = Phase(tmp_path, wallet, lambda _s, text, _c: 20 if text.startswith("slow") else 0.5,
                  suite("slow", 8), suite("quick", 8)).run()
    assert 0 < phase.answered("slow") < 1 and phase.answered("quick") == 1 and phase.unavailable == set()
    phase = Phase(tmp_path / "b", wallet, lambda *_: 0.5, suite("dear", 8), set_cap=0.001).run()
    assert len(phase.refused) == 160 and phase.unavailable == set()


# ---- rate limits: not answered yet --------------------------------------------------------------------

def limited(retry_after=None) -> RateLimited:
    exc = RateLimited("429")
    exc.retry_after = retry_after
    return exc


def test_a_rate_limited_call_is_made_again_later(tmp_path, wallet):  # noqa: F811
    """One provider answers 429 for the first minute: nobody loses anything, and nothing is paid twice."""
    def reply(slug, _text, _canary):
        return limited() if slug == "p3" and now() < 60 else 1

    phase = Phase(tmp_path, wallet, reply, suite("a", 8), suite("b", 8)).run()
    calm = Phase(tmp_path / "calm", wallet, lambda *_: 1, suite("a", 8), suite("b", 8)).run()
    assert phase.unavailable == set() and phase.answered("a") == phase.answered("b") == 1
    sent = [t for t, slug, *_ in phase.calls if not (slug == "p3" and t < 60)]
    assert phase.cost == pytest.approx(len(sent) * 0.00001)
    tries = [t for t, slug, text, canary in phase.calls if slug == "p3" and text == "a0"]
    assert all(b - a >= vmod.RATE_LIMIT_WAIT_S for a, b in itertools.pairwise(tries))
    # the wait does not hold a slot: everybody else is as fast as without it
    def others(ph):
        return max(t for t, slug, _x, canary in ph.calls if slug != "p3" and not canary)
    assert others(phase) <= others(calm) + 5


def test_a_provider_that_is_limited_all_the_time_is_out_for_everybody(tmp_path, wallet):  # noqa: F811
    phase = Phase(tmp_path, wallet, lambda slug, *_: limited() if slug == "p3" else 1,
                  suite("a", 8), suite("b", 8)).run()
    assert phase.unavailable == {"ep-03"} and phase.took <= 240.5
    assert all(isinstance(r, ProbeResult) for (label, _pk), r in phase.results.items() if label != "ep-03")
    answered = sum(isinstance(r, ProbeResult) for r in phase.results.values())
    canaries = 3 * 19
    assert phase.cost == pytest.approx((answered + canaries) * 0.00001)  # a 429 costs nothing


def test_retry_after_is_respected_when_there_is_time(tmp_path, wallet):  # noqa: F811
    seen = []

    def reply(slug, text, canary):
        if slug == "p3" and text == "a0":
            seen.append(now())
            return limited(50) if len(seen) == 1 else 1
        return 1

    phase = Phase(tmp_path, wallet, reply, suite("a", 8)).run()
    assert len(seen) == 2 and 50 <= seen[1] - seen[0] <= 52
    assert phase.took < 100 and phase.unavailable == set()


def test_the_wait_after_a_429_grows_and_has_a_ceiling(tmp_path, wallet):  # noqa: F811
    """Steady retries would keep a limit full that counts refused calls too, and a long Retry-After must not
    cost an honest miner an answer from an endpoint that still counts."""
    def waits(path, retry_after):
        phase = Phase(tmp_path / path, wallet, lambda slug, text, _c: limited(retry_after)
                      if slug == "p3" and text == "a0" else 1, suite("a", 8)).run()
        assert phase.unavailable == set() and phase.took <= 240.5
        at = [t for t, slug, text, _c in phase.calls if slug == "p3" and text == "a0"]
        return [round(b - a) for a, b in itertools.pairwise(at)]

    grown = waits("plain", None)
    # the first wait ends behind the rest of the set's queue; later ones find it empty
    assert grown[0] >= 10 and grown[1:] == [20, 40, 60, 60]
    capped = waits("long", 500)
    assert len(capped) >= 2 and all(60 <= g <= 62 for g in capped)


def test_waiting_calls_keep_one_reservation(tmp_path, wallet):  # noqa: F811
    """The set can pay for one probe at a time. While the first waits, its money is not free for the second,
    and when it is made again it is not refused itself."""
    probe = suite("a", 1).probes[0]
    w = vmod.worst_case_usd([m.model_dump() for m in probe.messages], probe.max_tokens, 1e-6, 1e-6,
                            vmod.max_family_overhead(load_families(include_withheld=False)))
    phase = Phase(tmp_path, wallet, lambda *_: limited() if now() < 25 else 1, suite("a", 2),
                  set_cap=27 * w).run()  # and 7 calls to spare, not the 20 of a second probe
    assert phase.answered("a0") == 1 and phase.answered("a1") == 0
    assert {json.loads(pk[0])["messages"][0]["content"] for _l, pk in phase.refused} == {"a1"}


@pytest.mark.parametrize("per_minute", [60, 100])
def test_hostile_load_on_rate_limited_providers_costs_others_nothing(tmp_path, wallet, per_minute):  # noqa: F811
    """Few providers, as in production, each with a limit. The hostile sets' calls are quick, so they come
    in faster than normal ones."""
    used: dict = {}

    def reply(slug, text, canary):
        provider = int(slug[1:]) % 5
        recent = [t for t in used.get(provider, []) if t > now() - 60]
        if len(recent) >= per_minute:
            return limited()
        used[provider] = [*recent, now()]
        return 0.3 if canary or text.startswith("evil") else 1.5

    phase = Phase(tmp_path, wallet, reply, suite("evil-a", 8), suite("honest", 8), suite("evil-b", 8)).run()
    assert phase.unavailable == set() and phase.answered("honest") == 1


# ---- plants that mix two providers ----------------------------------------------------------------------

class Mix:
    """Sends a share of its calls to another provider, like sibling_dilution and the withheld families."""
    name, withheld = "mix", False

    def sample_params(self, rng):
        return {"permille": 450, "other_slug": "second"}

    async def call(self, chat_fn, provider_slug, model, messages, max_tokens, params, rng):
        slug = params["other_slug"] if rng.random() < params["permille"] / 1000 else provider_slug
        return await chat_fn(slug, model, messages, max_tokens=max_tokens)


MIXING = [f"ep-{i:02d}" for i in range(10, 20)]  # every plant
MIX_PLAN = PLAN.model_copy(update={"endpoints": [
    e.model_copy(update={"family": "mix", "params": Mix().sample_params(None)}) if e.role == "plant" else e
    for e in PLAN.endpoints]})


def mix_phase(tmp_path, wallet, reply, *suites):  # noqa: F811
    phase = Phase(tmp_path, wallet, reply, *(suites or (suite("a", 8), suite("b", 8), suite("c", 8))),
                  plan=MIX_PLAN)
    phase.v.families = [Mix()]
    return phase.run()


def mix_share(phase) -> float:
    assert sorted(phase.served) == MIXING
    return sum(s["mixed"] for s in phase.served.values()) / sum(s["calls"] for s in phase.served.values())


def as_committed(phase) -> bool:
    """240 draws at 45%: one standard error is 3.2 points."""
    return abs(mix_share(phase) - 0.45) < 0.11


def test_a_healthy_mix_is_served_as_committed(tmp_path, wallet):  # noqa: F811
    phase = mix_phase(tmp_path, wallet, lambda *_: 0.5)
    assert phase.unavailable == set() and as_committed(phase)
    assert all(s["calls"] == 24 for s in phase.served.values())
    shares = {s["mixed"] for s in phase.served.values()}
    assert len(shares) > 2  # every call has its own draw


@pytest.mark.parametrize("trouble", ["429 for 30 s", "no connection for 3 s"])
@pytest.mark.parametrize("who", ["second", "base"])
def test_retries_do_not_change_the_mix(tmp_path, wallet, trouble, who):  # noqa: F811
    hit = []

    def reply(slug, _text, _canary):
        mine = (slug == "second") if who == "second" else slug.startswith("p1") and len(slug) == 3
        if mine and now() < (30 if "429" in trouble else 3):
            hit.append(slug)
            return limited() if "429" in trouble else NotConnected("ConnectError")
        return 0.5

    phase = mix_phase(tmp_path, wallet, reply)
    assert hit and phase.unavailable == set() and as_committed(phase)
    assert all(s["calls"] == 24 for s in phase.served.values())


def test_every_try_of_a_call_goes_to_the_same_provider(tmp_path, wallet):  # noqa: F811
    """One plant; each of its calls is refused twice before it is answered."""
    plan = PLAN.model_copy(update={"endpoints": [
        e.model_copy(update={"family": "mix", "params": Mix().sample_params(None)}) if e.label == "ep-10"
        else e for e in PLAN.endpoints]})
    tries: dict = {}

    def reply(slug, text, canary):
        if slug not in ("p10", "second"):
            return 0.5
        tries.setdefault((text, canary), []).append(slug)
        return limited() if len(tries[(text, canary)]) < 3 else 0.5

    phase = Phase(tmp_path, wallet, reply, suite("a", 8), plan=plan)
    phase.v.families = [*phase.v.families, Mix()]
    phase.run()
    assert phase.answered("a") == 1 and phase.unavailable == set()
    assert all(len(set(t)) == 1 for t in tries.values())
    assert all(len(t) == 3 for (_x, canary), t in tries.items() if not canary)  # some canaries are not needed
    assert {t[0] for (_x, canary), t in tries.items() if canary} == {"p10", "second"}


@pytest.mark.parametrize("who", ["second", "base"])
@pytest.mark.parametrize("answer", ["429", "502", "hang"])
def test_a_mix_without_one_of_its_providers_is_out(tmp_path, wallet, who, answer):  # noqa: F811
    bad = {"429": limited(), "502": EndpointUnavailable("502"), "hang": 10**5}[answer]

    def reply(slug, _text, _canary):
        return bad if slug == ("second" if who == "second" else "p13") else 0.5

    phase = mix_phase(tmp_path, wallet, reply)
    assert phase.unavailable == (set(MIXING) if who == "second" else {"ep-13"})


def test_prompts_cannot_take_a_mixing_plant_out(tmp_path, wallet):  # noqa: F811
    """Every probe call to the second provider fails, its canaries pass."""
    phase = mix_phase(tmp_path, wallet, lambda slug, _t, canary:
                      EndpointUnavailable("502") if slug == "second" and not canary else 0.5)
    assert phase.unavailable == set() and mix_share(phase) == 0  # and the published share shows it


def test_the_draws_are_new_in_every_round_and_stay_inside(tmp_path, wallet, caplog):  # noqa: F811
    caplog.set_level("DEBUG")

    def drawn(path, seed):
        phase = Phase(tmp_path / path, wallet, lambda *_: 0.5, suite("a", 8), plan=MIX_PLAN)
        phase.v.families, phase.v.rng = [Mix()], random.Random(seed)
        phase.run()
        return [slug for _t, slug, text, canary in phase.calls if not canary]

    assert drawn("a", 1) == drawn("b", 1) != drawn("c", 2)  # from the validator's rng only
    assert vmod.Validator.__init__.__kwdefaults__["rng"] is None  # SystemRandom then
    assert "seed" not in caplog.text


def test_the_served_mix_is_published_with_the_reveal_only(tmp_path, wallet):  # noqa: F811
    net = Net(tmp_path, wallet)
    puts = []
    handler = net.env.blob.handler
    net.env.blob.handler = lambda req: puts.append(
        (req.url.params.get("pathname"), req.content.decode(), len(net.env.beacon.asked_at))) or handler(req)
    net.run()
    plan, doc = net.env.validator.plan, net.env.blob.doc("rounds/7.json")
    mixing = {e.label for e in plan.endpoints if e.family == "sibling_dilution"}
    assert mixing and set(doc["served"]) == mixing
    assert all(0 <= s["mixed"] <= s["calls"] == 10 for s in doc["served"].values())
    assert all('"served"' not in body for path, body, revealed in puts if not revealed)
    assert [path for path, body, _r in puts if '"served"' in body] == ["rounds/7.json"]


# ---- fair shares -----------------------------------------------------------------------------------

def test_slots_are_shared_equally_and_freed_ones_are_used(tmp_path, wallet):  # noqa: F811
    phase = Phase(tmp_path, wallet, lambda _s, text, canary: 0.1 if canary else 2,
                  suite("a", 8), suite("b", 1), suite("c", 8)).run()

    def open_at(t, tag):
        return sum(at <= t < at + 2 for at, _s, x, canary in phase.calls if not canary and x.startswith(tag))

    assert [open_at(1, tag) for tag in "abc"] == [2, 2, 2]
    assert [open_at(41, tag) for tag in "abc"] == [3, 0, 3]  # b is done
    assert phase.took <= (17 * 20 / 6) * 2 + 10  # as fast as one shared pool


def test_a_short_burst_of_errors_does_not_burn_a_whole_set(tmp_path, wallet):  # noqa: F811
    def reply(*_):
        return (0.02, EndpointUnavailable("HTTP 502")) if 10 <= now() < 14 else 1

    phase = Phase(tmp_path, wallet, reply, suite("a", 8)).run()
    assert phase.answered("a") > 0.8 and phase.unavailable == set()


def test_the_log_has_call_times_per_set_and_nothing_else(tmp_path, wallet, caplog):  # noqa: F811
    caplog.set_level("INFO", logger="quantsnare.validator")
    Phase(tmp_path, wallet, lambda _s, text, canary: 20 if text.startswith("slow") else 0.5,
          suite("slow", 8), suite("quick", 2)).run()
    [line] = [r.getMessage() for r in caplog.records if "provider calls per set" in r.getMessage()]
    assert line.startswith("round 1, provider calls per set: set 1: ")
    assert "mean 20.0 s, worst 20.0 s, 5 probes cut short; set 2: 40 calls, mean 0.5 s" in line
    assert line.endswith("worst 0.5 s, 0 probes cut short")
    assert not any(word in line for word in ("slow", "quick", "ep-", "p1", "sampling"))


# ---- money and secrecy -------------------------------------------------------------------------------

def test_canaries_cost_at_most_half_a_cent_or_so():
    """At the highest listed price, one token per byte: with an ordinary draw, and with the worst one."""
    top_in, top_out = 0.001 / 1000, 3.2e-6  # the fallback; the dearest completion in the snapshot
    families = [*load_families(include_withheld=False), Mix()]
    overhead = vmod.max_family_overhead(families)
    plain = vmod.canary_worst_case_usd(top_in, top_out)
    hidden = vmod.canary_worst_case_usd(top_in, top_out, overhead)
    # two of ten plants with a hidden prompt, four that mix two providers
    assert vmod.CANARIES * ((14 + 4 * 2) * plain + 2 * hidden) < 0.005
    assert vmod.canary_budget_usd(top_in, top_out, families) < 0.008


def test_canaries_are_paid_inside_the_round_cap(tmp_path, wallet):  # noqa: F811
    """Set budgets at their limit and every call billed at its worst case still fit."""
    phase = Phase(tmp_path, wallet, lambda *_: EndpointUnavailable("502"),
                  suite("a", 8), suite("b", 8), suite("c", 8), set_cap=0.18, round_cap=0.54).run()
    assert 0 < phase.cost <= 0.54
    env = Env(tmp_path / "b", wallet, [FakeMiner(hk(1))], set_cap=0.01, round_cap=0.01)
    with pytest.raises(ValueError, match="canaries"):
        asyncio.run(env.validator.run_round())
    assert env.router.health_calls == [] and env.router.canary_calls == []  # nothing was paid


def test_canary_spend_is_in_the_rounds_cost(tmp_path, wallet):  # noqa: F811
    net = Net(tmp_path, wallet)
    net.env.router.canary_cost = 0.00001
    out, free = net.run(), Net(tmp_path / "b", wallet).run()
    n = len(net.env.router.canary_calls)
    mixing = sum(e.family == "sibling_dilution" for e in net.env.validator.plan.endpoints)
    assert mixing and n == 60 + 3 * mixing and out.cost_usd == pytest.approx(free.cost_usd + n * 0.00001)


def test_nothing_about_the_canaries_leaves_the_validator(tmp_path, wallet):  # noqa: F811
    net = Net(tmp_path, wallet, miners=[FakeMiner(hk(1), "oracle"), FakeMiner(hk(2), "ok", suite("z"))])
    before = []
    handler = net.env.blob.handler

    def watch(req):
        if req.method == "PUT":
            before.append((req.url.params["pathname"], req.content.decode(), len(net.env.beacon.asked_at)))
        return handler(req)

    net.env.blob.handler = watch
    net.run()
    numbers = {m["messages"][-1]["content"] for m in net.env.router.canary_calls}
    sent = [b.decode() for m in net.env.miners.values() for b in m.responses]
    assert numbers and sent and before
    for text in [*sent, *(body for _p, body, _n in before)]:
        assert "canar" not in text.lower() and not any(n in text for n in numbers)
    sealed = [body for path, body, revealed in before if not revealed]
    assert sealed and not any("unavailable" in body for body in sealed)
    assert all(set(json.loads(s)["results"]) == LABELS_OF_A_ROUND for s in sent)


LABELS_OF_A_ROUND = {f"ep-{i:02d}" for i in range(1, 21)}


def test_a_failed_probe_says_nothing_about_availability_to_its_miner(tmp_path, wallet):  # noqa: F811
    """What a miner gets back depends on its own calls only, also at an endpoint that is out."""
    dead = {"p4"}
    phase = Phase(tmp_path, wallet, lambda slug, _t, canary: EndpointUnavailable("502")
                  if canary and slug in dead else 0.5, suite("a", 2)).run()
    assert phase.unavailable == {"ep-04"}
    assert not any(isinstance(r, Unavailable) for r in phase.results.values())
