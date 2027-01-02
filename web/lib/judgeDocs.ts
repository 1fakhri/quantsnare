/**
 * Copy for /judge: the commands a judge runs, the buyer API's documented contract, and the signature
 * verification snippets. The TS snippet is executed as-is in lib/judgeDocs.test.ts against the list
 * the Python SDK signed; API_ERRORS is checked against the route's codes.
 */
import { REPO_URL } from "./repo";
import { isSs58, shQuote } from "./shell";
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
import { pyFloatRepr } from "./canonical";
import { VerdictPayloadSchema, type VerdictPayload } from "./schema";

export const SITE_URL = "https://quantsnare.vercel.app";
export const DEFAULT_MODEL = "qwen/qwen3.8-27b";

/**
 * Step 3, the primary action: recompute round N's plan sha256 from the public document. Runs today.
 * It reads the site's copy (/data/, app/data/[...path]/route.ts: the stored bytes from the site's
 * cache), never the validator's store origin, which is not published.
 */
export function hashCheckCommand(roundId: number): string {
  return [
    `curl -s ${SITE_URL}/data/rounds/${roundId}.json | python3 -c '`,
    `import sys, json, hashlib`,
    `d = json.load(sys.stdin)`,
    `plan = json.dumps(d["plan"], sort_keys=True, separators=(",", ":"))`,
    `h = hashlib.sha256(plan.encode()).hexdigest()`,
    `print(h); print("MATCH" if h == d["plan_hash"] else "MISMATCH")'`,
  ].join("\n");
}

/**
 * What hashCheckCommand prints, exactly: the recomputed hash, then MATCH (lib/fixtures/
 * hash-check-output.txt is a real run against round 1).
 */
export function hashCheckExpected(planHash: string | null | undefined): string {
  return `${planHash ?? "<the round's plan_hash>"}\nMATCH`;
}

/** Python's urllib.parse.quote(s, safe="/"), for the model in the request path. */
function pyQuote(s: string): string {
  return Array.from(new TextEncoder().encode(s), (b) => {
    const c = String.fromCharCode(b);
    return /[A-Za-z0-9_.\-~/]/.test(c) ? c : `%${b.toString(16).toUpperCase().padStart(2, "0")}`;
  }).join("");
}

/**
 * What callApiCommand prints, exactly, for this signed list (scripts/call_api.py's format;
 * lib/fixtures/call-api-output.txt is a real run against the live list). Before the first reveal
 * the call stops at the 503.
 */
export function callApiExpected(payload: VerdictPayload | null, validatorSs58: string | null): string {
  const model = payload?.model ?? DEFAULT_MODEL;
  const head = [
    `caller     ${DEMO_HOTKEY_SS58}  (public demo hotkey)`,
    `GET        ${SITE_URL}${API_PATH}?model=${pyQuote(model)}`,
  ];
  if (!payload) return [...head, "HTTP       503", '{"error":"no_revealed_round"}'].join("\n");
  const ignore = [...new Set(payload.verdicts.filter((v) => v.status === "flagged").map((v) => v.provider_slug))].sort();
  return [
    ...head,
    "HTTP       200",
    `signature  VALID (sr25519 over payload_json, validator ${validatorSs58 ?? "<validator hotkey>"})`,
    `round      ${payload.round_id} · ${payload.model} · generated ${payload.generated_at}`,
    ...payload.verdicts.map((v) => `  ${v.provider_slug.padEnd(28)} P(degraded) ${pyFloatRepr(v.p).padEnd(7)} ${v.status}`),
    `ignore     {"provider": {"ignore": [${ignore.map((x) => JSON.stringify(x)).join(", ")}]}}`,
  ].join("\n");
}

/** Step 4: fetch the caller script and run it with the demo hotkey (uv installs its pinned deps). */
export function callApiCommand(validatorSs58: string): string | null {
  if (!isSs58(validatorSs58)) return null;
  return `curl -fsSO ${SITE_URL}/call_api.py\nuv run call_api.py --receiver ${shQuote(validatorSs58)}`;
}

/**
 * Step 5: the README's "Run a miner" commands, line for line (lib/shellCommands.test.ts compares
 * them). Only the README's trailing comments are left out: zsh, the macOS default, doesn't take
 * them in pasted lines.
 */
const CLONE = `git clone ${REPO_URL} && cd quantsnare/subnet`;
export const TESTNET_MINER = {
  install: [CLONE, "uv sync", "uv run btcli wallet create -w me -H miner"].join("\n"),
  register: "uv run btcli -n test subnets register --netuid 803 -w me -H miner",
  start: [
    "export QS_NETWORK=test QS_NETUID=803 QS_WALLET_NAME=me QS_HOTKEY=miner",
    "export QS_PUBLIC_IP=203.0.113.7",
    "export QS_PORT=8091",
    "uv run quantsnare miner --kind reference",
  ].join("\n"),
};
export const LOCAL_MINER_COMMAND = [
  CLONE,
  "docker compose run --rm dev uv run python scripts/localnet_bootstrap.py --miners 9",
  "docker compose run --rm -e QS_WALLET_NAME=qs-miners dev uv run quantsnare miner --kind reference --hotkey miner-1",
].join("\n");

/**
 * What the network flagged in testnet rounds 11-21: JUDGE.md's table, counted from the public round
 * documents (evidence/testnet-803/ROUNDS.md). Fixed figures: they don't follow new rounds.
 */
export const DETECTION_ROUNDS = "11–21";
export const DETECTION_ROWS: { what: string; note: string; flagged: string }[] = [
  {
    what: "Planted: a fault on every call",
    note: "Cut context, a hidden system prompt, changed sampling or a sibling model.",
    flagged: "73 of 76",
  },
  { what: "Planted: a sibling model on some calls", note: "Caught two times in three.", flagged: "10 of 15" },
  {
    what: "Planted: 4-bit mixed into part of a provider's calls",
    note: "On 36% to 58% of the calls. Missed every time.",
    flagged: "0 of 14",
  },
  { what: "Clean controls", note: "A flag here would be a false accusation.", flagged: "0 of 55" },
  {
    what: "Real providers that declare 4-bit",
    note: "Two providers: darkbloom/fp4 (4 of 6), which was in the data the detector was tuned on, and inferact-vllm/nvfp4 (2 of 2), which was not.",
    flagged: "6 of 8",
  },
  { what: "Real providers that declare 8-bit", note: "All declare fp8.", flagged: "0 of 31" },
];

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
    when: `Over ${API_LIMITS.perHotkeyIp.points} per ${API_LIMITS.perHotkeyIp.duration / 60} min per (hotkey, IP), or ${API_LIMITS.perIp.points} per ${API_LIMITS.perIp.duration / 60} min per IP (IPv6: per /64). Charged before the signature is checked; see Retry-After.`,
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

/**
 * Step 4's expected output as label/value pairs, for the < md definition list (UI gate 1 minor: the
 * padded columns wrap into a jumble on a phone). "label   value" lines split at the first run of 2+
 * spaces; indented verdict lines become slug → "P(degraded) p · status"; anything else stays whole.
 */
export function expectedPairs(text: string): { k: string; v: string; indent?: true }[] {
  return text.split("\n").map((line) => {
    const verdict = /^\s{2,}(\S+)\s+(P\(degraded\))\s+(\S+)\s+(\S+)$/.exec(line);
    if (verdict) return { k: verdict[1], v: `${verdict[2]} ${verdict[3]} · ${verdict[4]}`, indent: true as const };
    const pair = /^(\S+)\s{2,}(.+)$/.exec(line);
    return pair ? { k: pair[1], v: pair[2] } : { k: "", v: line.trim() };
  });
}
