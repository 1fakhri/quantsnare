"""The drand quicknet beacon, fetched from several public relays.

A sealed verdict opens with the signature the beacon publishes for its reveal round. The SDK can fetch
it, but only from one operator's hosts. This asks each relay in turn and trusts none of them: a reply
counts only if its signature opens a canary sealed here to the same round. The native code has
quicknet's public key built in, so that proves the chain, the round and the signature at once. A false
reply is skipped like a dead relay, and a signature that passed is right: a verdict that still
doesn't open with it is the miner's fault.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

import bittensor_core
import httpx
from bittensor import timelock

from .untrusted import NO_COMPRESSION, brief, no_cookies, read_body

log = logging.getLogger("quantsnare.beacon")

CHAIN_HASH = "52db9ba70e0cc0f6eaf7803dd07447a1f5477735fd3f661792ba94600c84e971"  # quicknet
# In this order. Two operators besides drand.sh, so one of them being down or blocked is not enough.
RELAYS = (
    "https://drand.cloudflare.com",
    "https://api.drand.sh",
    "https://api2.drand.sh",
    "https://api3.drand.sh",
    "https://api.drand.secureweb3.com:6875",
)
RELAY_TIMEOUT_S = 4.0  # for one whole request
MAX_REPLY_BYTES = 4096  # a reply is about 200 bytes
PUBLISH_LAG_S = 1.0
CHECK_ROUNDS_BACK = 10  # check() asks for the round of 30 s ago: every relay has it by then


class BeaconUnreachable(Exception):
    """No relay returned a valid signature."""


@dataclass(frozen=True)
class Signature:
    """A beacon signature that was checked against its round (see _opens_a_canary)."""

    round: int
    hex: str


def _opens_a_canary(signature_hex: str, round_: int) -> bool:
    secret = os.urandom(16)
    sealed, _round = bittensor_core.encrypt_at_round(secret, round_)
    try:
        return bittensor_core.decrypt_with_signature(sealed, signature_hex) == secret
    except (KeyboardInterrupt, SystemExit):
        raise
    except BaseException:  # ValueError, or a Rust panic
        return False


class Beacon:
    def __init__(self, relays: tuple[str, ...] = RELAYS, *,
                 transport: httpx.AsyncBaseTransport | None = None,
                 wall: Callable[[], float] = time.time,
                 sleep: Callable[[float], Awaitable[None]] = asyncio.sleep):
        self.relays = relays
        self._transport = transport
        self._wall = wall
        self._sleep = sleep

    async def check(self) -> None:
        """BeaconUnreachable unless a relay returns the signature of a recent round."""
        recent = timelock.current_round(self._wall()) - CHECK_ROUNDS_BACK
        if await self.signature(recent) is None:
            raise BeaconUnreachable("no drand relay returned a recent round")

    async def signature(self, round_: int) -> Signature | None:
        """The signature of `round_`, once it is due, from the first relay with a valid one. One
        try per relay; None when none has it."""
        early = timelock.reveal_time(round_).timestamp() + PUBLISH_LAG_S - self._wall()
        if early > 0:
            await self._sleep(early)
        async with httpx.AsyncClient(transport=self._transport, cookies=no_cookies(),
                                     follow_redirects=False, headers=NO_COMPRESSION,
                                     timeout=RELAY_TIMEOUT_S) as http:
            for relay in self.relays:
                try:
                    async with asyncio.timeout(RELAY_TIMEOUT_S):
                        return await self._ask(http, relay, round_)
                except Exception as exc:
                    log.info("drand relay %s: no signature for round %d (%s)", relay, round_,
                             brief(exc))
        return None

    async def _ask(self, http: httpx.AsyncClient, relay: str, round_: int) -> Signature:
        async with http.stream("GET", f"{relay}/{CHAIN_HASH}/public/{round_}") as resp:
            if resp.status_code != 200:
                raise BeaconUnreachable(f"HTTP {resp.status_code}")
            reply = json.loads(await read_body(resp, MAX_REPLY_BYTES, allow_gzip=True))
        if type(reply["round"]) is not int or reply["round"] != round_:
            raise BeaconUnreachable("reply is for another round")
        signature = reply["signature"]
        if not isinstance(signature, str) or not re.fullmatch(r"[0-9a-f]{96}", signature):
            raise BeaconUnreachable("malformed signature")
        if not await asyncio.to_thread(_opens_a_canary, signature, round_):
            raise BeaconUnreachable("false signature")
        return Signature(round_, signature)
