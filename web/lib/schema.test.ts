import { readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";
import { IndexSchema, RoundSchema } from "./schema";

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

  it("an unprobed miner may omit its score (read as 0); a probed one may not", () => {
    const { score: _drop, ...noScore } = round1.miners[0];
    const unprobed = RoundSchema.parse({ ...round1, miners: [{ ...noScore, verdicts: {}, unprobed: true }, ...round1.miners.slice(1)] });
    if (unprobed.status !== "revealed") throw new Error("not revealed");
    expect(unprobed.miners[0].score).toBe(0);
    expect(unprobed.miners[0].unprobed).toBe(true);
    expect(RoundSchema.safeParse({ ...round1, miners: [noScore, ...round1.miners.slice(1)] }).success).toBe(false);
  });

  it("rejects a malformed spend object", () => {
    const bad = { ...round1, spend: { per_set_cap: "0.02" } };
    expect(RoundSchema.safeParse(bad).success).toBe(false);
  });
});

describe("RoundSchema: pre-round provider health check", () => {
  it("parses a round without health (older documents)", () => {
    const parsed = RoundSchema.parse(round1);
    if (parsed.status !== "revealed") throw new Error("not revealed");
    expect(parsed.health).toBeUndefined();
  });

  it("keeps health {checked, dropped}", () => {
    const health = { checked: 9, dropped: ["akashml/fp8"] };
    const parsed = RoundSchema.parse({ ...round1, health });
    if (parsed.status !== "revealed") throw new Error("not revealed");
    expect(parsed.health).toEqual(health);
  });

  it("keeps the optional health.reference: the reference the round actually used (stand-in or original)", () => {
    const health = { checked: 9, dropped: ["cerebras/fp16"], reference: "parasail/bf16" };
    const parsed = RoundSchema.parse({ ...round1, health });
    if (parsed.status !== "revealed") throw new Error("not revealed");
    expect(parsed.health).toEqual(health);
    expect(RoundSchema.safeParse({ ...round1, health: { checked: 9, dropped: [], reference: 7 } }).success).toBe(false);
  });

  it("rejects a malformed health object", () => {
    expect(RoundSchema.safeParse({ ...round1, health: { checked: "9", dropped: [] } }).success).toBe(false);
    expect(RoundSchema.safeParse({ ...round1, health: { checked: 9, dropped: [1] } }).success).toBe(false);
  });
});

describe("IndexSchema: a failed round's reason", () => {
  const index = (entry: object) => ({
    status: "running",
    network: "test",
    netuid: 803,
    headline: null,
    updated_at: "2027-01-02T10:00:00Z",
    rounds: [{ id: 22, status: "failed", started_at: "2027-01-02T09:00:00Z", ...entry }],
    incentive: {},
  });

  it("keeps the reason when there is one, known or not", () => {
    for (const reason of ["beacon_unreachable", "something_new"]) {
      expect(IndexSchema.parse(index({ reason })).rounds[0]).toMatchObject({ status: "failed", reason });
    }
  });

  it("no reason, or one that isn't text, never costs the whole index", () => {
    for (const entry of [{}, { reason: null }, { reason: 7 }, { reason: { a: 1 } }]) {
      const [round] = IndexSchema.parse(index(entry)).rounds;
      expect(round.status).toBe("failed");
      expect("reason" in round ? round.reason : undefined).toBeUndefined();
    }
  });
});
