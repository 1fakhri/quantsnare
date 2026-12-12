/**
 * Buyer API limits (security recipe §1), in memory per instance, charged before the signature is
 * looked at:
 *   30 requests / 15 min per (claimed hotkey, IP)
 *   120 requests / 15 min per IP
 * No limit per hotkey alone, so nobody can lock the public demo hotkey out for everyone. No refunds
 * on success: verification is cheap and the data is public. The only refund is the recipe's: when the
 * per-IP limit refuses, the (hotkey, IP) point this request took is given back in the same window.
 * The claimed hotkey is the raw X-Bittensor-Hotkey header cut to 64 characters (a key, not a check).
 * The IP comes from the caller's `ipAddress(request)` only (recipe §2), never X-Forwarded-For.
 */
import "server-only";
import { RateLimiterMemory, RateLimiterRes } from "rate-limiter-flexible";
import { API_LIMITS } from "./buyerApi";
export const CLAIMED_HOTKEY_MAX = 64;

const hotkeyIp = new RateLimiterMemory({ keyPrefix: "api_hk_ip", ...API_LIMITS.perHotkeyIp });
const perIp = new RateLimiterMemory({ keyPrefix: "api_ip", ...API_LIMITS.perIp });

export type Charge = { ok: true } | { ok: false; retryAfterS: number };

/** Refund only the point this request took, in the same window, never below zero. */
async function refund(limiter: RateLimiterMemory, key: string, took: RateLimiterRes) {
  const now = await limiter.get(key);
  if (now && now.consumedPoints > 0 && now.msBeforeNext <= took.msBeforeNext) await limiter.reward(key, 1);
}

export async function chargeApi(claimedHotkey: string | null, ip: string): Promise<Charge> {
  const key = `${(claimedHotkey ?? "").slice(0, CLAIMED_HOTKEY_MAX)}|${ip}`;
  let took: RateLimiterRes | undefined;
  try {
    took = await hotkeyIp.consume(key);
    await perIp.consume(ip);
    return { ok: true };
  } catch (res) {
    if (!(res instanceof RateLimiterRes)) throw res;
    if (took) await refund(hotkeyIp, key, took);
    return { ok: false, retryAfterS: Math.max(1, Math.ceil(res.msBeforeNext / 1000)) };
  }
}
