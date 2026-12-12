# /// script
# requires-python = ">=3.12"
# dependencies = ["bittensor==11.3.8", "httpx>=0.27"]
# ///
"""Call Quantsnare's signed buyer API and check the validator's signature locally.

    uv run call_api.py --receiver <validator ss58>                 # the public demo hotkey
    uv run call_api.py --receiver <ss58> --wallet W --hotkey H     # your registered hotkey

1. Signs GET /api/v1/verdicts?model=... with btauth/1 (bittensor.http_auth.sign), bound to the
   validator hotkey you pass as --receiver (take it from the chain or quantsnare.vercel.app/judge).
2. Verifies signature_hex over the exact payload_json bytes with that same hotkey.
3. Prints the verdicts and the OpenRouter ignore list (recomputed from the signed statuses: the
   response's `ignore` field is a convenience and is not itself signed).

The demo hotkey is the public dev URI //QuantsnareJudgeDemo: anyone may use it, it is rate-limited
per IP, and the data is public and read-only. Exit status: 0 verified, 1 otherwise.
"""

from __future__ import annotations

import argparse
import json
import sys
from urllib.parse import quote

import httpx
from bittensor import http_auth
from bittensor.sp_core import Keypair

DEMO_URI = "//QuantsnareJudgeDemo"


def signer(args: argparse.Namespace):
    if args.wallet:
        import bittensor as bt

        return bt.Wallet(name=args.wallet, hotkey=args.hotkey or "default")
    return Keypair.create_from_uri(DEMO_URI)


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--receiver", required=True, help="the validator hotkey ss58 you trust")
    p.add_argument("--url", default="https://quantsnare.vercel.app")
    p.add_argument("--model", default="qwen/qwen3.8-27b")
    p.add_argument("--wallet", help="sign with this wallet's hotkey instead of the demo hotkey")
    p.add_argument("--hotkey", help="hotkey name within --wallet (default: default)")
    args = p.parse_args()

    path = f"/api/v1/verdicts?model={quote(args.model, safe='/')}"
    who = signer(args)
    headers = http_auth.sign(who, method="GET", path=path, receiver_ss58=args.receiver)
    print(f"caller     {headers[http_auth.HEADER_HOTKEY]}"
          f"{'  (public demo hotkey)' if not args.wallet else ''}")
    print(f"GET        {args.url.rstrip('/')}{path}")
    resp = httpx.get(args.url.rstrip("/") + path, headers=headers, timeout=20.0)
    print(f"HTTP       {resp.status_code}")
    if resp.status_code != 200:
        print(resp.text)
        return 1

    body = resp.json()
    if body.get("validator_ss58") != args.receiver:
        print(f"REFUSED: the list is signed off by {body.get('validator_ss58')}, not {args.receiver}")
        return 1
    ok = Keypair(ss58_address=args.receiver).verify(
        body["payload_json"].encode("utf-8"), bytes.fromhex(body["signature_hex"]))
    print(f"signature  {'VALID' if ok else 'INVALID'} (sr25519 over payload_json, "
          f"validator {args.receiver})")
    if not ok:
        return 1

    payload = json.loads(body["payload_json"])  # only the signed bytes are trusted
    print(f"round      {payload['round_id']} · {payload['model']} · generated {payload['generated_at']}")
    for v in payload["verdicts"]:
        print(f"  {v['provider_slug']:<28} P(degraded) {v['p']:<7} {v['status']}")
    ignore = sorted({v["provider_slug"] for v in payload["verdicts"] if v["status"] == "flagged"})
    if ignore != body.get("ignore"):
        print(f"note: the response's unsigned ignore field {body.get('ignore')} differs; using "
              "the signed statuses")
    print("ignore     " + json.dumps({"provider": {"ignore": ignore}}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
