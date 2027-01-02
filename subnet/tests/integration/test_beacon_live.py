"""The real drand relays: one seal -> publish -> fetch -> open. Free, public, no keys.
    pytest -m live tests/integration/test_beacon_live.py"""

import httpx
import pytest
from bittensor import timelock

from quantsnare import beacon, sealing, uplink

pytestmark = pytest.mark.live


async def test_seal_then_open_through_the_real_relays():
    await beacon.Beacon().check()
    reveal = timelock.current_round() + 2
    sealed = sealing.seal(b"payload", reveal)
    signature = await beacon.Beacon().signature(reveal)
    assert signature is not None and sealing.open_sealed(sealed, signature) == b"payload"
    up = [r for r in beacon.RELAYS if await beacon.Beacon((r,)).signature(reveal) == signature]
    print("relays that answer now:", up)
    assert up


async def test_the_uplink_check_gets_an_answer():
    up = [httpx.URL(h).host for h in uplink.HOSTS if await uplink.Uplink((h,)).check()]
    print("uplink hosts that answer now:", up)
    assert len(up) >= 2
    assert (await uplink.Uplink().look(provider=True)).provider  # OpenRouter's own check
