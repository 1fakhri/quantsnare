"""What `quantsnare miner` advertises: an outside miner on testnet must publish a public address."""

import logging

import pytest

from quantsnare import cli
from quantsnare.config import Settings


def _settings(network, **kw):
    return Settings(network=network, netuid=803, **kw)


def test_public_network_needs_an_explicit_public_ip(monkeypatch):
    monkeypatch.delenv("QS_PUBLIC_IP", raising=False)
    for network in ("test", "finney", "wss://test.finney.opentensor.ai:443"):
        with pytest.raises(SystemExit, match="QS_PUBLIC_IP"):
            cli.advertised_ip(_settings(network), 8091)


def test_local_chain_still_falls_back_to_the_container_ip(monkeypatch):
    monkeypatch.delenv("QS_PUBLIC_IP", raising=False)
    monkeypatch.setattr(cli, "container_ip", lambda: "172.18.0.5")
    assert cli.advertised_ip(_settings("ws://chain:9944"), 8091) == "172.18.0.5"


def test_public_ip_is_used_without_a_warning(caplog):
    caplog.set_level(logging.WARNING)
    assert cli.advertised_ip(_settings("test", public_ip="8.8.4.4"), 8091) == "8.8.4.4"
    assert not caplog.records


def test_private_ip_on_a_public_network_warns_but_starts(caplog):
    """The operator's own demo miners do this on purpose (QS_AXON_ALLOW on the validator)."""
    assert cli.advertised_ip(_settings("test", public_ip="172.29.16.10"), 8091) == "172.29.16.10"
    assert "not a public address" in caplog.text


async def test_refusal_comes_before_the_wallet_and_the_chain(monkeypatch):
    import bittensor as bt

    def touched(*_a, **_kw):
        raise AssertionError("a refused start opened the wallet")

    monkeypatch.delenv("QS_PUBLIC_IP", raising=False)
    monkeypatch.setattr(bt, "Wallet", touched)
    with pytest.raises(SystemExit, match="QS_PUBLIC_IP"):
        await cli.serve_miners(_settings("test"), [cli.MinerSpec("reference", "miner", 8091)])
