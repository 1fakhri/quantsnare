"""Timelock (drand quicknet) sealing of miner verdict vectors.

Nobody, including the validator, can open a sealed verdict before its reveal round is published.
"""

from __future__ import annotations

import asyncio
import struct
import time
from collections.abc import Callable

from bittensor import timelock

from .protocol import MAX_VERDICT_BYTES
from .untrusted import brief

# Cap on one beacon fetch inside decrypt (the SDK default grace is 30 s).
_FETCH_TIMEOUT_S = 6.0
MAX_ROUND = 2**32  # published in the year 2431; rounds far past that have no datetime
_GCM_TAG, _GCM_NONCE = 16, 12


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


def _check_envelope(ct: bytes) -> None:
    """SealError unless `ct` is laid out exactly as the SDK seals a payload of at most
    MAX_VERDICT_BYTES. The native code trusts some of these lengths: it panics when V is not 32
    bytes, and a panic is not an Exception.

        compact length | U (96) | 32, V | 32, W | n, body | 8, "AES_GCM_" | reveal round (u64)
        body = len, ciphertext + tag | 12, nonce                     (lengths are u64, all LE)
    """
    try:
        mode = ct[0] & 3
        prefix = 1 << mode  # 1, 2 or 4 bytes (3 is the big-integer mode: never this small)
        length = int.from_bytes(ct[:prefix], "little") >> 2
        inner = ct[prefix:-8]
        v, w, n = (struct.unpack_from("<Q", inner, at)[0] for at in (96, 136, 176))
        sealed = struct.unpack_from("<Q", inner, 184)[0]
        nonce, suite = (struct.unpack_from("<Q", inner, at)[0] for at in (192 + sealed, 184 + n))
        ok = (mode != 3 and length == len(inner) == 184 + n + 16 and (v, w) == (32, 32)
              and _GCM_TAG <= sealed <= MAX_VERDICT_BYTES + _GCM_TAG
              and n == 8 + sealed + 8 + nonce and nonce == _GCM_NONCE and suite == 8)
    except (IndexError, OverflowError, struct.error):
        ok = False
    if not ok:
        raise SealError("not laid out like a sealed verdict")


def open_sealed(sealed_hex: str) -> bytes:
    """Decrypt once the reveal round exists. Raises NotYetRevealed early, SealError if malformed."""
    try:
        sealed = timelock.Timelocked.parse(sealed_hex)
        _check_envelope(sealed.ciphertext)
    except timelock.TimelockError as exc:
        raise SealError(str(exc)) from exc
    if not 0 < sealed.reveal_round < MAX_ROUND:
        raise SealError("no such reveal round")
    try:
        return timelock.decrypt(sealed, timeout=_FETCH_TIMEOUT_S)
    except timelock.TimelockNotReady as exc:
        raise NotYetRevealed(str(exc)) from exc
    except timelock.TimelockError as exc:  # beacon lag or unreachable after the reveal time
        raise NotYetRevealed(str(exc)) from exc
    except (KeyboardInterrupt, SystemExit):
        raise
    except BaseException as exc:  # a Rust panic derives from BaseException
        raise SealError(f"native decryption failed ({brief(exc)})") from None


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
