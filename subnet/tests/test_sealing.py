"""Timelock sealing, offline: opening uses a recorded drand signature (sealed_sample.py)."""

import json
import struct
import subprocess
import sys
from pathlib import Path

import pytest
from bittensor import timelock

from quantsnare import sealing
from quantsnare.beacon import Signature
from tests.sealed_sample import ROUND, SEALED, SIGNATURE


def test_seal_returns_hex_str():
    sealed = sealing.seal(b"abc", timelock.current_round() + 100)
    assert isinstance(sealed, str)
    bytes.fromhex(sealed)


def test_malformed_ciphertext_is_a_seal_error():
    with pytest.raises(sealing.SealError):
        sealing.open_sealed("zz-not-hex", GOOD)


def test_reveal_round_after_is_in_future():
    now = timelock.current_round()
    assert sealing.reveal_round_after(60) >= now + 19
    assert sealing.reveal_round_after(0) >= now


# ---- hostile ciphertexts, through the real native code -----------------------------------

GOOD = Signature(ROUND, SIGNATURE)
core = sealing.bittensor_core


def envelope(*, v=None, w=None, body=None, trailer=None) -> bytes:
    """SAMPLE with its parts replaced and every length field consistent."""
    raw = bytes.fromhex(SEALED)
    inner = raw[2:-8]
    parts = [v if v is not None else inner[104:136], w if w is not None else inner[144:176],
             body if body is not None else inner[184:-16]]
    inner = (inner[:96] + b"".join(struct.pack("<Q", len(p)) + p for p in parts) + inner[-16:])
    prefix = struct.pack("<I", len(inner) << 2 | 2) if len(inner) >= 2**14 else struct.pack(
        "<H", len(inner) << 2 | 1)
    return prefix + inner + (raw[-8:] if trailer is None else trailer)


def test_the_sample_opens():
    assert envelope().hex() == SEALED
    assert json.loads(sealing.open_sealed(SEALED, GOOD))["p"]["ep-20"] == 0.123


@pytest.mark.parametrize("n", [0, 1, 31, 33, 64, 5000])
def test_a_wrong_header_length_never_reaches_the_native_code(n):
    """It panics on these, and a panic is not an Exception."""
    bad = envelope(v=b"x" * n)
    with pytest.raises(BaseException) as err:
        core.decrypt_with_signature(bad, SIGNATURE)
    assert not isinstance(err.value, Exception)  # if this fails, the SDK fixed it
    with pytest.raises(sealing.SealError):
        sealing.open_sealed(bad.hex(), GOOD)


@pytest.mark.parametrize("bad", [
    envelope(w=b""), envelope(body=b""), envelope(body=b"x" * 32_000),
    envelope(trailer=struct.pack("<Q", 2**64 - 1)), envelope(trailer=struct.pack("<Q", 2**54)),
    envelope(trailer=bytes(8)), bytes.fromhex(SEALED)[:-16] + b"AES_GCM_" * 2,
    b"AES_GCM_" + bytes(8),
], ids=["w", "no-body", "oversized", "round-overflow", "round-no-date", "round-0",
        "round-garbage", "trailer-only"])
def test_malformed_envelopes_are_final(bad):
    with pytest.raises(sealing.SealError):
        sealing.open_sealed(bad.hex(), GOOD)


def test_a_native_panic_is_a_seal_error(monkeypatch):
    class Panic(BaseException):
        pass

    def panic(*_a):
        raise Panic("boom")

    monkeypatch.setattr(core, "decrypt_with_signature", panic)
    with pytest.raises(sealing.SealError):
        sealing.open_sealed(SEALED, GOOD)


FUZZ = """
import random, struct, sys
from quantsnare import sealing
from quantsnare.beacon import Signature
from tests.sealed_sample import ROUND, SEALED, SIGNATURE
good = Signature(ROUND, SIGNATURE)
raw, rnd, n, opened = bytes.fromhex(SEALED), random.Random(1), 0, 0
def cases(total):
    for cut in range(len(raw)):
        yield raw[:cut]
        yield raw[:cut] + raw[-16:]
    for off in range(len(raw) - 7):
        for x in (0, 1, 2**31, 2**40, 2**63, 2**64 - 1):
            yield raw[:off] + struct.pack("<Q", x) + raw[off + 8:]
    for _ in range(total):
        m = bytearray(raw)
        for _ in range(rnd.choice((1, 1, 2, 8))):
            m[rnd.randrange(len(m))] = rnd.randrange(256)
        yield bytes(m)
        yield rnd.randbytes(rnd.choice((0, 4, 300, 32000))) + raw[-16:]
for case in cases(int(sys.argv[1])):
    n += 1
    try:
        sealing.open_sealed(case.hex(), good)
        opened += 1
    except sealing.SealError:
        pass
import resource
print(n, opened, resource.getrusage(resource.RUSAGE_SELF).ru_maxrss // 1024)
"""


def test_fuzzed_verdicts_never_abort_or_hang():
    run = subprocess.run([sys.executable, "-c", FUZZ, "500"], capture_output=True, text=True,
                         check=False, timeout=120, cwd=Path(__file__).resolve().parents[1])
    assert run.returncode == 0, run.stderr[-2000:]
    assert "panicked" not in run.stderr
    assert int(run.stdout.split()[0]) > 4000
