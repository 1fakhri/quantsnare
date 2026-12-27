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


def test_spend_cap_counts_every_run_from_the_first_baseline(td):
    """The cap is on what this deploy spends, not on the balance: extra TAO on the coldkey
    never raises it, and a resumed run counts what earlier runs spent."""
    state = {"baseline_balance_tao": 22.0}
    assert td.spent_so_far(state, 20.6) == pytest.approx(1.4)
    assert td.spent_so_far({}, 22.0) == 0.0
    cfg = td.Config()
    with pytest.raises(td.BudgetError, match="cap"):
        td._guard(20.6, td.spent_so_far(state, 20.6), td.Step("add_stake", 0.6), cfg, 22.0)
    td._guard(20.6, td.spent_so_far(state, 20.6), td.Step("add_stake", 0.2), cfg, 22.0)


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
    # every validator start runs a round at once, so it never restarts by itself; miners may
    assert "restart" not in v and m.get("restart") == "unless-stopped"


def test_testnet_coldkey_is_mounted_read_only_into_the_validator_only(compose):
    svcs = _testnet_services(compose)
    v_mounts = svcs["validator-testnet"]["volumes"]
    cold = [x for x in v_mounts if "bittensor-wallets/qs-owner" in x]
    assert cold and all(x.endswith(":ro") for x in cold)
    assert not any("qs-owner" in x or ".secrets" in x for x in svcs["miners-testnet"]["volumes"])
    assert "env_file" not in svcs["miners-testnet"]  # miners get no secrets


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


def test_testnet_miners_keep_the_default_validator_stake_bar(compose):
    """The testnet validator (subnet owner hotkey, ~7,658 alpha after the deploy) clears the
    default 1000-alpha bar, so the miners do not lower it."""
    m = _testnet_services(compose)["miners-testnet"]
    assert "QS_MIN_VALIDATOR_STAKE" not in env_of(m)
    assert env_of(m)["QS_NETUID"] == "${QS_TESTNET_NETUID:-803}"
