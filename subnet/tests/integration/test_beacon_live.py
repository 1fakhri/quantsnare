"""The real drand relays: one seal -> publish -> fetch -> open. Free, public, no keys.
    pytest -m live tests/integration/test_beacon_live.py"""

import pytest
from bittensor import timelock

from quantsnare import beacon, sealing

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
