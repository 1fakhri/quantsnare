"""Timelock sealing. Real seal/open tests need the drand quicknet; they skip (loudly) without it."""

import json
import struct
import subprocess
import sys
from pathlib import Path

import pytest
from bittensor import timelock

from quantsnare import sealing
from quantsnare.sealing import NotYetRevealed
from tests.sealed_sample import SEALED, SIGNATURE


def test_seal_returns_hex_str():
    sealed = sealing.seal(b"abc", timelock.current_round() + 100)
    assert isinstance(sealed, str)
    bytes.fromhex(sealed)


async def test_seal_open_after_reveal(drand):
    # timelock.encrypt refuses rounds already published, so seal to the next round and wait for it.
    payload = b'{"ep-01":0.91,"ep-02":0.05}'
    sealed = sealing.seal(payload, timelock.current_round() + 1)
    assert await sealing.open_when_ready(sealed, deadline_s=30, poll_s=1.0) == payload


def test_open_before_reveal_raises():
    sealed = sealing.seal(b"secret", timelock.current_round() + 100)
    with pytest.raises(NotYetRevealed):
        sealing.open_sealed(sealed)


def test_malformed_ciphertext_is_not_retryable():
    with pytest.raises(sealing.SealError):
        sealing.open_sealed("zz-not-hex")


def test_reveal_round_after_is_in_future():
    now = timelock.current_round()
    assert sealing.reveal_round_after(60) >= now + 19
    assert sealing.reveal_round_after(0) >= now


async def test_open_when_ready_never_partial():
    payload = b"full payload"
    calls = []

    def opener(_hex):
        calls.append(1)
        if len(calls) < 3:
            raise NotYetRevealed("not yet")
        return payload

    out = await sealing.open_when_ready("00", deadline_s=5, poll_s=0.01, opener=opener)
    assert out == payload
    assert len(calls) == 3


async def test_open_when_ready_raises_at_deadline():
    def opener(_hex):
        raise NotYetRevealed("never")

    with pytest.raises(NotYetRevealed):
        await sealing.open_when_ready("00", deadline_s=0.05, poll_s=0.01, opener=opener)


# ---- hostile ciphertexts, through the real native code (offline: a recorded drand signature) ------

@pytest.fixture
def native(monkeypatch):
    """timelock.decrypt with the recorded signature instead of a beacon fetch, and no retries."""
    core = timelock._core
    monkeypatch.setattr(core, "decrypt",
                        lambda ct, _no_errors: core.decrypt_with_signature(ct, SIGNATURE))
    monkeypatch.setattr(sealing, "_FETCH_TIMEOUT_S", 0)
    return core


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


def test_the_sample_opens(native):
    assert envelope().hex() == SEALED
    assert json.loads(sealing.open_sealed(SEALED))["p"]["ep-20"] == 0.123


@pytest.mark.parametrize("n", [0, 1, 31, 33, 64, 5000])
def test_a_wrong_header_length_never_reaches_the_native_code(native, n):
    """It panics on these, and a panic is not an Exception."""
    bad = envelope(v=b"x" * n)
    with pytest.raises(BaseException) as err:
        native.decrypt_with_signature(bad, SIGNATURE)
    assert not isinstance(err.value, Exception)  # if this fails, the SDK fixed it
    with pytest.raises(sealing.SealError):
        sealing.open_sealed(bad.hex())


@pytest.mark.parametrize("bad", [
    envelope(w=b""), envelope(body=b""), envelope(body=b"x" * 32_000),
    envelope(trailer=struct.pack("<Q", 2**64 - 1)), envelope(trailer=struct.pack("<Q", 2**54)),
    envelope(trailer=bytes(8)), bytes.fromhex(SEALED)[:-16] + b"AES_GCM_" * 2,
    b"AES_GCM_" + bytes(8),
], ids=["w", "no-body", "oversized", "round-overflow", "round-no-date", "round-0",
        "round-garbage", "trailer-only"])
def test_malformed_envelopes_are_final(native, bad):
    with pytest.raises(sealing.SealError):
        sealing.open_sealed(bad.hex())


def test_a_native_panic_is_a_seal_error(native, monkeypatch):
    class Panic(BaseException):
        pass

    def panic(*_a):
        raise Panic("boom")

    monkeypatch.setattr(native, "decrypt", panic)
    with pytest.raises(sealing.SealError):
        sealing.open_sealed(SEALED)


FUZZ = """
import random, struct, sys
from bittensor import timelock
from quantsnare import sealing
from tests.sealed_sample import SEALED, SIGNATURE
core = timelock._core
core.decrypt = lambda ct, _n: core.decrypt_with_signature(ct, SIGNATURE)
sealing._FETCH_TIMEOUT_S = 0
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
        sealing.open_sealed(case.hex())
        opened += 1
    except (sealing.SealError, sealing.NotYetRevealed):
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
