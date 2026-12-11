"""Timelock (drand quicknet) sealing of miner verdict vectors.

Nobody, including the validator, can open a sealed verdict before its reveal round is published.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable

from bittensor import timelock

# Cap on one beacon fetch inside decrypt (the SDK default grace is 30 s).
_FETCH_TIMEOUT_S = 6.0


class SealError(ValueError):
    """The ciphertext is malformed; retrying will never help."""


class NotYetRevealed(Exception):
    """The reveal round is not published (or the beacon is unreachable) yet."""


def seal(verdicts_bytes: bytes, reveal_round: int) -> str:
    """Timelock-encrypt to `reveal_round`; returns the portable ciphertext as hex.

    `timelock.encrypt` returns a `Timelocked` object (not bytes/str); `.hex()` is its envelope.
    It refuses rounds that are already published.
    """
    return timelock.encrypt(verdicts_bytes, reveal_round=reveal_round).hex()


def reveal_round_after(seconds: float) -> int:
    """First drand round published at least `seconds` from now."""
    return timelock.round_at(time.time() + seconds)


def open_sealed(sealed_hex: str) -> bytes:
    """Decrypt once the reveal round exists. Raises NotYetRevealed early, SealError if malformed."""
    try:
        sealed = timelock.Timelocked.parse(sealed_hex)
    except timelock.TimelockError as exc:
        raise SealError(str(exc)) from exc
    try:
        return timelock.decrypt(sealed, timeout=_FETCH_TIMEOUT_S)
    except timelock.TimelockNotReady as exc:
        raise NotYetRevealed(str(exc)) from exc
    except timelock.TimelockError as exc:  # beacon lag or unreachable after the reveal time
        raise NotYetRevealed(str(exc)) from exc


async def open_when_ready(
    sealed_hex: str,
    deadline_s: float,
    *,
    poll_s: float = 3.0,
    opener: Callable[[str], bytes] = open_sealed,
) -> bytes:
    """Poll until the payload opens; raise NotYetRevealed after `deadline_s`. Never partial."""
    end = time.monotonic() + deadline_s
    while True:
        try:
            return await asyncio.to_thread(opener, sealed_hex)
        except NotYetRevealed:
            remaining = end - time.monotonic()
            if remaining <= 0:
                raise
            await asyncio.sleep(min(poll_s, remaining))
