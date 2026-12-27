"""Which miner axon addresses the validator may dial (SSRF guard, security review of 65ba8a6).

On a public network anyone can register a hotkey and publish any axon IP, including loopback,
private, link-local (169.254.169.254: cloud metadata) or Docker-internal addresses. The validator
would then send signed HTTP POSTs from the operator's machine into that network. So:

- public networks (`test`, `finney`, any non-local endpoint): only globally routable unicast
  addresses (IPv4-mapped IPv6 is unwrapped first), plus an explicit `QS_AXON_ALLOW` list of exact
  `ip:port` / `ip:lo-hi` pairs for the operator's own demo miners;
- the private local chain (its RPC is loopback-only, so only our own miners register there):
  any parseable address except unspecified (0.0.0.0 / ::), which means "no axon".

Anything that does not parse as an IP address is refused everywhere.
"""

from __future__ import annotations

import ipaddress
from dataclasses import dataclass, field

IP = ipaddress.IPv4Address | ipaddress.IPv6Address


@dataclass(frozen=True)
class AllowRule:
    ip: IP
    lo: int
    hi: int

    def matches(self, ip: IP, port: int) -> bool:
        return ip == self.ip and self.lo <= port <= self.hi


def _ip(value) -> IP | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        ip = ipaddress.ip_address(value.strip())
    except ValueError:
        return None
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return ip


def _port(value) -> int | None:
    if type(value) is not int or not 1 <= value <= 65535:
        return None
    return value


def is_public(ip: IP) -> bool:
    """Globally routable unicast: not private, loopback, link-local, shared (100.64/10),
    reserved, unspecified or multicast."""
    return (ip.is_global and not ip.is_multicast and not ip.is_unspecified
            and not ip.is_reserved and not ip.is_loopback and not ip.is_link_local)


def _parse_port(text: str) -> int:
    if not text.isdigit():
        raise ValueError(f"bad port {text!r}")
    port = int(text)
    if not 1 <= port <= 65535:
        raise ValueError(f"port {port} out of range")
    return port


def parse_allow(spec: str | None) -> list[AllowRule]:
    """`ip:port` or `ip:lo-hi`, comma-separated; IPv6 as `[addr]:port`. Exact IPs only."""
    rules: list[AllowRule] = []
    for raw in (spec or "").split(","):
        entry = raw.strip()
        if not entry:
            continue
        if entry.startswith("["):
            host, sep, ports = entry[1:].partition("]:")
        else:
            host, sep, ports = entry.rpartition(":")
        if not sep or not host:
            raise ValueError(f"QS_AXON_ALLOW entry {entry!r} must be ip:port or ip:lo-hi")
        try:
            ip = ipaddress.ip_address(host)
        except ValueError:
            raise ValueError(f"QS_AXON_ALLOW entry {entry!r}: {host!r} is not an IP address "
                             "(exact addresses only, no names or CIDRs)") from None
        if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
            ip = ip.ipv4_mapped
        lo_s, dash, hi_s = ports.partition("-")
        lo = _parse_port(lo_s)
        hi = _parse_port(hi_s) if dash else lo
        if hi < lo:
            raise ValueError(f"QS_AXON_ALLOW entry {entry!r}: empty port range")
        rules.append(AllowRule(ip, lo, hi))
    return rules


@dataclass(frozen=True)
class AxonPolicy:
    allow_private: bool
    allow: list[AllowRule] = field(default_factory=list)

    @classmethod
    def for_settings(cls, settings) -> AxonPolicy:
        from .store import is_local_network

        return cls(allow_private=is_local_network(settings.network),
                   allow=parse_allow(settings.axon_allow))

    def allows(self, ip_text, port) -> bool:
        ip, p = _ip(ip_text), _port(port)
        if ip is None or p is None or ip.is_unspecified:
            return False
        if any(rule.matches(ip, p) for rule in self.allow):
            return True
        return self.allow_private or is_public(ip)
