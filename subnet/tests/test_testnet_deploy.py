"""scripts/testnet_deploy.py: planning and cost logic (no chain needed), and the compose
`testnet` profile. The coldkey holds 2.0 test TAO and nothing more, so the plan must fit."""

import importlib.util
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "testnet_deploy.py"


@pytest.fixture(scope="module")
def td():
    spec = importlib.util.spec_from_file_location("testnet_deploy", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


MINERS = [f"miner-{i}" for i in range(1, 10)]


def fresh(td, **kw):
    base = {"balance": 2.0, "netuid": None, "started": False, "registered": set(),
            "staked": False, "burn": 0.1, "burn_half_life": 360, "lock_cost": 1.0}
    base.update(kw)
    return td.Observed(**base)


def names(steps):
    return [s.name for s in steps]


def test_fresh_plan_registers_everything_in_order(td):
    steps = td.plan_steps(fresh(td), td.Config(), MINERS)
    assert names(steps) == (["register_subnet", "start_call", "set burn_half_life"]
                            + [f"register {m}" for m in MINERS] + ["add_stake"])


def test_fresh_plan_costs(td):
    cfg = td.Config()
    steps = td.plan_steps(fresh(td), cfg, MINERS)
    by = {s.name: s for s in steps}
    assert by["register_subnet"].tao == pytest.approx(1.0 + cfg.max_tip_tao)
    assert by["register miner-1"].tao == pytest.approx(cfg.max_burn_per_reg_tao)
    assert by["add_stake"].tao == pytest.approx(cfg.stake_tao)
    assert by["start_call"].tao == 0
    expected = (1.0 + cfg.max_tip_tao + 9 * cfg.max_burn_per_reg_tao + cfg.stake_tao
                + len(steps) * cfg.fee_tao)
    assert td.total_cost(steps, cfg) == pytest.approx(expected)


def test_default_plan_fits_two_tao_with_the_reserve(td):
    cfg = td.Config()
    steps = td.plan_steps(fresh(td), cfg, MINERS)
    assert td.total_cost(steps, cfg) + cfg.reserve_tao <= 2.0
    td.check_budget(steps, 2.0, cfg)  # does not raise


def test_budget_refuses_a_plan_past_the_balance(td):
    cfg = td.Config()
    steps = td.plan_steps(fresh(td, balance=1.2), cfg, MINERS)
    with pytest.raises(td.BudgetError, match="short"):
        td.check_budget(steps, 1.2, cfg)


def test_budget_never_exceeds_the_hard_cap_even_with_more_balance(td):
    cfg = td.Config(budget_tao=1.0)
    steps = td.plan_steps(fresh(td, balance=50.0), cfg, MINERS)
    with pytest.raises(td.BudgetError):
        td.check_budget(steps, 50.0, cfg)


# ---- fix round 1: the spend cap survives top-ups; a failed stake is retried ---------------

def _ext(step, success=True, **kw):
    return {"step": step, "success": success, **kw}


DEPLOYED = [  # the 2026-12-27 deploy, as testnet.json recorded it
    _ext("register_subnet", fee_tao=0.01173178, tip_tao=0.01, lock_tao=1.0),
    _ext("start_call", fee_tao=0.000172344),
    _ext("set burn_half_life", fee_tao=0.000171508),
    *[_ext(f"register miner-{i}", fee_tao=0.001089641, burn_tao=b)
      for i, b in enumerate([0.003876281, 0.000610514] + [0.0005] * 7, 1)],
    _ext("add_stake", fee_tao=0.000831473, amount_tao=0.2),
]


def test_spent_is_the_sum_of_recorded_extrinsic_costs(td):
    """The deploy spent 1.228652 TAO (balance 22.0 -> 20.771348). The recorded costs come to
    1.230701: each burn is read just before its registration and decays a little more (half-life
    1 block) by inclusion, so the count errs high, on the safe side of the cap, by < 0.003."""
    spent = td.spent_so_far({"extrinsics": DEPLOYED})
    assert spent == pytest.approx(1.230700669, abs=1e-9)
    assert 1.228652 <= spent <= 1.228652 + 0.003
    assert td.spent_so_far({}) == 0.0


def test_a_failed_extrinsic_counts_its_fee_only(td):
    state = {"extrinsics": [_ext("add_stake", success=False, fee_tao=0.0008, amount_tao=0.2),
                            _ext("register miner-1", success=False, fee_tao=0.001, burn_tao=0.004)]}
    assert td.spent_so_far(state) == pytest.approx(0.0018)


def test_registration_seen_only_on_chain_counts_lock_and_tip(td):
    state = {"extrinsics": [_ext("register_subnet", lock_tao=1.0, tip_tao=0.15,
                                 note="inclusion seen on chain, not by the client")]}
    assert td.spent_so_far(state) == pytest.approx(1.15)


def test_a_top_up_never_raises_the_spend_cap(td):
    """Review I-2: a faucet claim between (or during) runs must not hand the deploy a fresh
    2.0 TAO. The cap is counted from the recorded costs, whatever the balance does."""
    state = {"baseline_balance_tao": 22.0, "extrinsics": DEPLOYED}
    cfg = td.Config()
    spent = td.spent_so_far(state)
    for balance in (20.771348, 22.771348, 120.0):  # no top-up, a 2 TAO claim, a large gift
        with pytest.raises(td.BudgetError, match="cap"):
            td._guard(balance, spent, td.Step("add_stake", 0.8), cfg)
        td._guard(balance, spent, td.Step("add_stake", 0.7), cfg)
    big = [td.Step("register_subnet", 1.0)]
    with pytest.raises(td.BudgetError, match="cap"):
        td.check_budget(big, 120.0, td.remaining_cap(state, cfg))


def test_reserve_is_still_checked_against_the_balance(td):
    cfg = td.Config()
    with pytest.raises(td.BudgetError, match="reserve"):
        td._guard(0.25, 0.0, td.Step("add_stake", 0.1), cfg)


def test_stake_counts_only_when_it_succeeded(td):
    """Review I-1: a failed add_stake is recorded, and a re-run must retry it."""
    assert not td.stake_done({"extrinsics": [_ext("add_stake", success=False)]})
    assert not td.stake_done({"extrinsics": []})
    assert td.stake_done({"extrinsics": [_ext("add_stake", success=False),
                                         _ext("add_stake", success=True)]})


class _Bal:
    def __init__(self, tao):
        self.tao = tao


class _FakeClient:
    """Just enough of bt.Client for observe(): one owned, started subnet with everything
    registered."""

    def __init__(self, cold, vhot, miners, *, stake_alpha=0.0, price=0.0003, balance=20.77):
        self.cold, self.vhot, self.miners = cold, vhot, miners
        self.stake_alpha, self.price, self.balance = stake_alpha, price, balance

        class _Subnets:
            async def metagraph(_s, netuid, commitments=False):
                mg = type("MG", (), {})()
                mg.hotkeys = [vhot, *miners.values()]
                return mg

        self.subnets = _Subnets()

    async def read(self, name, **kw):
        stake = type("Alpha", (), {"alpha": self.stake_alpha})()  # .tao raises on alpha
        pos = type("Pos", (), {"hotkey": self.vhot, "netuid": 803, "stake": stake})()
        return {"balance": _Bal(self.balance), "subnet_registration_cost": _Bal(1.0),
                "netuids_for_hotkey": [803], "subnet_hyperparameters": {"burn_half_life": 1},
                "burn": _Bal(0.0005), "stake_for_coldkey": [pos] if self.stake_alpha else [],
                "alpha_price": {"netuid": 803, "tao_per_alpha": self.price,
                                "price_rao": int(self.price * 1e9)}}[name]

    async def query(self, item, args):
        return {"SubnetOwner": self.cold, "FirstEmissionBlockNumber": 8754236}[item.name]


async def test_observe_plans_the_stake_again_after_a_failed_stake(td):
    class _Key:
        def __init__(self, a):
            self.ss58_address = a

    class _Owner:
        coldkeypub, hotkeypub = _Key("5Cold"), _Key("5Val")

    miners = {f"miner-{i}": f"5M{i}" for i in range(1, 10)}
    client = _FakeClient("5Cold", "5Val", miners)
    failed = {"netuid": 803, "extrinsics": [*DEPLOYED[:-1], _ext("add_stake", success=False)]}
    # (a failed stake leaves no stake on chain: the fake client's coldkey stake is 0)
    obs = await td.observe(client, _Owner(), miners, failed)
    assert obs.netuid == 803 and obs.started and obs.registered == set(miners)
    assert names(td.plan_steps(obs, td.Config(), list(miners))) == ["add_stake"]
    done = await td.observe(client, _Owner(), miners, {"netuid": 803, "extrinsics": DEPLOYED})
    assert td.plan_steps(done, td.Config(), list(miners)) == []


def test_lock_above_the_cap_blocks_the_subnet_registration(td):
    with pytest.raises(td.BudgetError, match="lock"):
        td.plan_steps(fresh(td, lock_cost=2.0), td.Config(), MINERS)


def test_existing_subnet_is_never_registered_again(td):
    obs = fresh(td, netuid=781, started=True, registered=set(MINERS), staked=True,
                burn=0.0005, burn_half_life=1)
    assert td.plan_steps(obs, td.Config(), MINERS) == []


def test_partial_run_resumes_only_the_missing_steps(td):
    obs = fresh(td, netuid=781, started=False, registered={"miner-1", "miner-2"},
                burn=0.0005, burn_half_life=1)
    assert names(td.plan_steps(obs, td.Config(), MINERS)) == (
        ["start_call"] + [f"register {m}" for m in MINERS[2:]] + ["add_stake"])


def test_validator_is_registered_when_the_owner_hotkey_is_not_on_the_subnet(td):
    obs = fresh(td, netuid=781, started=True, registered=set(MINERS), staked=True,
                burn=0.1, burn_half_life=360, validator_registered=False)
    assert names(td.plan_steps(obs, td.Config(), MINERS)) == ["set burn_half_life",
                                                              "register validator"]


def test_burn_half_life_only_when_the_burn_is_too_high(td):
    cfg = td.Config()
    low = fresh(td, netuid=781, started=True, burn=0.0005, burn_half_life=360)
    high = fresh(td, netuid=781, started=True, burn=0.08, burn_half_life=360)
    already = fresh(td, netuid=781, started=True, burn=0.08, burn_half_life=cfg.burn_half_life)
    assert "set burn_half_life" not in names(td.plan_steps(low, cfg, MINERS))
    assert "set burn_half_life" in names(td.plan_steps(high, cfg, MINERS))
    assert "set burn_half_life" not in names(td.plan_steps(already, cfg, MINERS))
    assert "register miner-1" not in names(td.plan_steps(fresh(td, netuid=781, started=True,
                                                                registered=set(MINERS)), cfg, MINERS))


@pytest.mark.parametrize("last,head,window", [
    (8736359, 8737000, 8737079),   # rate limit still running: the next open block
    (8736359, 8737079, 8737079),   # open now
    (8736359, 8737500, 8737500),   # nobody took the window: open since, submit now
])
def test_next_window(td, last, head, window):
    assert td.next_window(last, 720, head) == window


def test_tip_escalates_per_lost_window_and_stays_capped(td):
    cfg = td.Config(tip_tao=0.15, tip_step_tao=0.1, max_tip_tao=0.35)
    assert [td.tip_for_attempt(i, cfg) for i in range(5)] == pytest.approx(
        [0.15, 0.25, 0.35, 0.35, 0.35])


def test_burn_guard(td):
    cfg = td.Config(max_burn_per_reg_tao=0.005)
    assert td.burn_ok(0.0005, cfg)
    assert td.burn_ok(0.005, cfg)
    assert not td.burn_ok(0.0051, cfg)


def test_kinds_follow_the_local_demo_order(td):
    kinds = td.miner_kinds([f"hk{i}" for i in range(9)])
    assert list(kinds.values()) == (["reference", "always_clean", "copier", "lookup"]
                                    + ["sybil"] * 5)


# ---- compose `testnet` profile -----------------------------------------------------------

COMPOSE = Path("/app/docker-compose.yml")
if not COMPOSE.exists():  # running outside the dev container
    COMPOSE = Path(__file__).resolve().parents[2] / "docker-compose.yml"


@pytest.fixture(scope="module")
def compose():
    yaml = pytest.importorskip("yaml")
    assert COMPOSE.exists(), "docker-compose.yml must be mounted into the dev container"
    return yaml.safe_load(COMPOSE.read_text("utf-8"))


def env_of(svc):
    env = svc.get("environment", [])
    if isinstance(env, dict):
        return {k: str(v) for k, v in env.items()}
    return dict(e.split("=", 1) if "=" in e else (e, None) for e in env)


def _testnet_services(compose):
    return {n: s for n, s in compose["services"].items() if "testnet" in (s.get("profiles") or [])}


def test_testnet_profile_runs_one_validator_and_the_demo_miners(compose):
    svcs = _testnet_services(compose)
    assert set(svcs) == {"validator-testnet", "miners-testnet"}
    for s in svcs.values():
        assert env_of(s)["QS_NETWORK"] == "test"
        assert "chain" not in (s.get("depends_on") or [])
    v, m = svcs["validator-testnet"], svcs["miners-testnet"]
    assert env_of(v)["QS_NETUID"] == env_of(m)["QS_NETUID"]
    assert env_of(v)["QS_WALLET_NAME"] == "qs-owner" and env_of(v)["QS_HOTKEY"] == "validator"
    assert v.get("restart") == m.get("restart") == "unless-stopped"


def test_testnet_validator_restarts_resume_the_schedule_and_never_force_a_round(compose):
    v, local = compose["services"]["validator-testnet"], compose["services"]["validator"]
    # the grace lets the miners, booting at the same moment, serve before the first round
    assert env_of(v)["QS_STARTUP_GRACE_SECONDS"] == "${QS_STARTUP_GRACE_SECONDS:-150}"
    # `--once` forces a paid round: in the service command every automatic restart would repeat it.
    # `--no-sync`: a plain `uv run` in a fresh container needs PyPI, so a boot offline would fail
    assert v["command"] == ["uv", "run", "--no-sync", "quantsnare", "validator"]
    assert "restart" not in local and "QS_STARTUP_GRACE_SECONDS" not in env_of(local)
    assert local["command"] == ["uv", "run", "quantsnare", "validator"]


def test_testnet_coldkey_is_mounted_read_only_into_the_validator_only(compose):
    svcs = _testnet_services(compose)
    v_mounts = svcs["validator-testnet"]["volumes"]
    cold = [x for x in v_mounts if "bittensor-wallets/qs-owner" in x]
    assert cold and all(x.endswith(":ro") for x in cold)
    assert not any("qs-owner" in x or ".secrets" in x for x in svcs["miners-testnet"]["volumes"])
    assert "env_file" not in svcs["miners-testnet"]  # miners get no secrets


def _sources(svc):
    """{container path: (host path, read-only)} of a service's mounts."""
    out = {}
    for v in svc.get("volumes", []):
        source, target = v.removesuffix(":ro").rsplit(":", 1)  # the source may hold ${VAR:-x}
        out[target] = (source, v.endswith(":ro"))
    return out


def test_testnet_services_run_the_released_image_never_the_working_tree(compose):
    for svc in _testnet_services(compose).values():
        # scripts/live.sh names the release; without it the tag does not exist, so nothing starts
        assert svc["image"] == ("quantsnare-subnet:live-"
                                "${QS_LIVE_RELEASE:-none-use-subnet-scripts-live.sh}")
        assert "build" not in svc and svc["pull_policy"] == "never"  # `up --build` bakes nothing
        assert not [s for s, _ in _sources(svc).values() if s.startswith("./subnet")]
    others = {n: s["image"] for n, s in compose["services"].items()
              if "build" in s and n not in _testnet_services(compose)}
    assert set(others) == {"dev", "validator", "miners", "testnet-deploy"}
    assert set(others.values()) == {"quantsnare-subnet:dev"}
    for name in ("dev", "validator", "testnet-deploy"):
        assert _sources(compose["services"][name])["/app/subnet"] == ("./subnet", False)


def test_testnet_validator_keeps_its_state_directory(compose):
    mounts = _sources(compose["services"]["validator-testnet"])
    assert mounts["/root/.bittensor/wallets"] == ("./.wallets/testnet", False)


def test_only_the_testnet_validator_mounts_the_withheld_pack_read_only(compose):
    svcs = compose["services"]
    assert _sources(svcs["validator-testnet"])["/app/subnet/quantsnare/_withheld"] == (
        "./.wallets/live/releases/${QS_LIVE_RELEASE:-none}/withheld", True)
    for name in ("miners", "miners-testnet"):
        mounts = _sources(svcs[name])
        assert not [t for t in mounts if t.startswith("/app")]
        assert not [s for s, _ in mounts.values()
                    if "withheld" in s or "live" in s or s in ("./.wallets", "./.wallets/testnet")]


def test_testnet_miners_advertise_the_fixed_ip_the_validator_dials(compose):
    m = _testnet_services(compose)["miners-testnet"]
    ip = m["networks"]["qs-testnet"]["ipv4_address"]
    assert env_of(m)["QS_PUBLIC_IP"] == ip
    subnet = compose["networks"]["qs-testnet"]["ipam"]["config"][0]["subnet"]
    assert ip.rsplit(".", 1)[0] == subnet.split("/")[0].rsplit(".", 1)[0]
    v = _testnet_services(compose)["validator-testnet"]
    assert "qs-testnet" in v["networks"]
    # the validator dials only public axons on testnet, plus exactly these demo miners
    assert env_of(v)["QS_AXON_ALLOW"] == f"{ip}:8091-8099"
    assert "QS_ALLOW_PRIVATE_AXONS" not in env_of(v)


def test_only_the_local_chain_validator_opts_in_to_private_axons(compose):
    opted = {n for n, svc in compose["services"].items()
             if env_of(svc).get("QS_ALLOW_PRIVATE_AXONS") == "1"}
    assert opted == {"validator"}
    assert env_of(compose["services"]["validator"])["QS_NETWORK"] == "ws://chain:9944"


def test_testnet_miners_keep_the_default_validator_stake_bar(compose):
    """The testnet validator (subnet owner hotkey, ~7,658 alpha after the deploy) clears the
    default 1000-alpha bar, so the miners do not lower it."""
    m = _testnet_services(compose)["miners-testnet"]
    assert "QS_MIN_VALIDATOR_STAKE" not in env_of(m)
    assert env_of(m)["QS_NETUID"] == "${QS_TESTNET_NETUID:-803}"


# ---- fix round 2: the cap cannot fail open (pending, baseline, adoption, chain stake) ------

class _Owner:
    class _K:
        def __init__(self, a):
            self.ss58_address = a

    coldkeypub, hotkeypub = _K("5Cold"), _K("5Val")


MINER_SS58 = {f"miner-{i}": f"5M{i}" for i in range(1, 10)}


def test_a_pending_entry_counts_at_its_worst_case(td):
    state = {"extrinsics": [*DEPLOYED[:-1]]}
    before = td.spent_so_far(state)
    p = td.add_pending(state, "add_stake", 0.202, valid_until=8754400)
    assert p["status"] == "pending"
    assert td.spent_so_far(state) == pytest.approx(before + 0.202)


class _Res:
    """ExtrinsicResult as the SDK shapes it: included (extrinsic_id set), a definite pool
    rejection (no id, an error, no flag), or an unknown outcome (no id,
    data={"submission_outcome_unknown": True})."""

    def __init__(self, success, extrinsic_id=None, fee=None, *, unknown=False, error=None,
                 events=()):
        self.success, self.extrinsic_id, self.fee = success, extrinsic_id, fee
        self.block_hash = self.explorer_url = None
        self.message = "" if success else "boom"
        self.data = {"submission_outcome_unknown": True} if unknown else {}
        self.error = error if error is not None else (None if success or extrinsic_id or unknown
                                                      else RuntimeError("pool rejected"))
        self.events = list(events)


class _InfoClient:
    async def block_info(self, blk):
        return type("I", (), {"extrinsics": [{"extrinsic_hash": "0xabc"}] * 8})()


async def test_crash_between_submit_and_record_keeps_the_worst_case(td, tmp_path, monkeypatch):
    """The extrinsic may have landed but the RPC call raised (or the process died): the pending
    entry stays, so a re-run counts it at its worst case instead of nothing."""
    monkeypatch.setattr(td, "WALLET_PATH", str(tmp_path))
    state = {"extrinsics": []}

    async def send():
        raise ConnectionError("socket closed after submit")

    with pytest.raises(ConnectionError):
        await td._tracked(_InfoClient(), state, "add_stake", 0.202, 100, send, amount_tao=0.2)
    saved = __import__("json").loads((tmp_path / "testnet.json").read_text())
    assert [e["status"] for e in saved["extrinsics"]] == ["pending"]
    assert td.spent_so_far(saved) == pytest.approx(0.202)


async def test_tracked_settles_or_drops_the_pending_entry(td, tmp_path, monkeypatch):
    monkeypatch.setattr(td, "WALLET_PATH", str(tmp_path))
    state = {"extrinsics": []}

    async def landed():
        return _Res(True, "8754275-6", fee=_Bal(0.0008))

    await td._tracked(_InfoClient(), state, "add_stake", 0.202, 100, landed, amount_tao=0.2)
    assert td.spent_so_far(state) == pytest.approx(0.2008)

    async def refused():  # never included (definite pool rejection): it cost nothing
        return _Res(False)

    await td._tracked(_InfoClient(), state, "register miner-1", 0.007, 100, refused)
    assert td.spent_so_far(state) == pytest.approx(0.2008)

    async def failed_on_chain():  # included but failed: the fee was paid
        return _Res(False, "8754280-6", fee=_Bal(0.001))

    await td._tracked(_InfoClient(), state, "register miner-1", 0.007, 100, failed_on_chain,
                      burn_tao=0.005)
    assert td.spent_so_far(state) == pytest.approx(0.2018)
    assert not any(e.get("status") == "pending" for e in state["extrinsics"])


def test_expired_pending_entries_resolve_from_the_chain(td):
    cfg = td.Config()
    obs = fresh(td, netuid=803, started=True, registered={"miner-1"}, staked=False,
                burn=0.0005, burn_half_life=1)
    obs.chain_stake_tao = 0.19
    state = {"extrinsics": []}
    td.add_pending(state, "add_stake", 0.202, valid_until=100)        # landed (chain shows it)
    td.add_pending(state, "register miner-1", 0.007, valid_until=100)  # landed
    td.add_pending(state, "register miner-2", 0.007, valid_until=100)  # never landed
    td.add_pending(state, "register miner-3", 0.007, valid_until=500)  # may still land
    td.resolve_pending(state, obs, head=200, cfg=cfg)
    st = {e["step"]: e["status"] for e in state["extrinsics"]}
    assert st == {"add_stake": "assumed", "register miner-1": "assumed",
                  "register miner-3": "pending"}
    assert td.spent_so_far(state) == pytest.approx(0.202 + 0.007 + 0.007)
    assert td.unresolved_pending(state, head=200) == ["register miner-3"]


def test_a_top_up_or_an_unrecorded_spend_against_the_baseline(td):
    """spent = max(recorded + pending, baseline - balance): a top-up cannot lower it, and a spend
    the state file never saw still counts."""
    state = {"baseline_balance_tao": 22.0, "extrinsics": DEPLOYED}
    recorded = td.spent_so_far(state)
    assert td.spent_so_far(state, 22.77) == pytest.approx(recorded)       # top-up
    assert td.spent_so_far(state, 120.0) == pytest.approx(recorded)       # large gift
    assert td.spent_so_far({"baseline_balance_tao": 22.0, "extrinsics": []},
                           20.77) == pytest.approx(1.23)                  # unrecorded
    assert td.spent_so_far(state, 20.0) == pytest.approx(2.0)             # more left than recorded


def test_baseline_is_recorded_once_and_never_overwritten(td):
    state = {"extrinsics": DEPLOYED}
    td.ensure_baseline(state, 20.771348)  # legacy file: reconstructed as balance + recorded
    assert state["baseline_balance_tao"] == pytest.approx(20.771348 + td.spent_so_far(
        {"extrinsics": DEPLOYED}))
    first = state["baseline_balance_tao"]
    td.ensure_baseline(state, 50.0)
    assert state["baseline_balance_tao"] == first


async def test_an_adopted_subnet_is_charged_and_never_registered_again(td):
    """A subnet the coldkey owns with no recorded extrinsic (e.g. the process died before
    _record): observe() finds it, its cost is charged as `adopted`, nothing is re-registered."""
    cfg = td.Config()
    client = _FakeClient("5Cold", "5Val", MINER_SS58, stake_alpha=700.0, price=0.0003)
    state = {"extrinsics": []}
    obs = await td.observe(client, _Owner(), MINER_SS58, state)
    added = td.adopt_unrecorded(state, obs, cfg, list(MINER_SS58))
    steps = {e["step"] for e in added}
    assert {"register_subnet", "start_call", "add_stake"} <= steps
    assert {f"register miner-{i}" for i in range(1, 10)} <= steps
    assert all(e["status"] == "adopted" for e in added)
    by = {e["step"]: e["est_tao"] for e in added}
    assert by["register_subnet"] == pytest.approx(cfg.max_lock_tao + cfg.max_tip_tao + cfg.fee_tao)
    assert by["add_stake"] == pytest.approx(cfg.stake_tao + cfg.fee_tao)
    assert td.plan_steps(obs, cfg, list(MINER_SS58)) == []
    assert td.adopt_unrecorded(state, obs, cfg, list(MINER_SS58)) == []  # idempotent


async def test_staked_is_derived_from_the_chain_too(td):
    cfg = td.Config()
    no_record = {"netuid": 803, "extrinsics": [*DEPLOYED[:-1]]}
    on_chain = await td.observe(_FakeClient("5Cold", "5Val", MINER_SS58, stake_alpha=684.0,
                                            price=0.0003), _Owner(), MINER_SS58, no_record)
    assert on_chain.chain_stake_tao == pytest.approx(684.0 * 0.0003)
    assert td.plan_steps(on_chain, cfg, list(MINER_SS58)) == []
    dust = await td.observe(_FakeClient("5Cold", "5Val", MINER_SS58, stake_alpha=10.0,
                                        price=0.0003), _Owner(), MINER_SS58, no_record)
    assert names(td.plan_steps(dust, cfg, list(MINER_SS58))) == ["add_stake"]  # owner-cut dust


async def test_the_real_testnet_json_migrates_without_re_registering(td):
    """testnet.json as the 2026-12-27 deploy wrote it (no status fields, baseline 22.0): it still
    reports ~1.23 TAO spent, adopts nothing and plans nothing."""
    cfg = td.Config()
    legacy = {"baseline_balance_tao": 22.0, "netuid": 803, "network": "test",
              "extrinsics": [dict(e) for e in DEPLOYED]}
    client = _FakeClient("5Cold", "5Val", MINER_SS58, stake_alpha=684.0, price=0.0003,
                         balance=20.770121)
    obs = await td.observe(client, _Owner(), MINER_SS58, legacy)
    td.resolve_pending(legacy, obs, head=8755000, cfg=cfg)
    assert td.adopt_unrecorded(legacy, obs, cfg, list(MINER_SS58)) == []
    td.ensure_baseline(legacy, obs.balance)
    assert legacy["baseline_balance_tao"] == 22.0
    assert td.spent_so_far(legacy, obs.balance) == pytest.approx(1.230700669, abs=1e-6)
    assert td.plan_steps(obs, cfg, list(MINER_SS58)) == []
    assert obs.netuid == 803  # found from testnet.json: no register_subnet step


# ---- fix round 3: unknown outcomes stay charged; lost windows retry; failed stake wins -----

def test_outcome_classification(td):
    assert td.outcome(_Res(True, "1-2")) == "included"
    assert td.outcome(_Res(False, "1-2")) == "included"          # dispatch error, fee paid
    assert td.outcome(_Res(False)) == "rejected"                 # definite pool rejection
    assert td.outcome(_Res(False, unknown=True)) == "unknown"    # watch dropped after submit
    assert td.outcome(_Res(True)) == "unknown"                   # "submitted, not waiting"
    bare = _Res(False)
    bare.error = None
    assert td.outcome(bare) == "unknown"                         # no evidence it was refused


async def test_tracked_keeps_an_unknown_outcome_pending_and_stops(td, tmp_path, monkeypatch):
    """N-3: the SDK returns success=False, no id, data.submission_outcome_unknown when the watch
    drops after the submit. The stake may have landed: it stays charged and the run stops."""
    monkeypatch.setattr(td, "WALLET_PATH", str(tmp_path))
    state = {"extrinsics": []}

    async def unknown():
        return _Res(False, unknown=True)

    with pytest.raises(td.OutcomeUnknown):
        await td._tracked(_InfoClient(), state, "add_stake", 0.202, 100, unknown)
    saved = __import__("json").loads((tmp_path / "testnet.json").read_text())
    assert [(e["step"], e["status"]) for e in saved["extrinsics"]] == [("add_stake", "pending")]
    assert td.spent_so_far(saved) == pytest.approx(0.202)


class _Cold:
    ss58_address = "5Cold"

    def sign(self, payload):
        return b"sig"


class _RegOwner:
    coldkeypub = hotkeypub = None
    coldkey = _Cold()


_RegOwner.coldkeypub = _Owner.coldkeypub
_RegOwner.hotkeypub = _Owner.hotkeypub


class _RegClient(_InfoClient):
    """A chain for _register_subnet: the window is open now; each submit returns the next
    scripted result; `lands_after` find calls later the subnet shows up as ours."""

    def __init__(self, results, lands_after=None):
        self.results, self.lands_after = list(results), lands_after
        self.head, self.submits, self.finds = 9_000, 0, 0
        self.landed = False

    async def compose(self, call):
        return call

    async def block(self):
        self.head += 1
        return self.head

    async def prepare_call(self, call, **kw):
        return type("U", (), {"payload": b"p"})()

    async def submit_signature(self, unsigned, sig, **kw):
        self.submits += 1
        return self.results.pop(0)

    async def query_map(self, item, args):
        return {(1,): self.head - 800}  # last registration long ago: the window is open

    async def read(self, name, **kw):
        if name == "netuids_for_hotkey":
            self.finds += 1
            if self.lands_after is not None and self.finds > self.lands_after:
                self.landed = True
            return [803] if self.landed else []
        return {"subnet_registration_cost": _Bal(1.0), "balance": _Bal(20.0)}[name]

    async def query(self, item, args):
        return "5Cold" if self.landed else None


async def _no_sleep(_s):
    return None


@pytest.fixture
def reg(td, tmp_path, monkeypatch):
    monkeypatch.setattr(td, "WALLET_PATH", str(tmp_path))
    monkeypatch.setattr(td.asyncio, "sleep", _no_sleep)

    async def run(client, state):
        async def balance():
            return 20.0
        return await td._register_subnet(client, _RegOwner(), td.Config(windows=3), state, balance)
    return run


async def test_register_unknown_outcome_that_landed_is_assumed_not_re_sent(td, reg):
    # finds: w1 start, w1 before the send, then the check after the unknown outcome sees it
    client = _RegClient([_Res(False, unknown=True)], lands_after=2)
    state = {"extrinsics": []}
    assert await reg(client, state) == 803
    assert client.submits == 1
    (e,) = state["extrinsics"]
    assert e["status"] == "assumed" and state["netuid"] == 803
    assert td.spent_so_far(state) == pytest.approx(1.0 + 0.15 + td.Config().fee_tao)


async def test_registration_landing_after_a_reported_failure_is_never_re_registered(td, reg):
    """Commit review of 996fca1: the next window first asks the chain; a subnet found there is
    `assumed` (still charged) and returned, never registered a second time."""
    # finds: w1 start, w1 before the send, w1 after the unknown outcome; w2 start sees it
    client = _RegClient([_Res(False, unknown=True), _Res(True, "9-1")], lands_after=3)
    state = {"extrinsics": []}
    assert await reg(client, state) == 803
    assert client.submits == 1  # the second window found it on chain instead of sending again
    assert [(x["step"], x["status"]) for x in state["extrinsics"]] == [("register_subnet",
                                                                        "assumed")]


async def test_a_lost_window_tries_the_next_one(td, reg):
    """A definite pool rejection (someone else's registration won the block) is not an abort."""
    # finds: start and before-send of windows 1 and 2, then the netuid lookup after the success
    client = _RegClient([_Res(False), _Res(True, "9-1")], lands_after=4)
    state = {"extrinsics": []}
    assert await reg(client, state) == 803
    assert client.submits == 2
    assert [x.get("status", "recorded") for x in state["extrinsics"]] == ["recorded"]


async def test_an_on_chain_dispatch_error_still_raises(td, reg):
    client = _RegClient([_Res(False, "9-1", fee=_Bal(0.0117))])
    state = {"extrinsics": []}
    with pytest.raises(RuntimeError, match="failed on chain"):
        await reg(client, state)
    assert td.spent_so_far(state) == pytest.approx(0.0117)  # the fee, no lock


async def test_a_failed_stake_after_the_last_success_overrides_the_chain(td):
    """Review minor: owner cut or price can lift the coldkey's position over the threshold; a
    recorded failed add_stake (with no success after it) still gets retried, and is not charged
    as adopted."""
    cfg = td.Config()
    failed = {"netuid": 803, "extrinsics": [*DEPLOYED[:-1], _ext("add_stake", success=False,
                                                                  fee_tao=0.0008)]}
    client = _FakeClient("5Cold", "5Val", MINER_SS58, stake_alpha=700.0, price=0.0008)
    obs = await td.observe(client, _Owner(), MINER_SS58, failed)
    assert obs.chain_stake_tao > cfg.stake_tao
    assert names(td.plan_steps(obs, cfg, list(MINER_SS58))) == ["add_stake"]
    assert td.adopt_unrecorded(failed, obs, cfg, list(MINER_SS58)) == []
    retried = {"netuid": 803, "extrinsics": [*failed["extrinsics"], _ext("add_stake",
                                                                       amount_tao=0.2)]}
    obs = await td.observe(client, _Owner(), MINER_SS58, retried)
    assert td.plan_steps(obs, cfg, list(MINER_SS58)) == []


# ---- fix round 4: a landed pending stake is never re-staked; lost windows survive the wait ----

async def test_failed_then_pending_stake_that_landed_is_not_staked_again(td):
    """B-1: a recorded failed add_stake, then a retry whose outcome was unknown but which landed.
    The pending entry resolves from the chain position snapshotted before its submit, not from
    the failed-last override: it becomes `assumed`, and no second stake is planned."""
    cfg = td.Config()
    state = {"netuid": 803, "extrinsics": [*DEPLOYED[:-1], _ext("add_stake", success=False,
                                                                 fee_tao=0.0008)]}
    td.add_pending(state, "add_stake", 0.202, valid_until=100, stake_before_alpha=100.0)
    client = _FakeClient("5Cold", "5Val", MINER_SS58, stake_alpha=700.0, price=0.0004)
    obs = await td.observe(client, _Owner(), MINER_SS58, state)
    td.resolve_pending(state, obs, head=200, cfg=cfg)
    stakes = [(e.get("success"), e.get("status")) for e in state["extrinsics"]
              if e["step"] == "add_stake"]
    assert stakes == [(False, None), (None, "assumed")]
    assert not obs.stake_failed_last and obs.staked  # recomputed after the resolution
    assert td.adopt_unrecorded(state, obs, cfg, list(MINER_SS58)) == []
    assert td.plan_steps(obs, cfg, list(MINER_SS58)) == []
    again = await td.observe(client, _Owner(), MINER_SS58, state)
    assert td.plan_steps(again, cfg, list(MINER_SS58)) == []


async def test_failed_then_pending_stake_that_never_landed_is_retried(td):
    """The position did not grow since the snapshot (only owner cut or price lifted it over the
    threshold): the pending entry is dropped and the stake is planned again."""
    cfg = td.Config()
    state = {"netuid": 803, "extrinsics": [*DEPLOYED[:-1], _ext("add_stake", success=False,
                                                                 fee_tao=0.0008)]}
    td.add_pending(state, "add_stake", 0.202, valid_until=100, stake_before_alpha=700.0)
    client = _FakeClient("5Cold", "5Val", MINER_SS58, stake_alpha=700.0, price=0.0004)
    obs = await td.observe(client, _Owner(), MINER_SS58, state)
    assert obs.chain_stake_tao > 0.5 * cfg.stake_tao
    td.resolve_pending(state, obs, head=200, cfg=cfg)
    assert not any(e.get("status") == "pending" for e in state["extrinsics"])
    assert names(td.plan_steps(obs, cfg, list(MINER_SS58))) == ["add_stake"]


async def test_tracked_saves_the_snapshot_in_the_pending_entry(td, tmp_path, monkeypatch):
    monkeypatch.setattr(td, "WALLET_PATH", str(tmp_path))
    state = {"extrinsics": []}

    async def unknown():
        return _Res(False, unknown=True)

    with pytest.raises(td.OutcomeUnknown):
        await td._tracked(_InfoClient(), state, "add_stake", 0.202, 100, unknown,
                          snapshot={"stake_before_alpha": 684.5})
    saved = __import__("json").loads((tmp_path / "testnet.json").read_text())
    assert saved["extrinsics"][0]["stake_before_alpha"] == 684.5


class _WaitClient(_RegClient):
    """Each window really waits: the next one opens 720 blocks after the last submit, so a
    pending entry from the previous window is long past its 32-block era when the send comes."""

    def __init__(self, results, lands_after=None):
        super().__init__(results, lands_after)
        self.last = self.head - 800

    async def submit_signature(self, unsigned, sig, **kw):
        self.last = self.head  # another registration (or ours, unseen) took this window
        return await super().submit_signature(unsigned, sig, **kw)

    async def query_map(self, item, args):
        return {(1,): self.last}


async def test_unknown_outcome_then_next_window_proceeds_when_the_era_expired(td, reg):
    """B-2: the window-1 submit's outcome is unknown and it never lands. Window 2 starts inside
    its era (kept, charged), but after the wait the chain shows no subnet and the era is over:
    the entry is dropped before the cap check, and window 2 is sent."""
    # finds: w1 start, w1 after-wait, w1 post-submit, w2 start, w2 after-wait, netuid lookup
    client = _WaitClient([_Res(False, unknown=True), _Res(True, "9-1")], lands_after=5)
    state = {"extrinsics": []}
    assert await reg(client, state) == 803
    assert client.submits == 2
    assert [x.get("status", "recorded") for x in state["extrinsics"]] == ["recorded"]
    assert td.spent_so_far(state) == pytest.approx(1.0 + 0.25)  # lock + window-2 tip


async def test_unknown_outcome_then_next_window_returns_the_subnet_when_it_landed(td, reg):
    """The window-1 submit landed but the chain showed it only after the wait for window 2: the
    check before the send finds it, marks the entry `assumed` and returns; nothing is re-sent."""
    client = _WaitClient([_Res(False, unknown=True), _Res(True, "9-1")], lands_after=4)
    state = {"extrinsics": []}
    assert await reg(client, state) == 803
    assert client.submits == 1
    assert [(x["step"], x["status"]) for x in state["extrinsics"]] == [("register_subnet",
                                                                        "assumed")]
    assert state["netuid"] == 803


# ---- only testnet, unless told otherwise in so many words -----------------------------------

MAINNET = "--allow-mainnet-and-spend-real-tao"


def _run_main(td, monkeypatch, tmp_path, *argv, env=None):
    """main() with the chain client replaced: returns the networks it tried to connect to."""
    import bittensor as bt

    tried = []

    class Connected(Exception):
        pass

    def client(network, *_a, **_kw):
        tried.append(network)
        raise Connected

    monkeypatch.setattr(bt, "Client", client)
    monkeypatch.setattr(td, "_wallets", lambda *_a, **_kw: (None, {}))
    monkeypatch.setattr(td, "WALLET_PATH", str(tmp_path))
    monkeypatch.setattr(sys, "argv", ["testnet_deploy.py", *argv])
    monkeypatch.delenv("QS_NETWORK", raising=False)
    if env:
        monkeypatch.setenv("QS_NETWORK", env)
    with pytest.raises((Connected, SystemExit)) as err:
        td.main()
    return tried, str(err.value)


@pytest.mark.parametrize("network", [
    "finney", "Finney", " finney", "mainnet", "main", "archive", "devnet", "", "test2",
    "wss://entrypoint-finney.opentensor.ai:443", "wss://archive.chain.opentensor.ai:443",
    "wss://lite.chain.opentensor.ai:443", "wss://my-own-node.example:443",
    "wss://test.finney.opentensor.ai.example:443", "wss://test.finney.opentensor.ai@evil.example",
])
def test_anything_but_testnet_is_refused(td, monkeypatch, tmp_path, network):
    for argv, env in ((["--network", network], None), ([], network or "finney"),
                      (["--network", network, "--dry-run"], None)):
        tried, message = _run_main(td, monkeypatch, tmp_path, *argv, env=env)
        assert tried == [] and MAINNET in message


@pytest.mark.parametrize("network", ["test", "wss://test.finney.opentensor.ai:443"])
def test_testnet_is_accepted(td, monkeypatch, tmp_path, network):
    assert _run_main(td, monkeypatch, tmp_path, "--network", network)[0] == [network]
    assert _run_main(td, monkeypatch, tmp_path)[0] == ["test"]  # the default


def test_mainnet_needs_the_whole_flag(td, monkeypatch, tmp_path):
    assert _run_main(td, monkeypatch, tmp_path, "--network", "finney", MAINNET)[0] == ["finney"]
    assert _run_main(td, monkeypatch, tmp_path, "--network", "finney", MAINNET[:10])[0] == []
    assert _run_main(td, monkeypatch, tmp_path, "--network", "ws://chain:9944", MAINNET)[0] == []
