import "server-only";
import { createHash, timingSafeEqual } from "node:crypto";
import { RateLimiterMemory, RateLimiterRes } from "rate-limiter-flexible";
import { z } from "zod";

/** The `.env.example` placeholder; a deploy still carrying it refuses to revalidate. */
export const EXAMPLE_SECRET = "REPLACE-ME-with-48-random-bytes-base64url";
export const MIN_SECRET_LENGTH = 32;
export const MAX_BODY_BYTES = 1024;
/**
 * Blob takes up to ~60 s to serve an overwritten blob from its CDN. A refetch triggered by the
 * ping inside that window could cache the old document for an hour, so the handler expires the
 * tags once more after this delay. A re-read of an unchanged blob is a CDN HIT (not charged).
 */
export const SETTLE_MS = 65_000;

/** In-memory, per instance: 30 requests per hour per IP. Wrong secrets are charged too. */
export const limiter = new RateLimiterMemory({ points: 30, duration: 3600 });

export function secretProblem(secret: string | undefined): string | null {
  if (!secret) return "REVALIDATE_SECRET is not set";
  if (secret.length < MIN_SECRET_LENGTH) return `REVALIDATE_SECRET is shorter than ${MIN_SECRET_LENGTH} characters`;
  if (secret === EXAMPLE_SECRET) return "REVALIDATE_SECRET is still the .env.example value";
  return null;
}

/** Constant time: both sides are hashed to equal-length digests before comparing. */
export function secretMatches(given: string | null, expected: string): boolean {
  const a = createHash("sha256").update(given ?? "").digest();
  const b = createHash("sha256").update(expected).digest();
  return timingSafeEqual(a, b) && given !== null;
}

export async function charge(ip: string): Promise<{ ok: true } | { ok: false; retryAfterS: number }> {
  try {
    await limiter.consume(ip);
    return { ok: true };
  } catch (res) {
    if (res instanceof RateLimiterRes) return { ok: false, retryAfterS: Math.ceil(res.msBeforeNext / 1000) };
    throw res;
  }
}

export class BodyTooLarge extends Error {}

/** Reads at most MAX_BODY_BYTES, aborting the stream past that. */
export async function readCappedBody(request: Request): Promise<string> {
  const declared = Number(request.headers.get("content-length") ?? "0");
  if (declared > MAX_BODY_BYTES) throw new BodyTooLarge();
  if (!request.body) return "";
  const reader = request.body.getReader();
  const chunks: Uint8Array[] = [];
  let size = 0;
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    size += value.byteLength;
    if (size > MAX_BODY_BYTES) {
      await reader.cancel();
      throw new BodyTooLarge();
    }
    chunks.push(value);
  }
  return new TextDecoder().decode(Buffer.concat(chunks));
}

export const BodySchema = z.object({ round_id: z.number().int().nonnegative().max(Number.MAX_SAFE_INTEGER).optional() });
