"""The validator dials only public miner axons (SSRF, security review of 65ba8a6), plus an explicit
QS_AXON_ALLOW list for our own demo miners. A private local chain keeps allowing private axons."""

import pytest

from quantsnare.axon_policy import AxonPolicy, parse_allow
from quantsnare.config import Settings

PRIVATE = [
    "127.0.0.1", "127.8.9.10", "10.0.0.5", "10.255.255.255", "172.16.0.1", "172.31.255.254",
    "192.168.1.20", "169.254.169.254", "100.64.0.1", "0.0.0.0", "::1", "::ffff:127.0.0.1",
    "::ffff:10.1.2.3", "::ffff:169.254.169.254", "fc00::1", "fd12:3456::1", "fe80::1",
    "224.0.0.1", "239.255.255.250", "ff02::1", "255.255.255.255", "240.0.0.1", "::",
]
NOT_AN_IP = ["", "localhost", "chain", "999.1.1.1", "1.2.3", "http://1.2.3.4", "1.2.3.4:80", None]


def test_testnet_policy_rejects_every_non_public_address():
    policy = AxonPolicy(allow_private=False)
    for ip in PRIVATE:
        assert not policy.allows(ip, 8091), ip


@pytest.mark.parametrize("ip", NOT_AN_IP)
def test_unparseable_addresses_are_rejected_everywhere(ip):
    assert not AxonPolicy(allow_private=False).allows(ip, 8091)
    assert not AxonPolicy(allow_private=True).allows(ip, 8091)


@pytest.mark.parametrize("ip", ["8.8.8.8", "65.109.241.213", "2606:4700:4700::1111",
                                "::ffff:8.8.8.8"])
def test_public_addresses_are_accepted(ip):
    assert AxonPolicy(allow_private=False).allows(ip, 8091)


@pytest.mark.parametrize("port", [0, -1, 65536, None])
def test_bad_ports_are_rejected(port):
    assert not AxonPolicy(allow_private=True).allows("8.8.8.8", port)


def test_allowlist_admits_exact_ip_and_port_range_only():
    policy = AxonPolicy(allow_private=False, allow=parse_allow("172.29.16.10:8091-8099"))
    assert policy.allows("172.29.16.10", 8091)
    assert policy.allows("172.29.16.10", 8099)
    assert not policy.allows("172.29.16.10", 8100)
    assert not policy.allows("172.29.16.10", 8090)
    assert not policy.allows("172.29.16.11", 8091)
    assert not policy.allows("127.0.0.1", 8091)


def test_allowlist_single_ports_and_several_entries():
    rules = parse_allow(" 10.0.0.1:8091 , 10.0.0.2:9000-9001,[fd00::7]:8091 ")
    policy = AxonPolicy(allow_private=False, allow=rules)
    assert policy.allows("10.0.0.1", 8091) and not policy.allows("10.0.0.1", 8092)
    assert policy.allows("10.0.0.2", 9001) and not policy.allows("10.0.0.2", 9002)
    assert policy.allows("fd00::7", 8091)
    assert parse_allow("") == [] and parse_allow(None) == []


@pytest.mark.parametrize("spec", ["172.29.16.10", "172.29.16.0/24:8091", "host:8091",
                                  "1.2.3.4:9-8", "1.2.3.4:0", "1.2.3.4:70000", "1.2.3.4:a-b"])
def test_bad_allowlist_entries_are_refused(spec):
    with pytest.raises(ValueError):
        parse_allow(spec)


def test_local_chain_accepts_docker_network_miners_with_the_explicit_flag():
    policy = AxonPolicy.for_settings(Settings(network="ws://chain:9944", allow_private_axons=True))
    assert policy.allows("172.19.0.5", 8091)
    assert policy.allows("10.0.0.1", 8091)
    assert not policy.allows("0.0.0.0", 8091)  # still "no axon"


@pytest.mark.parametrize("network", ["ws://chain:9944", "ws://127.0.0.1:9944", "ws://localhost:9944",
                                     "local"])
def test_a_local_looking_endpoint_alone_never_allows_private_axons(network):
    """L-1: a testnet validator pointed at a local node (or a host called `chain`) stays
    public-only unless QS_ALLOW_PRIVATE_AXONS is set."""
    policy = AxonPolicy.for_settings(Settings(network=network))
    assert not policy.allows("172.19.0.5", 8091)
    assert not policy.allows("127.0.0.1", 8091)
    assert policy.allows("8.8.8.8", 8091)


@pytest.mark.parametrize("network", [
    "test", "finney", "Test", "archive", "wss://test.finney.opentensor.ai:443",
    "wss://entrypoint-finney.opentensor.ai:443", "wss://lite.sub.latent.to:443",
    "test.chain.opentensor.ai:443", "chain:9944", "ws://chain.:9944", "ws://chain:9945",
    "wss://chain:9944", "ws://10.0.0.5:9944", "ws://127.0.0.1.attacker.example:9944",
    "ws://user:pw@chain:9944", "ws://localhost.:9944", "",
])
def test_private_axon_flag_is_refused_on_public_networks(network):
    """Re-review: an allowlist of the local endpoints, not a denylist of public ones."""
    with pytest.raises(ValueError, match="QS_ALLOW_PRIVATE_AXONS"):
        Settings(network=network, allow_private_axons=True)


@pytest.mark.parametrize("network", ["ws://chain:9944", "ws://127.0.0.1:9944", "ws://localhost:9945",
                                     "ws://[::1]:9944", "local"])
def test_private_axon_flag_is_accepted_on_the_local_chain(network):
    assert Settings(network=network, allow_private_axons=True).allow_private_axons is True


@pytest.mark.parametrize("value", ["", "  "])
def test_empty_private_axon_flag_is_off_and_starts_on_testnet(monkeypatch, value):
    """Re-review: `.env.example` shipped `QS_ALLOW_PRIVATE_AXONS=`; an empty value is false, so a
    copied .env never crashes validator-testnet."""
    monkeypatch.setenv("QS_NETWORK", "test")
    monkeypatch.setenv("QS_ALLOW_PRIVATE_AXONS", value)
    settings = Settings()
    assert settings.allow_private_axons is False
    assert not AxonPolicy.for_settings(settings).allows("10.0.0.1", 8091)


def test_private_axon_flag_reads_from_the_environment(monkeypatch):
    monkeypatch.setenv("QS_NETWORK", "ws://chain:9944")
    monkeypatch.setenv("QS_ALLOW_PRIVATE_AXONS", "1")
    assert Settings().allow_private_axons is True
    monkeypatch.setenv("QS_NETWORK", "test")
    with pytest.raises(ValueError):
        Settings()


@pytest.mark.parametrize("ip", ["fec0::1", "fec0:1234::5", "2002:808:808::1", "2002:7f00:1::",
                                "2001:0:4136:e378:8000:63bf:3fff:fdd2", "2001::1",
                                "64:ff9b::808:808", "64:ff9b::7f00:1", "64:ff9b:1::a00:5"])
def test_site_local_and_ipv4_embedding_ipv6_are_refused_explicitly(ip):
    """L-2: refused whatever this Python's is_global says (6to4/NAT64 of even a public IPv4)."""
    assert not AxonPolicy(allow_private=False).allows(ip, 8091)


def test_checked_returns_the_normalized_address():
    policy = AxonPolicy(allow_private=False)
    assert str(policy.checked("::ffff:8.8.8.8", 8091)) == "8.8.8.8"
    assert str(policy.checked(" 2606:4700:4700::1111 ", 8091)) == "2606:4700:4700::1111"
    assert policy.checked("127.0.0.1", 8091) is None


@pytest.mark.parametrize("network", ["test", "finney", "wss://test.finney.opentensor.ai:443",
                                     "ws://10.0.0.5:9944"])
def test_public_networks_default_to_global_only_plus_the_allowlist(network):
    policy = AxonPolicy.for_settings(Settings(network=network,
                                              axon_allow="172.29.16.10:8091-8099"))
    assert not policy.allows("172.19.0.5", 8091)
    assert not policy.allows("127.0.0.1", 8091)
    assert policy.allows("172.29.16.10", 8095)
    assert policy.allows("8.8.8.8", 8091)


def test_settings_refuse_a_malformed_allowlist():
    with pytest.raises(ValueError):
        Settings(network="test", axon_allow="172.29.16.0/24")
