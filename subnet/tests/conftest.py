"""Shared fixtures."""

import httpx
import pytest

QUICKNET_INFO = (
    "https://api.drand.sh/52db9ba70e0cc0f6eaf7803dd07447a1f5477735fd3f661792ba94600c84e971/info"
)


@pytest.fixture(scope="session")
def drand():
    """Skips (loudly) when the drand quicknet is unreachable; never passes silently."""
    try:
        httpx.get(QUICKNET_INFO, timeout=10).raise_for_status()
    except httpx.HTTPError as exc:  # network down, DNS, 5xx
        pytest.skip(f"drand quicknet unreachable ({type(exc).__name__}); cannot test decrypt")
