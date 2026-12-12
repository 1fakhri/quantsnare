/**
 * Copy for /judge: the commands a judge runs, the buyer API's documented contract, and the signature
 * verification snippets. The TS snippet is executed as-is in lib/judgeDocs.test.ts against the list
 * the Python SDK signed; API_ERRORS is checked against the route's codes.
 */
import {
  ALLOWED_SKEW_S,
  API_LIMITS,
  API_PATH,
  DEMO_HOTKEY_SS58,
  DEMO_HOTKEY_URI,
  MAX_AGE_S,
  apiBody,
  type ApiBody,
} from "./buyerApi";
import { VerdictPayloadSchema } from "./schema";

export const SITE_URL = "https://quantsnare.vercel.app";
export const DEFAULT_MODEL = "qwen/qwen3.8-27b";

/** Step 3, the primary action: recompute round N's plan sha256 from the public document. Runs today. */
export function hashCheckCommand(blobBase: string, roundId: number): string {
  return [
    `curl -s ${blobBase}/rounds/${roundId}.json | python3 -c '`,
    `import sys, json, hashlib`,
    `d = json.load(sys.stdin)`,
    `plan = json.dumps(d["plan"], sort_keys=True, separators=(",", ":"))`,
    `h = hashlib.sha256(plan.encode()).hexdigest()`,
    `print(h); print("MATCH" if h == d["plan_hash"] else "MISMATCH")'`,
  ].join("\n");
}

/** Step 4: fetch the caller script and run it with the demo hotkey (uv installs its pinned deps). */
export function callApiCommand(validatorSs58: string): string {
  return `curl -fsSO ${SITE_URL}/call_api.py\nuv run call_api.py --receiver ${validatorSs58}`;
}

export const REQUEST_HEADERS: { name: string; value: string }[] = [
  { name: "X-Bittensor-Version", value: "1" },
  { name: "X-Bittensor-Hotkey", value: "your hotkey ss58 (a registered hotkey, or the demo hotkey)" },
  { name: "X-Bittensor-Receiver", value: "the validator hotkey ss58 (validator_ss58 of the signed list)" },
  { name: "X-Bittensor-Nonce", value: `time in ns; at most ${MAX_AGE_S} s old, ${ALLOWED_SKEW_S} s ahead, used once` },
  { name: "X-Bittensor-Signature", value: "0x + sr25519 signature over the btauth/1 payload" },
];

/** The btauth/1 payload a caller signs (newline-joined UTF-8), as the SDK builds it. */
export const SIGNED_PAYLOAD_LINES = [
  "btauth/1",
  "sr25519",
  "GET",
  `${API_PATH}?model=${DEFAULT_MODEL}`,
  "sha256(body) hex (the empty body's)",
  "nonce",
  "your hotkey ss58",
  "validator hotkey ss58",
];

export const API_ERRORS: { status: number; code: string; when: string }[] = [
  { status: 400, code: "missing_model", when: "No ?model= parameter." },
  { status: 401, code: "unauthorized", when: "Unsigned, bad signature, wrong receiver, older than 30 s, or a replayed nonce." },
  { status: 403, code: "not_registered", when: "Valid signature from a hotkey that is neither registered on the subnet nor the demo hotkey." },
  { status: 404, code: "unknown_model", when: "?model= isn't the signed list's model; the body lists the served model." },
  { status: 413, code: "body_not_allowed", when: "Any request body (content-length > 0, over 4 KB included). Checked first." },
  {
    status: 429,
    code: "rate_limited",
    when: `Over ${API_LIMITS.perHotkeyIp.points} per ${API_LIMITS.perHotkeyIp.duration / 60} min per (hotkey, IP), or ${API_LIMITS.perIp.points} per ${API_LIMITS.perIp.duration / 60} min per IP. Charged before the signature is checked; see Retry-After.`,
  },
  { status: 503, code: "no_revealed_round", when: "No round has been revealed yet, or the signed list is missing or unreadable." },
  { status: 503, code: "feed_unavailable", when: "The public round store can't be reached." },
];

/** The 200 body for a stored verdicts/latest.json envelope (the docs' example uses the live one). */
export function apiExampleBody(envelope: { payload_json: string; signature_hex: string; validator_ss58: string }): ApiBody {
  return apiBody({
    payloadJson: envelope.payload_json,
    signatureHex: envelope.signature_hex,
    validatorSs58: envelope.validator_ss58,
    payload: VerdictPayloadSchema.parse(JSON.parse(envelope.payload_json)),
  });
}

export const TS_VERIFY_SNIPPET = `// npm i @polkadot/util-crypto
import { cryptoWaitReady, decodeAddress, sr25519Verify } from "@polkadot/util-crypto";

// true only if \`validatorSs58\` (the hotkey you trust, from the chain or /judge)
// signed exactly these payload_json bytes. Never re-serialize payload_json.
export async function verifyVerdicts(body, validatorSs58) {
  if (body.validator_ss58 !== validatorSs58) return false;
  await cryptoWaitReady();
  return sr25519Verify(
    new TextEncoder().encode(body.payload_json),
    "0x" + body.signature_hex,
    decodeAddress(validatorSs58),
  );
}
`;

export const PY_VERIFY_SNIPPET = `# pip install bittensor==11.3.8
from bittensor.sp_core import Keypair

def verify_verdicts(body: dict, validator_ss58: str) -> bool:
    """True only if validator_ss58 signed exactly these payload_json bytes."""
    if body["validator_ss58"] != validator_ss58:
        return False
    return Keypair(ss58_address=validator_ss58).verify(
        body["payload_json"].encode("utf-8"), bytes.fromhex(body["signature_hex"])
    )
`;

export const DEMO = { uri: DEMO_HOTKEY_URI, ss58: DEMO_HOTKEY_SS58 };
