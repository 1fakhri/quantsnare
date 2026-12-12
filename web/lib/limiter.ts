/**
 * Buyer API limits (security recipe §1), in memory per instance, charged before the signature is
 * looked at:
 *   120 requests / 15 min per IP bucket       (consumed first)
 *   30 requests / 15 min per (claimed hotkey, IP bucket)
 * Per-IP first, so a caller over its IP limit can't create (hotkey, IP) records by rotating claimed
 * hotkeys. No limit per hotkey alone, so nobody can lock the public demo hotkey out for everyone.
 * No refunds on success: verification is cheap and the data is public. The only refund is the
 * recipe's: when the (hotkey, IP) limit refuses, the per-IP point this request took is given back
 * in the same window.
 * The claimed hotkey is the raw X-Bittensor-Hotkey header cut to 64 characters (a key, not a check).
 * The IP comes from the caller's `ipAddress(request)` only (recipe §2), never X-Forwarded-For, and
 * is bucketed by ipBucket(): an IPv4 address on its own, an IPv6 address by its /64 (one subscriber
 * usually holds a whole /64, so per-address keys would let one caller rotate through 2^64 buckets).
 */
import "server-only";
import { RateLimiterMemory, RateLimiterRes } from "rate-limiter-flexible";
import { API_LIMITS } from "./buyerApi";
export const CLAIMED_HOTKEY_MAX = 64;

export const limiters = {
  perIp: new RateLimiterMemory({ keyPrefix: "api_ip", ...API_LIMITS.perIp }),
  hotkeyIp: new RateLimiterMemory({ keyPrefix: "api_hk_ip", ...API_LIMITS.perHotkeyIp }),
};

export type Charge = { ok: true } | { ok: false; retryAfterS: number };

const IPV4_RE = /^(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})$/;

/** The eight 16-bit groups of an IPv6 address, or null. Accepts `::`, a zone id and a dotted IPv4 tail. */
function ipv6Groups(raw: string): number[] | null {
  let ip = raw.split("%")[0];
  const v4 = ip.match(/^(.*:)(\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3})$/);
  if (v4) {
    const o = v4[2].split(".").map(Number);
    if (o.some((x) => x > 255)) return null;
    ip = `${v4[1]}${((o[0] << 8) | o[1]).toString(16)}:${((o[2] << 8) | o[3]).toString(16)}`;
  }
  const halves = ip.split("::");
  if (halves.length > 2) return null;
  const parse = (part: string) => (part === "" ? [] : part.split(":"));
  const head = parse(halves[0]);
  const tail = halves.length === 2 ? parse(halves[1]) : [];
  const missing = 8 - head.length - tail.length;
  if (halves.length === 1 ? missing !== 0 : missing < 1) return null;
  const groups = [...head, ...Array<string>(halves.length === 2 ? missing : 0).fill("0"), ...tail];
  if (!groups.every((g) => /^[0-9a-f]{1,4}$/i.test(g))) return null;
  return groups.map((g) => parseInt(g, 16));
}

/** The limiter's IP key: IPv4 as itself (/32), IPv6 by its /64, IPv4-mapped IPv6 as the IPv4 address. */
export function ipBucket(ip: string): string {
  if (IPV4_RE.test(ip)) return ip;
  const g = ipv6Groups(ip);
  if (!g) return ip;
  if (g.slice(0, 5).every((x) => x === 0) && g[5] === 0xffff) {
    return [g[6] >> 8, g[6] & 255, g[7] >> 8, g[7] & 255].join(".");
  }
  return `${g.slice(0, 4).map((x) => x.toString(16).padStart(4, "0")).join(":")}::/64`;
}

/** Refund only the point this request took, in the same window, never below zero. */
async function refund(limiter: RateLimiterMemory, key: string, took: RateLimiterRes) {
  const now = await limiter.get(key);
  if (now && now.consumedPoints > 0 && now.msBeforeNext <= took.msBeforeNext) await limiter.reward(key, 1);
}

export async function chargeApi(claimedHotkey: string | null, ip: string): Promise<Charge> {
  const ipKey = ipBucket(ip);
  const pairKey = `${(claimedHotkey ?? "").slice(0, CLAIMED_HOTKEY_MAX)}|${ipKey}`;
  let took: RateLimiterRes | undefined;
  try {
    took = await limiters.perIp.consume(ipKey);
    await limiters.hotkeyIp.consume(pairKey);
    return { ok: true };
  } catch (res) {
    if (!(res instanceof RateLimiterRes)) throw res;
    if (took) await refund(limiters.perIp, ipKey, took);
    return { ok: false, retryAfterS: Math.max(1, Math.ceil(res.msBeforeNext / 1000)) };
  }
}
