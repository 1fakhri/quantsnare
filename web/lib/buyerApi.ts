import type { SignedVerdictList } from "./schema";
import { ignoreSlugs } from "./status";

/*
 * The buyer API's public contract (no crypto or limiter state here, so pages can import it).
 * lib/btauth.ts and lib/limiter.ts enforce these numbers.
 */
export const API_PATH = "/api/v1/verdicts";
export const SIGNATURE_SCHEME = "sr25519 over utf-8(payload_json)";

/** btauth/1 freshness window: the web API's max age (the SDK default is 10 s) and forward skew. */
export const MAX_AGE_S = 30;
export const ALLOWED_SKEW_S = 2;

/**
 * The public demo caller for judges: the keypair of the dev URI //QuantsnareJudgeDemo (Substrate's
 * public development phrase). Public by design: the data is public and read-only, and the key is
 * rate-limited per IP. Asserted against the Python SDK's derivation in lib/btauth.test.ts.
 */
export const DEMO_HOTKEY_URI = "//QuantsnareJudgeDemo";
export const DEMO_HOTKEY_SS58 = "5HStM5GogAMDavcNZFJfcDBNA2rEA6aQKfHenYqcBY4gkXWV";

/** Per instance, in memory, charged before the signature is checked (lib/limiter.ts). */
export const API_LIMITS = {
  perHotkeyIp: { points: 30, duration: 900 },
  perIp: { points: 120, duration: 900 },
} as const;

/**
 * The 200 body. `payload_json` is the stored string exactly as the validator signed it (never
 * re-serialized), so a buyer verifies the same bytes. `payload` is its parse, for convenience.
 * `ignore` is derived from the signed statuses and is NOT itself signed.
 */
export function apiBody(list: SignedVerdictList) {
  return {
    payload_json: list.payloadJson,
    payload: list.payload,
    signature_hex: list.signatureHex,
    validator_ss58: list.validatorSs58,
    scheme: SIGNATURE_SCHEME,
    ignore: ignoreSlugs(list.payload),
  };
}

export type ApiBody = ReturnType<typeof apiBody>;
