import { describe, expect, it } from "vitest";
import { DRAND_QUICKNET_GENESIS_S, DRAND_QUICKNET_PERIOD_S, drandRoundTimeMs } from "./drand";

describe("drand quicknet reveal time", () => {
  it("uses the quicknet genesis and 3 s period", () => {
    expect(DRAND_QUICKNET_GENESIS_S).toBe(1692803367);
    expect(DRAND_QUICKNET_PERIOD_S).toBe(3);
  });

  it("round 1 is the genesis; each later round adds 3 s", () => {
    expect(drandRoundTimeMs(1)).toBe(1692803367_000);
    expect(drandRoundTimeMs(2)).toBe(1692803370_000);
    // the live round-1 document: reveal_drand_round 34723377 -> 2026-12-11T07:18:15Z
    expect(new Date(drandRoundTimeMs(34723377)).toISOString()).toBe("2026-12-11T07:18:15.000Z");
  });
});
