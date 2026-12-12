/**
 * btauth/1 verification: a TS port of the Python SDK's `bittensor.http_auth.verify` (11.3.8), pinned
 * to it by lib/fixtures/btauth-sdk.json (requests signed by `http_auth.sign`).
 *
 * Signed payload (UTF-8, newline-joined): "btauth/1", scheme, METHOD, target (path + ?query as
 * sent), lowercase-hex sha256(body), decimal nanosecond nonce, sender ss58, receiver ss58.
 * Checks, in the SDK's order: header shape (malformed), receiver binding (wrong_receiver),
 * freshness (stale), the signature under the trusted scheme sr25519 only (bad_signature), and replay
 * (replayed: the nonce store is written only after the signature verifies, so forged traffic can't
 * poison it). The scheme is trusted config, never the request's X-Bittensor-Crypto header.
 * Failures carry only a reason code, never a header value.
 *
 * Window: max age 30 s (the web API's cap; the SDK default is 10 s), 2 s of forward clock skew.
 */
import "server-only";
import { createHash } from "node:crypto";
import { cryptoWaitReady, decodeAddress, sr25519Verify } from "@polkadot/util-crypto";
import { ALLOWED_SKEW_S, DEMO_HOTKEY_SS58, DEMO_HOTKEY_URI, MAX_AGE_S } from "./buyerApi";

export const PROTOCOL = "btauth/1";
export const SCHEME = "sr25519";
export const HEADERS = {
  version: "X-Bittensor-Version",
  hotkey: "X-Bittensor-Hotkey",
  receiver: "X-Bittensor-Receiver",
  nonce: "X-Bittensor-Nonce",
  crypto: "X-Bittensor-Crypto",
  signature: "X-Bittensor-Signature",
} as const;
export { ALLOWED_SKEW_S, DEMO_HOTKEY_SS58, DEMO_HOTKEY_URI, MAX_AGE_S };

export type AuthFailure =
  | "malformed"
  | "wrong_receiver"
  | "stale"
  | "bad_signature"
  | "not_allowed"
  | "replayed"
  | "nonce_store_full";
export type AuthResult = { ok: true; sender: string; nonce: bigint } | { ok: false; reason: AuthFailure };

export function buildPayload(p: {
  scheme: string;
  method: string;
  target: string;
  body: Uint8Array;
  nonce: bigint;
  sender: string;
  receiver: string | null;
}): Uint8Array {
  const lines = [
    PROTOCOL,
    p.scheme,
    p.method.toUpperCase(),
    p.target,
    createHash("sha256").update(p.body).digest("hex"),
    p.nonce.toString(),
    p.sender,
    p.receiver || "-",
  ];
  return new TextEncoder().encode(lines.join("\n"));
}

/**
 * Per-instance replay store: (hotkey, nonce) pairs, each kept `retentionMs` (≥ the freshness window).
 * Bounded: expired entries are evicted first; when the store is full of live nonces it refuses
 * ("full") instead of dropping one, which would reopen a replay.
 */
export class NonceStore {
  private readonly seen = new Map<string, number>(); // key -> expiry (ms); insertion order = expiry order
  private readonly retentionMs: number;
  private readonly maxEntries: number;
  private readonly now: () => number;

  constructor(opts: { retentionMs?: number; maxEntries?: number; now?: () => number } = {}) {
    this.retentionMs = opts.retentionMs ?? 60_000;
    this.maxEntries = opts.maxEntries ?? 50_000;
    this.now = opts.now ?? Date.now;
    if (this.retentionMs < (MAX_AGE_S + ALLOWED_SKEW_S) * 1000) {
      throw new Error("nonce retention must cover the btauth freshness window");
    }
  }

  get size(): number {
    return this.seen.size;
  }

  checkAndStore(hotkey: string, nonce: bigint): "ok" | "replayed" | "full" {
    const now = this.now();
    for (const [key, expiry] of this.seen) {
      if (expiry > now) break;
      this.seen.delete(key);
    }
    const key = `${hotkey}\n${nonce}`;
    if (this.seen.has(key)) return "replayed";
    if (this.seen.size >= this.maxEntries) return "full";
    this.seen.set(key, now + this.retentionMs);
    return "ok";
  }
}

const NONCE_RE = /^\d{1,30}$/;
const HEX_RE = /^(?:[0-9a-fA-F]{2})*$/;
/** ss58 is base58 (decodeAddress alone would also take a raw 0x public key, which the SDK refuses). */
const SS58_RE = /^[1-9A-HJ-NP-Za-km-z]{40,60}$/;
const S = 1_000_000_000n;

let ready: Promise<boolean> | null = null;

export async function verifyBtauth(
  headers: Headers,
  body: Uint8Array,
  opts: {
    method: string;
    /**
     * The request target as received. Several only when the platform may have re-encoded the query
     * (the route passes the spellings of one and the same target): the signature must match one.
     */
    target: string | readonly string[];
    selfSs58: string;
    nonceStore: NonceStore;
    /**
     * The caller check, run after the signature verifies and before the nonce is recorded (as the
     * SDK's PermitGatedNonceStore does), so a signer who isn't allowed in can't fill the store.
     */
    allowed?: (sender: string) => boolean;
    nowNs?: bigint;
  },
): Promise<AuthResult> {
  const fail = (reason: AuthFailure): AuthResult => ({ ok: false, reason });

  if (headers.get(HEADERS.version) !== "1") return fail("malformed");
  const sender = headers.get(HEADERS.hotkey);
  if (!sender) return fail("malformed");
  const rawNonce = headers.get(HEADERS.nonce);
  if (rawNonce === null || !NONCE_RE.test(rawNonce)) return fail("malformed");
  const nonce = BigInt(rawNonce);
  const crypto = headers.get(HEADERS.crypto);
  if (crypto !== null && crypto !== SCHEME) return fail("bad_signature"); // trusted scheme only
  const rawSig = headers.get(HEADERS.signature);
  if (rawSig === null) return fail("malformed");
  const sigHex = rawSig.startsWith("0x") ? rawSig.slice(2) : rawSig;
  if (!HEX_RE.test(sigHex)) return fail("malformed");

  const receiver = headers.get(HEADERS.receiver);
  if (receiver === null || receiver !== opts.selfSs58) return fail("wrong_receiver");

  const now = opts.nowNs ?? BigInt(Date.now()) * 1_000_000n;
  if (now - nonce > BigInt(MAX_AGE_S) * S) return fail("stale");
  if (nonce - now > BigInt(ALLOWED_SKEW_S) * S) return fail("stale");

  if (!SS58_RE.test(sender)) return fail("malformed");
  let publicKey: Uint8Array;
  try {
    publicKey = decodeAddress(sender);
  } catch {
    return fail("malformed");
  }
  if (publicKey.length !== 32 || sigHex.length !== 128) return fail("malformed");

  ready ??= cryptoWaitReady();
  await ready;
  const signature = Buffer.from(sigHex, "hex");
  const targets = typeof opts.target === "string" ? [opts.target] : [...new Set(opts.target)];
  const valid = targets.some((target) => {
    const payload = buildPayload({ scheme: SCHEME, method: opts.method, target, body, nonce, sender, receiver });
    try {
      return sr25519Verify(payload, signature, publicKey);
    } catch {
      return false; // 64 bytes that aren't a schnorrkel signature: a bad signature, as in the SDK
    }
  });
  if (!valid) return fail("bad_signature");
  if (opts.allowed && !opts.allowed(sender)) return fail("not_allowed");

  const stored = opts.nonceStore.checkAndStore(sender, nonce);
  if (stored === "replayed") return fail("replayed");
  if (stored === "full") return fail("nonce_store_full");
  return { ok: true, sender, nonce };
}
