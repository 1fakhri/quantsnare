import { describe, expect, it } from "vitest";
import { chargeApi, ipBucket, limiters } from "./limiter";

let n = 0;
const freshIp = () => `172.16.${(++n >> 8) & 255}.${n & 255}`;

describe("chargeApi", () => {
  it("consumes the per-IP limit first: refused requests create no (hotkey, IP) record", async () => {
    const ip = freshIp();
    for (let i = 0; i < 120; i++) expect((await chargeApi(`5Hk${i}`, ip)).ok).toBe(true);
    for (let i = 0; i < 20; i++) expect((await chargeApi(`5New${i}`, ip)).ok).toBe(false);
    for (let i = 0; i < 20; i++) expect(await limiters.hotkeyIp.get(`5New${i}|${ipBucket(ip)}`)).toBeNull();
  });

  it("a (hotkey, IP) refusal gives back the per-IP point it took, in the same window", async () => {
    const ip = freshIp();
    for (let i = 0; i < 30; i++) expect((await chargeApi("5Same", ip)).ok).toBe(true);
    const r = await chargeApi("5Same", ip);
    expect(r).toMatchObject({ ok: false });
    expect((await limiters.perIp.get(ipBucket(ip)))?.consumedPoints).toBe(30);
    expect((await chargeApi("5Other", ip)).ok).toBe(true); // the IP's other callers are unaffected
  });
});

describe("ipBucket", () => {
  it("IPv4 is its own /32", () => {
    expect(ipBucket("203.0.113.7")).toBe("203.0.113.7");
    expect(ipBucket("203.0.113.8")).not.toBe(ipBucket("203.0.113.7"));
  });

  it("IPv6 is keyed by its /64, whatever the spelling", () => {
    const b = ipBucket("2001:db8:aa:1::1");
    expect(b).toBe("2001:0db8:00aa:0001::/64");
    expect(ipBucket("2001:DB8:AA:1:ffff:ffff:ffff:ffff")).toBe(b);
    expect(ipBucket("2001:0db8:00aa:0001:0:0:0:2")).toBe(b);
    expect(ipBucket("2001:db8:aa:2::1")).not.toBe(b);
    expect(ipBucket("::1")).toBe("0000:0000:0000:0000::/64");
    expect(ipBucket("fe80::1%eth0")).toBe("fe80:0000:0000:0000::/64");
  });

  it("an IPv4-mapped IPv6 address is the IPv4 address; anything unparseable is kept as given", () => {
    expect(ipBucket("::ffff:203.0.113.7")).toBe("203.0.113.7");
    expect(ipBucket("unknown")).toBe("unknown");
  });
});
