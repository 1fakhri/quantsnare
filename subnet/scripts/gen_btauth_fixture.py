"""Print the btauth/1 fixture for the TS web verifier (web/lib/fixtures/btauth-sdk.json).

Every signature comes from the real SDK (`bittensor.http_auth.sign`), never by hand:
  docker compose run --rm -T dev uv run python scripts/gen_btauth_fixture.py > ../web/lib/fixtures/btauth-sdk.json
"""
import json

from bittensor import http_auth
from bittensor.sp_core import Keypair
from bittensor.wallets import CRYPTO_SR25519

DEMO_URI = "//QuantsnareJudgeDemo"
RECEIVER = "5DRtzzejJ2YVSa7D4BGjA56WJBSuG2McrRHyMAPJP2chu5Qm"  # the live validator hotkey
NONCE = 1_765_000_000_123_456_789


def case(kp: Keypair, method: str, path: str, body: bytes, receiver: str | None) -> dict:
    headers = http_auth.sign(kp, method=method, path=path, body=body, receiver_ss58=receiver,
                             nonce_ns=NONCE)
    payload = http_auth.build_payload(scheme="sr25519", method=method, path=path, body=body,
                                      nonce_ns=NONCE, sender_ss58=kp.ss58_address,
                                      receiver_ss58=receiver)
    # the SDK itself accepts what it signed (receiver-bound; now = the nonce time)
    http_auth.verify(headers, body, method=method, path=path, self_hotkey_ss58=receiver,
                     expected_crypto_type=CRYPTO_SR25519, max_age=30,
                     nonce_store=http_auth.InMemoryNonceStore(), now_ns=NONCE)
    return {"method": method, "path": path, "body": body.decode(), "headers": headers,
            "payload": payload.decode()}


demo = Keypair.create_from_uri(DEMO_URI)
print(json.dumps({
    "generated_by": "subnet/scripts/gen_btauth_fixture.py (bittensor.http_auth.sign, SDK 11.3.8)",
    "demo_uri": DEMO_URI,
    "demo_ss58": demo.ss58_address,
    "receiver_ss58": RECEIVER,
    "now_ns": str(NONCE),
    "cases": [
        case(demo, "GET", "/api/v1/verdicts?model=qwen/qwen3.8-27b", b"", RECEIVER),
        case(Keypair.create_from_uri("//Alice"), "POST", "/probes", b'{"round_id":7}', RECEIVER),
    ],
}, indent=2))
