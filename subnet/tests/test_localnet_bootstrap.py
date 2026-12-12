"""scripts/localnet_bootstrap.py: the sudo call (Alice, the local chain's public dev key) is
refused anywhere but a local chain. No chain needed: the client is faked."""

import importlib.util
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "localnet_bootstrap.py"


@pytest.fixture(scope="module")
def boot():
    spec = importlib.util.spec_from_file_location("localnet_bootstrap", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod  # its dataclasses resolve annotations through sys.modules
    spec.loader.exec_module(mod)
    return mod


@pytest.mark.parametrize("network,local", [
    ("ws://chain:9944", True),
    ("ws://127.0.0.1:9944", True),
    ("ws://127.0.0.1:9945", True),
    ("ws://localhost:9944", True),
    ("ws://localhost", True),
    ("ws://chain:9945", False),
    ("wss://chain:9944", False),
    ("ws://127.0.0.1.attacker.example:9944", False),
    ("ws://localhost.attacker.example", False),
    ("wss://test.finney.opentensor.ai:443", False),
    ("finney", False),
    ("test", False),
    ("", False),
])
def test_is_local_network(boot, network, local):
    assert boot.is_local_network(network) is local


class FakeResult:
    success = True
    message = ""


class FakeClient:
    def __init__(self):
        self.submitted = []
        self.executed = []

    async def read(self, what, netuid):
        return {"activity_cutoff_factor": 13889, "activity_cutoff": 138, "tempo": 10}

    async def compose(self, call):
        return call

    async def submit_call(self, call, wallet, shielded=False):
        self.submitted.append(call)
        return FakeResult()

    async def execute(self, intent, wallet):
        self.executed.append(intent)
        return FakeResult()


@pytest.mark.parametrize("network", ["wss://test.finney.opentensor.ai:443", "ws://10.0.0.5:9944"])
async def test_sudo_is_refused_off_a_local_chain(boot, network, capsys):
    client = FakeClient()
    await boot._raise_activity_cutoff(client, 2, object(), object(), network)
    assert client.submitted == []  # no sudo extrinsic was ever submitted
    assert "refused" in capsys.readouterr().err


async def test_sudo_runs_on_the_local_chain(boot):
    client = FakeClient()
    await boot._raise_activity_cutoff(client, 2, object(), object(), "ws://chain:9944")
    assert len(client.submitted) == 1  # sudo AdminFreezeWindow=0
