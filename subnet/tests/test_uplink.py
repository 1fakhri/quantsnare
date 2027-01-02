"""Our own connection or OpenRouter drops, or we are late, while a round asks miners and providers: the
round fails and nobody's score moves. Miners can't cause any of it. Whole rounds run on a simulated clock."""

import asyncio
import json

import httpx
import pytest

from quantsnare import uplink as umod
from quantsnare.openrouter import CreditExhausted, EndpointUnavailable, NotConnected
from quantsnare.plan import N_CONTROLS, N_PLANTS, N_TARGETS
from quantsnare.protocol import Probe, ProbeSuite, Unavailable, Verdicts
from quantsnare.scoring import MIN_CONTROLS, MIN_PLANTS
from quantsnare.uplink import Uplink
from tests.test_validator import Env, FakeMiner, fake_seal, hk, wallet  # noqa: F401

HOSTS = ("https://one.example", "https://two.example")  # the first one stands for OpenRouter
START = 1_800_000_000.0


class SimLoop(asyncio.SelectorEventLoop):
    """Time jumps to the next timer whenever nothing is ready. Only for code without threads or
    sockets."""

    def __init__(self):
        super().__init__()
        self.now = 0.0
        real = self._selector.select

        def select(timeout=None):
            events = real(0 if timeout is None or timeout > 0 else timeout)
            if not events and timeout:
                self.now += timeout
            return events

        self._selector.select = select

    def time(self):
        return self.now


def sim(coro):
    with asyncio.Runner(loop_factory=SimLoop) as runner:
        return runner.run(asyncio.wait_for(coro, 10**6))


def now() -> float:
    return asyncio.get_running_loop().time()


def uplink(*answers, **kw):
    """(uplink, requests): host i answers with answers[i]: a response, an exception or a callable."""
    seen = []

    async def handler(req):
        seen.append(req)
        a = answers[[h.removeprefix("https://") for h in HOSTS].index(req.url.host)]
        a = a() if callable(a) else a
        if asyncio.iscoroutine(a):
            a = await a
        if isinstance(a, Exception):
            raise a
        return a

    return Uplink(HOSTS[:len(answers)], transport=httpx.MockTransport(handler), **kw), seen


async def _hang():
    await asyncio.sleep(10**6)


DEAD = httpx.ConnectError("network is unreachable")


# ---- one check --------------------------------------------------------------------------------

@pytest.mark.parametrize("one", [DEAD, httpx.ConnectTimeout("slow"), _hang, httpx.Response(200)])
@pytest.mark.parametrize("status", [200, 301, 404, 405, 429, 503])
def test_any_answer_from_any_host_means_we_are_online(one, status):
    up, seen = uplink(one, httpx.Response(status))
    assert sim(up.check()) is True
    assert len(seen) == 2  # one small request each, redirects not followed


@pytest.mark.parametrize("dead", [DEAD, httpx.ReadTimeout("slow"), _hang, RuntimeError("bug")])
def test_no_answer_from_any_host_means_offline_within_the_limit(dead):
    async def check():
        return await uplink(dead, dead)[0].check(), now()

    online, took = sim(check())
    assert online is False and took <= umod.CHECK_TIMEOUT_S


def test_the_check_is_free_and_sends_nothing_of_ours():
    cookie = httpx.Response(200, headers={"set-cookie": "a=b"})
    up, seen = uplink(cookie, cookie)

    async def twice():
        await up.check()
        await up.check()

    sim(twice())
    assert all(r.method == "GET" and r.content == b"" for r in seen)
    assert not any("cookie" in r.headers or "authorization" in r.headers for r in seen)
    hosts = {httpx.URL(h).host for h in umod.HOSTS}
    assert httpx.URL(umod.HOSTS[0]).host == "openrouter.ai" and len(hosts) >= 2
    assert all(h.startswith("https://") and "completions" not in h for h in umod.HOSTS)


@pytest.mark.parametrize("first, second, online, provider", [
    (httpx.Response(200), DEAD, True, True),
    (httpx.Response(404), DEAD, True, True),
    (httpx.Response(429), _hang, True, True),  # it may be our own volume, which miners drive
    (httpx.Response(500), DEAD, True, False),
    (httpx.Response(502), httpx.Response(200), True, False),
    (httpx.Response(521), _hang, True, False),
    (DEAD, httpx.Response(200), True, False),
    (_hang, httpx.Response(503), True, False),
    (DEAD, DEAD, False, False),
    (_hang, _hang, False, False),
])
def test_what_one_look_says_about_openrouter(first, second, online, provider):
    look = sim(uplink(first, second)[0].look(provider=True))
    assert (look.online, look.provider) == (online, provider)


# ---- watching ---------------------------------------------------------------------------------

def watching(outages, seconds):
    """(lost, when it was noticed, checks) after `seconds` of work with the network down during
    each (from, to) of `outages`."""
    async def run():
        up, seen = uplink(lambda: DEAD if any(a <= now() < b for a, b in outages)
                          else httpx.Response(200))
        noticed = []

        async def note(event):
            await event.wait()
            noticed.append(now())

        async with up.watch() as net:
            task = asyncio.create_task(note(net.lost))
            await asyncio.sleep(seconds)
            lost = await net.settle()
            took = now() - seconds
            await asyncio.sleep(0)
        task.cancel()
        assert took <= 2 * umod.CHECK_TIMEOUT_S + umod.POLL_S
        count = len(seen)
        await asyncio.sleep(100)
        assert len(seen) == count  # no check outlives the watch
        return lost, noticed[0] if noticed else None, count

    return sim(run())


def test_two_misses_in_a_row_mean_offline():
    lost, noticed, checks = watching([(31, 10**9)], 240)
    assert lost and 31 < noticed <= 31 + 2 * umod.POLL_S
    assert checks < 15  # it stops asking once it knows


def test_an_outage_that_is_over_by_the_end_still_counts():
    assert watching([(31, 60)], 240)[0]


def test_single_misses_do_not_count():
    lost, _, checks = watching([(9, 11), (29, 31), (49, 51)], 240)
    assert not lost and checks <= 240 / umod.POLL_S + 2


def test_an_outage_at_the_very_end_is_confirmed_before_the_phase_counts():
    assert watching([(238, 10**9)], 240)[0]
    assert watching([(0, 10**9)], 0.1)[0]
    assert not watching([(239, 242)], 240)[0]  # one miss, then back


def test_hanging_checks_are_noticed_in_time():
    async def run():
        up, _ = uplink(_hang, _hang)
        async with up.watch() as net:
            await net.lost.wait()
            return now()

    assert sim(run()) <= 2 * umod.CHECK_TIMEOUT_S + umod.POLL_S


@pytest.mark.parametrize("exc", [RuntimeError, CreditExhausted, asyncio.CancelledError])
def test_the_watch_ends_with_its_block_even_on_an_exception(exc):
    async def run():
        up, seen = uplink(_hang, httpx.Response(200))
        with pytest.raises(exc):
            async with up.watch():
                await asyncio.sleep(12)
                raise exc("x")
        count = len(seen)
        await asyncio.sleep(100)
        assert len(seen) == count
        assert asyncio.all_tasks() == {asyncio.current_task()}

    sim(run())


# ---- whole rounds -----------------------------------------------------------------------------

def suite(tag, n=2):
    return ProbeSuite(probes=[Probe(id=f"{i}", messages=[{"role": "user", "content": f"{tag}{i}"}],
                                    max_tokens=8) for i in range(n)])


EMA = {hk(1): 0.5, hk(2): 0.65, hk(3): 0.3}
CAPS = {"round_cap": 0.54, "set_cap": 0.18, "fallback_per_1k": 0.001}


class Net:
    """One network for the providers, the uplink check, Blob and every miner but 10.0.0.3 (that one
    is on this host). It is down from `down_at` (the first request of that phase, plus `after`
    seconds) for `lasts` seconds. Times as in production: 10 s per miner, 240 s of probes."""

    def __init__(self, tmp_path, wallet, down_at=None, *, after=0.0, lasts=10**9, miners=None,  # noqa: F811
                 call_s=5.0, only_openrouter=None):
        self.env = env = Env(tmp_path, wallet, miners or [
            FakeMiner(hk(1), "oracle"), FakeMiner(hk(2), "oracle", suite("z", 4)),
            FakeMiner(hk(3), "oracle", suite("q", 4))], **CAPS)
        self.down_at, self.after, self.lasts = down_at, after, lasts
        self.only_openrouter = only_openrouter  # its answer while down; everything else stays up
        self.from_ = None
        self.paid_at: list[float] = []
        self.phase_at: dict[str, float] = {}
        v = env.validator
        v.miner_timeout_s, v.probe_budget_s, v.margin_s = 10.0, 240.0, 15.0
        v.wall = lambda: START + now()
        v.state.ema, v.state.last_round_id = dict(EMA), 6
        v.state.published_rounds = None
        v.state.rotation = {h: float(i) for i, h in enumerate(EMA)}
        v.http = httpx.AsyncClient(transport=httpx.MockTransport(self.miner))
        chat, route = env.router.chat, env.route
        self.route = route

        async def provider(slug, model, messages, **kw):
            if not env.router.is_health(messages, kw["max_tokens"]):
                self.enter("probes")
                self.paid_at.append(now())
                await asyncio.sleep(call_s)
                if self.down():
                    if self.only_openrouter in (None, DEAD):
                        raise NotConnected("transport error: ConnectError")
                    raise EndpointUnavailable("HTTP 502")
            return await chat(slug, model, messages, **kw)

        env.router.chat = provider
        v.uplink = Uplink(HOSTS, transport=httpx.MockTransport(self.check))
        blob = env.blob.handler
        env.blob.handler = lambda req: self.blob(blob, req)

    def enter(self, phase):
        self.phase_at.setdefault(phase, now())
        if phase == self.down_at and self.from_ is None:
            self.from_ = now() + self.after

    def down(self):
        return self.from_ is not None and self.from_ <= now() < self.from_ + self.lasts

    def all_down(self):
        return self.down() and self.only_openrouter is None

    async def check(self, req):
        if self.all_down():
            raise DEAD
        if self.down() and HOSTS[0].endswith(req.url.host):
            if isinstance(self.only_openrouter, Exception):
                raise self.only_openrouter
            return await _hang() if self.only_openrouter is _hang else self.only_openrouter
        return httpx.Response(200)

    def blob(self, handler, req):
        if self.all_down():
            raise DEAD
        return handler(req)

    async def miner(self, req):
        self.enter(req.url.path)
        if self.all_down() and req.url.host != "10.0.0.3":
            await asyncio.sleep(3)
            raise httpx.ConnectTimeout("net down")
        return await self.route(req)

    def run(self):
        return sim(self.env.validator.run_round())

    def assert_failed(self, out, reason, *, turn_used=False):
        env = self.env
        assert (out.status, out.round_id) == ("failed", 7)
        assert out.scores == {} and out.ema == EMA == env.validator.state.ema
        saved = json.loads(env.state_path.read_text())
        assert saved["ema"] == EMA
        assert saved["rotation"] == ({h: 7.0 for h in EMA} if turn_used else  # else nobody lost their turn
                                     {h: float(i) for i, h in enumerate(EMA)})
        assert saved["last_round_id"] == 7 and saved["last_round_started_at"] == START
        assert env.chain.weights == [] and not out.weights_set
        assert env.beacon.asked_at == [] and not any(e[0] == "open" for e in env.events)
        assert env.validator.store._rounds[0] == {
            "id": 7, "status": "failed", "started_at": env.validator.store._rounds[0]["started_at"],
            "reason": reason}
        assert not any("sealed" in json.dumps(e) for e in env.events if e[0] == "put")


@pytest.mark.parametrize("down_at, after", [
    ("/probes", 0), ("/probes", 2), ("probes", 0), ("probes", 11), ("/responses", -1),
    ("/responses", 0)])
def test_our_own_outage_fails_the_round_and_moves_no_score(tmp_path, wallet, down_at, after):  # noqa: F811
    net = Net(tmp_path, wallet, down_at, after=after)
    net.assert_failed(net.run(), "validator_offline")


def test_a_short_outage_during_the_probes_is_published_at_once(tmp_path, wallet):  # noqa: F811
    net = Net(tmp_path, wallet, "probes", after=11, lasts=9.5)
    net.assert_failed(net.run(), "validator_offline")
    entry = net.env.blob.doc("index.json")["rounds"][0]
    assert (entry["id"], entry["status"], entry["reason"]) == (7, "failed", "validator_offline")
    assert net.env.blob.doc("index.json")["headline"] is None
    assert "rounds/7.json" not in net.env.blob.docs


def test_paid_calls_stop_once_the_outage_is_noticed(tmp_path, wallet):  # noqa: F811
    net = Net(tmp_path, wallet, "probes", after=11)
    out = net.run()
    noticed = net.from_ + 2 * umod.POLL_S
    assert max(net.paid_at) <= noticed
    assert len(net.paid_at) < 200 / 2  # of 200 calls
    assert 0 < out.cost_usd < 0.1  # what was sent is still counted
    assert "/responses" not in net.phase_at


@pytest.mark.parametrize("only_openrouter", [None, DEAD], ids=["network", "openrouter"])
@pytest.mark.parametrize("call_s", [0.02, 2])
@pytest.mark.parametrize("lasts", [1, 2, 4])
def test_a_short_drop_during_the_probes_costs_nobody_anything(tmp_path, wallet, lasts, call_s,  # noqa: F811
                                                              only_openrouter):
    """Calls that never connected are made again, once each, and paid once."""
    calm = Net(tmp_path / "calm", wallet, call_s=call_s)
    expected = calm.run()
    for i, after in enumerate((0, 0.1, 0.3, 0.5)):
        net = Net(tmp_path / str(i), wallet, "probes", after=after, lasts=lasts, call_s=call_s,
                  only_openrouter=only_openrouter)
        out = net.run()
        assert out.status == "revealed" and out.unavailable == set()
        assert out.scores == expected.scores and out.ema == expected.ema
        assert out.cost_usd == pytest.approx(expected.cost_usd)
        assert len(net.env.router.calls) == len(calm.env.router.calls) == 200
        assert len(net.paid_at) > 200 or call_s > 1  # there was something to make again
        assert max(net.paid_at) < 200 / 6 * call_s + after + lasts + 2


def test_calls_that_never_connect_hold_no_money_and_end_on_time(tmp_path, wallet):  # noqa: F811
    """Only the free check gets through: the time budget ends the phase, and nothing was spent."""
    net = Net(tmp_path, wallet, "probes", call_s=0.02)
    net.env.validator.uplink = Uplink(HOSTS, transport=httpx.MockTransport(
        lambda _req: httpx.Response(200)))
    run_probes, seen = net.env.validator._run_probes, {}

    async def timed(*a, **kw):
        start = now()
        res = await run_probes(*a, **kw)
        seen.update(took=now() - start, cost=res[1], refused=res[2])
        return res

    net.env.validator._run_probes = timed
    out = net.run()
    assert out.status == "failed" and len(out.unavailable) == 20
    assert 240 <= seen["took"] <= 241 and seen["cost"] == 0 and seen["refused"] == set()
    assert len(net.paid_at) <= 6 * 240  # six at a time, a second apart


def test_a_call_that_may_have_been_sent_is_not_made_again(tmp_path, wallet):  # noqa: F811
    net = Net(tmp_path, wallet, call_s=0.02)
    chat, failed = net.env.router.chat, []

    async def once(slug, model, messages, **kw):
        res = await chat(slug, model, messages, **kw)
        if not net.env.router.is_health(messages, kw["max_tokens"]) and len(failed) < 3:
            failed.append(1)
            raise EndpointUnavailable("transport error: ReadError")
        return res

    net.env.router.chat = once
    assert net.run().status == "revealed"
    assert len(net.paid_at) == 200


def test_a_round_on_a_good_connection_is_scored(tmp_path, wallet):  # noqa: F811
    net = Net(tmp_path, wallet)
    out = net.run()
    assert out.status == "revealed" and min(out.scores.values()) > 0.3 and out.weights_set


def hostile_env(tmp_path, wallet, **kw):  # noqa: F811
    """One honest miner, and two whose prompts make every provider answer 5xx."""
    net = Net(tmp_path, wallet, miners=[
        FakeMiner(hk(1), "oracle"), FakeMiner(hk(2), "ok", suite("evil-a", 8)),
        FakeMiner(hk(3), "ok", suite("evil-b", 8))], call_s=0.1, **kw)
    chat = net.env.router.chat

    async def failing(slug, model, messages, **kw):
        if any("evil" in m["content"] for m in messages):
            raise EndpointUnavailable("HTTP 502")
        return await chat(slug, model, messages, **kw)

    net.env.router.chat = failing
    return net


def test_hostile_miners_cannot_cancel_a_round_with_dead_endpoints(tmp_path, wallet):  # noqa: F811
    """Every endpoint failed most of its calls, but not the honest miner's: it is scored on all of them."""
    net = hostile_env(tmp_path, wallet)
    out = net.run()
    assert out.unavailable == set() and out.scores[hk(1)] > 0.9
    assert out.status == "revealed" and set(out.scores) == set(EMA)
    assert out.ema[hk(2)] < EMA[hk(2)] and out.ema[hk(3)] < EMA[hk(3)]
    assert net.env.blob.doc("index.json")["rounds"][0]["status"] == "revealed"


@pytest.mark.parametrize("mode", ["offline", "timeout", "hang", "garbage"])
def test_miners_that_are_all_unreachable_are_scored_not_excused(tmp_path, wallet, mode):  # noqa: F811
    net = Net(tmp_path, wallet, miners=[FakeMiner(hk(i), "ok" if mode == "hang" else mode)
                                        for i in (1, 2, 3)])
    if mode == "hang":
        async def route(_req):
            await _hang()
        net.route = route
    out = net.run()
    assert out.status == "revealed" and set(out.scores.values()) == {0.0}
    assert out.ema[hk(1)] == pytest.approx(0.7 * EMA[hk(1)])


OUTAGE = pytest.mark.parametrize("answer", [DEAD, _hang, httpx.Response(502)],
                                 ids=["refused", "hangs", "502"])


@OUTAGE
@pytest.mark.parametrize("after, call_s", [(0, 5), (11, 5), (90, 5), (0, 0.01), (1, 0.05)])
def test_an_openrouter_outage_during_the_probes_moves_no_score(tmp_path, wallet, answer, after, call_s):  # noqa: F811
    """Also when every remaining call fails at once, so that the probes end before a second look."""
    net = Net(tmp_path, wallet, "probes", after=after, call_s=call_s, only_openrouter=answer)
    net.assert_failed(net.run(), "provider_unreachable")
    entry = net.env.blob.doc("index.json")["rounds"][0]
    assert (entry["id"], entry["status"], entry["reason"]) == (7, "failed", "provider_unreachable")
    assert "/responses" not in net.phase_at
    if call_s == 5:
        assert max(net.paid_at) <= net.from_ + 2 * (umod.POLL_S + umod.CHECK_TIMEOUT_S)


@OUTAGE
@pytest.mark.parametrize("hostile", [False, True])
def test_an_openrouter_outage_after_the_last_answer_does_not_matter(tmp_path, wallet, answer, hostile):  # noqa: F811
    net = (hostile_env if hostile else Net)(tmp_path, wallet, down_at="/responses", only_openrouter=answer)
    route = net.route

    async def slow(req):  # the outage is looked at several times before the last reply
        await asyncio.sleep(9.5)
        return await route(req)

    net.route = slow
    out = net.run()
    assert out.status == "revealed" and out.scores[hk(1)] > 0.3 and out.weights_set


def test_openrouter_first_and_then_everything_is_our_own_outage(tmp_path, wallet):  # noqa: F811
    net = Net(tmp_path, wallet, "probes", after=11, only_openrouter=DEAD)
    check = net.check

    async def worse(req):
        if net.down() and now() >= net.from_ + 5:
            raise DEAD
        return await check(req)

    net.env.validator.uplink = Uplink(HOSTS, transport=httpx.MockTransport(worse))
    net.assert_failed(net.run(), "validator_offline")


@pytest.mark.parametrize("status", [401, 403, 404, 429])
def test_openrouter_refusing_the_free_check_is_not_an_outage(tmp_path, wallet, status):  # noqa: F811
    net = Net(tmp_path, wallet)

    async def check(_req):
        return httpx.Response(status)

    net.env.validator.uplink = Uplink(HOSTS, transport=httpx.MockTransport(check))
    assert net.run().status == "revealed"


def test_one_missed_look_at_openrouter_fails_nothing(tmp_path, wallet):  # noqa: F811
    net = Net(tmp_path, wallet, "probes", after=29, lasts=3, only_openrouter=httpx.Response(503))
    assert net.run().status == "revealed"


def dead_when(net, dead) -> None:
    """Provider calls fail with a 5xx when dead(endpoint, prompt); OpenRouter's free check answers."""
    run_probes, chat = net.env.validator._run_probes, net.env.router.chat

    async def failing(slug, model, messages, **kw):
        res = await chat(slug, model, messages, **kw)
        if not net.env.router.is_health(messages, kw["max_tokens"]) and dead(None, messages[-1]["content"]):
            raise EndpointUnavailable("HTTP 502")
        return res

    async def probes(plan, *a, **kw):  # the router does not see labels: fail those here
        results, *rest = await run_probes(plan, *a, **kw)
        eps = {e.label: e for e in plan.endpoints}
        for (label, pk) in results:
            if dead(eps[label], json.loads(pk[0])["messages"][-1]["content"]):
                results[(label, pk)] = Unavailable()
        return results, *rest

    net.env.router.chat, net.env.validator._run_probes = failing, probes


@pytest.mark.parametrize("call_s", [0.01, 5])
def test_when_every_probe_set_fails_nobody_is_scored(tmp_path, wallet, call_s):  # noqa: F811
    """OpenRouter answers the free check, so this is no outage. Nothing was measured either way."""
    net = Net(tmp_path, wallet, call_s=call_s, miners=[
        FakeMiner(hk(i), "ok", suite(f"evil-{i}", 8)) for i in (1, 2, 3)])
    dead_when(net, lambda _ep, _text: True)
    out = net.run()
    assert len(out.unavailable) == 20 and "/responses" not in net.phase_at
    net.assert_failed(out, "too_few_scorable", turn_used=True)
    assert set(net.env.blob.docs) == {"index.json"}  # the signed buyer list is not touched


def first(plan_role, n):
    """dead(): the first n endpoints of a role, for every prompt."""
    seen: list[str] = []

    def dead(ep, _text):
        if ep is None or ep.role != plan_role:
            return False
        if ep.label not in seen:
            seen.append(ep.label)
        return ep.label in seen[:n]
    return dead


@pytest.mark.parametrize("role, n, status", [
    ("plant", N_PLANTS - MIN_PLANTS, "revealed"), ("plant", N_PLANTS - MIN_PLANTS + 1, "failed"),
    ("plant", N_PLANTS, "failed"), ("target", N_TARGETS, "revealed"),
    ("control", N_CONTROLS - MIN_CONTROLS, "revealed"), ("control", N_CONTROLS - MIN_CONTROLS + 1, "failed"),
    ("control", N_CONTROLS, "failed")])
def test_a_round_counts_only_with_enough_plants_and_controls(tmp_path, wallet, role, n, status):  # noqa: F811
    net = Net(tmp_path, wallet, call_s=0.01)
    dead_when(net, first(role, n))
    out = net.run()
    assert len(out.unavailable) == n
    if status == "failed":
        net.assert_failed(out, "too_few_scorable", turn_used=True)
    else:
        assert out.status == "revealed" and min(out.scores.values()) > 0.3


def test_always_clean_never_gains_from_dead_plants(tmp_path, wallet):  # noqa: F811
    class Clean(FakeMiner):
        async def handle(self, req, events):
            if req.url.path != "/responses":
                return await super().handle(req, events)
            body = json.loads(req.content)
            return httpx.Response(200, json={"sealed": fake_seal(Verdicts(
                round_id=body["round_id"], p={lb: 0.05 for lb in body["results"]}))})

    for n in range(N_PLANTS + 1):
        net = Net(tmp_path / str(n), wallet, call_s=0.01, miners=[
            FakeMiner(hk(1), "oracle"), Clean(hk(2)), Clean(hk(3), suite=suite("c"))])
        dead_when(net, first("plant", n))
        out = net.run()
        assert out.scores.get(hk(2), 0) == out.scores.get(hk(3), 0) == 0
        assert out.ema[hk(2)] <= EMA[hk(2)] and out.ema[hk(1)] >= EMA[hk(1)]


def test_an_outage_at_a_drand_relay_fails_nothing(tmp_path, wallet):  # noqa: F811
    net = Net(tmp_path, wallet)

    async def check(req):
        if HOSTS[1].endswith(req.url.host):
            raise DEAD
        return httpx.Response(200)

    net.env.validator.uplink = Uplink(HOSTS, transport=httpx.MockTransport(check))
    assert net.run().status == "revealed"


@pytest.mark.parametrize("exc, caught", [(CreditExhausted("402"), None), (RuntimeError("x"), RuntimeError)])
def test_no_check_outlives_a_round_that_raises(tmp_path, wallet, monkeypatch, exc, caught):  # noqa: F811
    net = Net(tmp_path, wallet)
    v = net.env.validator

    async def run_probes(*a, **kw):
        await asyncio.sleep(12)
        raise exc

    monkeypatch.setattr(v, "_run_probes", run_probes)

    async def run():
        if caught:
            with pytest.raises(caught):
                await v.run_round()
        else:
            assert (await v.run_round()).status == "paused_credit"
        assert asyncio.all_tasks() - {asyncio.current_task()} <= outer

    async def main():
        nonlocal outer
        outer = {asyncio.current_task()}
        await asyncio.create_task(run())

    outer = set()
    sim(main())


# ---- too late to seal --------------------------------------------------------------------------

async def _nothing(*_a):
    return None


def stalled(tmp_path, wallet, seconds, **kw):  # noqa: F811
    """The metagraph read after the reveal round is fixed takes `seconds`."""
    net = Net(tmp_path, wallet, **kw)
    chain = net.env.chain
    real = chain.miners

    async def miners(netuid):
        if not hasattr(net, "stalled"):
            net.stalled = True
            await asyncio.sleep(seconds)
        return await real(netuid)

    chain.miners = miners
    net.env.validator._record_incentive = _nothing  # it reads the metagraph too
    return net


@pytest.mark.parametrize("seconds", [275, 400])  # the reveal is about 290 s ahead
def test_too_close_to_the_reveal_nobody_is_asked_to_seal(tmp_path, wallet, seconds):  # noqa: F811
    net = stalled(tmp_path, wallet, seconds)
    out = net.run()
    net.assert_failed(out, "too_late_to_seal")
    assert "/responses" not in net.phase_at
    entry = net.env.blob.doc("index.json")["rounds"][0]
    assert entry["reason"] == "too_late_to_seal"


def test_late_because_we_were_offline_says_offline(tmp_path, wallet):  # noqa: F811
    net = stalled(tmp_path, wallet, 400, down_at="/probes")
    net.assert_failed(net.run(), "validator_offline")


def test_miners_using_all_their_time_do_not_make_a_round_late(tmp_path, wallet):  # noqa: F811
    """Some probes never answer and every miner takes 9.9 s in both phases: still time to seal."""
    net = Net(tmp_path, wallet)
    route, chat = net.route, net.env.router.chat

    async def slow(req):
        if req.url.path in ("/probes", "/responses"):
            await asyncio.sleep(9.9)
        return await route(req)

    async def stuck(slug, model, messages, **kw):
        if messages[-1]["content"] == "q3":
            await _hang()
        return await chat(slug, model, messages, **kw)

    net.route, net.env.router.chat = slow, stuck
    out = net.run()
    assert out.status == "revealed"
    assert net.phase_at["/responses"] >= 249 and all(out.verdicts.values())


def test_one_failed_round_costs_one_start(tmp_path, wallet):  # noqa: F811
    """A failed round counts as started: the next paid one comes after the interval, not before."""
    net = Net(tmp_path, wallet, "probes", after=3, lasts=40)
    env = net.env
    v = env.validator
    v.settings = v.settings.model_copy(update={"round_seconds": 21600, "startup_grace_s": 150})
    v.clock = now
    starts = []
    health = v._health_check

    async def timed(registry):
        starts.append(now())
        return await health(registry)

    v._health_check = timed

    async def main():
        task = asyncio.create_task(v.run_forever())
        await asyncio.sleep(21600 + 2000)
        task.cancel()

    v.state.last_round_started_at = START - 10**6
    sim(main())
    assert starts == [pytest.approx(150, abs=1), pytest.approx(21750, abs=15)]
    rounds = env.blob.doc("index.json")["rounds"]
    assert [(r["id"], r["status"]) for r in rounds] == [(8, "revealed"), (7, "failed")]
    assert rounds[1]["reason"] == "validator_offline"


def test_a_failed_round_is_published_once_blob_is_back(tmp_path, wallet):  # noqa: F811
    """Our outage usually takes Blob with it: the entry must not wait for the next round."""
    net = Net(tmp_path, wallet, "probes", after=3, lasts=1000)
    env, v = net.env, net.env.validator
    v.clock = now

    async def main():
        out = await v.run_round()
        assert out.status == "failed" and "index.json" not in env.blob.docs
        await v.between_rounds(now() + 20000)

    sim(main())
    entry = env.blob.doc("index.json")["rounds"][0]
    assert (entry["status"], entry["reason"]) == ("failed", "validator_offline")
    assert len(env.blob.puts) == 1  # written once, then left alone
    assert v.budget.used() == 3 + 1  # no write attempts while we are still offline
