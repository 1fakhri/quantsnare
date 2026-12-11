"""Timelock sealing. Real seal/open tests need the drand quicknet; they skip (loudly) without it."""

import httpx
import pytest
from bittensor import timelock

from quantsnare import sealing
from quantsnare.sealing import NotYetRevealed

QUICKNET_INFO = (
    "https://api.drand.sh/52db9ba70e0cc0f6eaf7803dd07447a1f5477735fd3f661792ba94600c84e971/info"
)


@pytest.fixture(scope="module")
def drand():
    try:
        httpx.get(QUICKNET_INFO, timeout=10).raise_for_status()
    except httpx.HTTPError as exc:  # network down, DNS, 5xx: never pass silently
        pytest.skip(f"drand quicknet unreachable ({type(exc).__name__}); cannot test decrypt")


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
