"""Timelock (drand quicknet) sealing of miner verdict vectors.

Nobody, including the validator, can open a sealed verdict before its reveal round is published: it
takes that round's beacon signature (beacon.py).
"""

from __future__ import annotations

import struct
import time

import bittensor_core
from bittensor import timelock

from .beacon import Signature
from .protocol import MAX_VERDICT_BYTES
from .untrusted import brief

_GCM_TAG, _GCM_NONCE = 16, 12


class SealError(ValueError):
    """The ciphertext is malformed, or sealed to another round."""


def seal(verdicts_bytes: bytes, reveal_round: int) -> str:
    """Timelock-encrypt to `reveal_round`; returns the portable ciphertext as hex.

    `timelock.encrypt` returns a `Timelocked` object (not bytes/str); `.hex()` is its envelope.
    It refuses rounds that are already published.
    """
    return timelock.encrypt(verdicts_bytes, reveal_round=reveal_round).hex()


def reveal_round_after(seconds: float, *, now: float | None = None) -> int:
    """First drand round published at least `seconds` from now."""
    return timelock.round_at((time.time() if now is None else now) + seconds)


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


def open_sealed(sealed_hex: str, signature: Signature) -> bytes:
    """Decrypt a verdict sealed to `signature.round`. `signature` is known to be right, so every
    failure is the ciphertext's: SealError."""
    try:
        sealed = timelock.Timelocked.parse(sealed_hex)
    except timelock.TimelockError as exc:
        raise SealError(str(exc)) from exc
    _check_envelope(sealed.ciphertext)
    if sealed.reveal_round != signature.round:
        raise SealError(f"sealed to round {sealed.reveal_round}, not {signature.round}")
    try:
        return bittensor_core.decrypt_with_signature(sealed.ciphertext, signature.hex)
    except (KeyboardInterrupt, SystemExit):
        raise
    except BaseException as exc:  # a Rust panic derives from BaseException
        raise SealError(f"does not decrypt ({brief(exc)})") from None
