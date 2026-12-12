import { readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";
import { RoundSchema } from "./schema";

const round1 = JSON.parse(readFileSync(join(__dirname, "fixtures", "round-1-revealed.json"), "utf8"));

describe("RoundSchema: spend cap fields (validator L-1 fix)", () => {
  it("still parses a round written before the fields existed", () => {
    expect(RoundSchema.safeParse(round1).success).toBe(true);
  });

  it("keeps spend and a miner's unprobed flag", () => {
    const spend = { per_set_cap: 0.02, round_cap: 0.15, sets_total: 9, sets_probed: 7, sets_refused_calls: 1 };
    const miners = round1.miners.map((m: object, i: number) => (i === 0 ? { ...m, unprobed: true } : m));
    const parsed = RoundSchema.parse({ ...round1, spend, miners });
    expect(parsed.status).toBe("revealed");
    if (parsed.status !== "revealed") return;
    expect(parsed.spend).toEqual(spend);
    expect(parsed.miners[0].unprobed).toBe(true);
    expect(parsed.miners[1]?.unprobed).toBeUndefined();
  });

  it("rejects a malformed spend object", () => {
    const bad = { ...round1, spend: { per_set_cap: "0.02" } };
    expect(RoundSchema.safeParse(bad).success).toBe(false);
  });
});
