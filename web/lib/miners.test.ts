import { describe, expect, it } from "vitest";
import roundFixture from "./fixtures/round-1-revealed.json";
import indexFixture from "./fixtures/index.json";
import {
  chartNotice,
  incentiveHeadline,
  incentivePct,
  incentiveSeries,
  lastWeightSetRound,
  minerRows,
  minerStats,
  niceTicks,
  sybilRule,
  type MinerStat,
  SERIES_KINDS,
  seriesColor,
  seriesLabel,
} from "./miners";
import type { PublicIndex, RevealedRound, Series } from "./schema";

const clone = <T>(x: T): T => JSON.parse(JSON.stringify(x));

describe("series identity: colour and label follow the kind, in the direction's slot order", () => {
  it("slots 1-6 are reference, always-clean, copier, Sybil, lookup, external", () => {
    expect(SERIES_KINDS).toEqual(["reference", "always_clean", "copier", "sybil", "lookup", "external"]);
    expect(SERIES_KINDS.map(seriesColor)).toEqual([
      "var(--data-reference)",
      "var(--data-always-clean)",
      "var(--data-copier)",
      "var(--data-sybil)",
      "var(--data-lookup)",
      "var(--data-external)",
    ]);
  });

  it("an unknown kind is external; Sybil is one summed series", () => {
    expect(seriesColor("someone-else")).toBe("var(--data-external)");
    expect(seriesLabel("someone-else")).toBe("External");
    expect(seriesLabel("sybil")).toBe("Sybil ×5 (one answer, split 5 ways)");
    expect(seriesLabel("reference")).toBe("Reference detector");
  });
});

describe("incentiveSeries (index.json incentive)", () => {
  it("sorts by slot and folds unknown kinds into one external series (summed per round)", () => {
    const index = clone(indexFixture) as PublicIndex;
    index.incentive = {
      mystery: [{ round_id: 2, value: 0.1 }, { round_id: 1, value: 0.05 }],
      external: [{ round_id: 2, value: 0.2 }],
      copier: [{ round_id: 1, value: 0.3 }],
      reference: [{ round_id: 2, value: 0.4 }, { round_id: 1, value: 0.5 }],
    };
    expect(incentiveSeries(index)).toEqual([
      { kind: "reference", points: [{ round_id: 1, value: 0.5 }, { round_id: 2, value: 0.4 }] },
      { kind: "copier", points: [{ round_id: 1, value: 0.3 }] },
      { kind: "external", points: [{ round_id: 1, value: 0.05 }, { round_id: 2, value: expect.closeTo(0.3, 9) }] },
    ]);
  });
});

describe("incentiveHeadline (from the last recorded round, never inventing a claim)", () => {
  const s = (kind: string, ...values: number[]): Series => ({
    kind,
    points: values.map((value, i) => ({ round_id: i + 1, value })),
  });

  it("reference share vs copier + lookup + always-clean, then the Sybils, at the last round", () => {
    const h = incentiveHeadline([
      s("reference", 0.5, 0.6),
      s("always_clean", 0, 0),
      s("copier", 0.1, 0.05),
      s("sybil", 0.3, 0.3),
      s("lookup", 0.1, 0.05),
    ]);
    expect(h).toEqual({
      roundId: 2,
      allZero: false,
      text: "After round 2, the reference detector earns 60.0% of incentive; copier, lookup and always-clean together earn 10.0%; the 5 Sybil hotkeys (one answer, split 5 ways) together earn 30.0%.",
    });
  });

  it("only names the kinds the data has", () => {
    expect(incentiveHeadline([s("reference", 0.75), s("copier", 0.25)])!.text).toBe(
      "After round 1, the reference detector earns 75.0% of incentive; copier earns 25.0%.",
    );
    // no reference series: no claim about it
    const h = incentiveHeadline([s("copier", 0.2), s("external", 0.8)])!;
    expect(h.text).not.toMatch(/reference/);
    expect(h.text).toBe("After round 1, external miners earn the largest share, 80.0% of incentive; copier earns 20.0%.");
  });

  it("all zero: says so, and claims no earner", () => {
    const h = incentiveHeadline([s("reference", 0), s("copier", 0)])!;
    expect(h.allZero).toBe(true);
    expect(h.text).toBe(
      "Incentive shown is from the chain as of round 1: 0 for every miner kind, because no validator weights had reached it by then.",
    );
    expect(h.text).not.toMatch(/earns/);
  });

  it("all zero with a newer weight set (the live state): names that round, agreeing with the table", () => {
    // incentive recorded for round 1 (read as round 2 starts); round 2 set weights (the table's "Last weight set · round 2")
    const h = incentiveHeadline([s("reference", 0), s("copier", 0)], 2)!;
    expect(h.text).toBe(
      "Incentive shown is from the chain as of round 1: 0 for every miner kind, because no validator weights had reached it by then. " +
        "Round 2's weights were set and show up in incentive one round later.",
    );
    expect(h.text).not.toMatch(/aren't applied|not on-chain/);
  });

  it("a weight set older than the incentive shown adds nothing", () => {
    const zero = incentiveHeadline([s("reference", 0, 0)], 1)!;
    expect(zero.text).not.toMatch(/Round 1's weights/);
    expect(incentiveHeadline([s("reference", 0)], null)!.text).not.toMatch(/weights were set/);
  });

  it("the newest round skipped weights (weight set == incentive round): explains the 0 (review M2)", () => {
    // incentive as of round 1 is all 0, and round 1 is the newest weight set: its weights aren't in that read yet
    const h = incentiveHeadline([s("reference", 0)], 1)!;
    expect(h.text).toBe(
      "Incentive shown is from the chain as of round 1: 0 for every miner kind, because no validator weights had reached it by then. " +
        "Round 1's weights were set and show up in incentive one round later.",
    );
    expect(chartNotice([s("reference", 0), s("copier", 0)], 1)!.text).toContain(
      "Round 1's weights were set and show up in incentive one round later.",
    );
  });

  it("non-zero with a newer weight set: the shares, then that round's weights", () => {
    expect(incentiveHeadline([s("reference", 0.75), s("copier", 0.25)], 3)!.text).toBe(
      "After round 1, the reference detector earns 75.0% of incentive; copier earns 25.0%. Round 3's weights were set and show up in incentive one round later.",
    );
  });

  it("no series: null (the page shows the empty state)", () => {
    expect(incentiveHeadline([])).toBeNull();
  });
});

describe("minerStats (the per-miner table over the lookback)", () => {
  /** Two rounds over a 4-endpoint plan: ep-01, ep-02 plants; ep-03, ep-04 controls. */
  function twoRounds(): RevealedRound[] {
    const base = clone(roundFixture) as unknown as RevealedRound;
    const plan = {
      ...base.plan,
      endpoints: [
        { ...base.plan.endpoints[0], label: "ep-01", role: "plant" as const },
        { ...base.plan.endpoints[0], label: "ep-02", role: "plant" as const },
        { ...base.plan.endpoints[0], label: "ep-03", role: "control" as const },
        { ...base.plan.endpoints[0], label: "ep-04", role: "control" as const },
        { ...base.plan.endpoints[0], label: "ep-05", role: "target" as const },
      ],
    };
    const r1: RevealedRound = {
      ...base,
      id: 1,
      plan: { ...plan, round_id: 1 },
      unavailable: [],
      miners: [
        { hotkey: "5A", uid: 2, kind: "reference", verdicts: { "ep-01": 0.9, "ep-02": 0.5, "ep-03": 0.1, "ep-04": 0.7, "ep-05": 0.99 }, score: 0.4 },
      ],
    };
    const r2: RevealedRound = {
      ...base,
      id: 2,
      plan: { ...plan, round_id: 2 },
      unavailable: ["ep-02"],
      miners: [
        // ep-02 unavailable (excluded); ep-03 missing p = not flagged; 0.6 counts as flagged
        { hotkey: "5A", uid: 2, kind: "reference", verdicts: { "ep-01": 0.6, "ep-02": 0.9, "ep-04": 0.2 }, score: 0.8, ema: 0.5, weight: 0.7 },
        { hotkey: "5B", uid: 9, kind: "mystery", verdicts: { "ep-01": 0.1, "ep-02": 0.1, "ep-03": 0.95, "ep-04": 0.1 }, score: 0 },
      ],
    };
    return [r2, r1]; // any order
  }

  it("plant accuracy, false accusations, mean and last score, EMA and weight", () => {
    const [a, b] = minerStats(twoRounds());
    expect(a).toEqual({
      hotkey: "5A",
      uid: 2,
      kind: "reference",
      rounds: 2,
      unprobed: 0,
      lastRound: 2,
      meanScore: expect.closeTo(0.6, 9),
      lastScore: 0.8,
      ema: 0.5,
      weight: 0.7,
      weightRound: 2,
      plantAccuracy: expect.closeTo(2 / 3, 9), // 0.9 ✓, 0.5 ✗ | 0.6 ✓ (ep-02 unavailable)
      falseAccusationRate: expect.closeTo(1 / 4, 9), // 0.1, 0.7 ✗ | missing, 0.2
    });
    // an unknown kind is external; a document without ema/weight shows "—" (null)
    expect(b).toMatchObject({ hotkey: "5B", uid: 9, kind: "external", rounds: 1, meanScore: 0, lastScore: 0, ema: null, weight: null, weightRound: null });
    expect(b.plantAccuracy).toBe(0);
    expect(b.falseAccusationRate).toBe(0.5);
  });

  it("last weight set: from the newest round whose weights were set (sum > 0), not a rate-limited one", () => {
    const rounds = twoRounds();
    rounds[0].miners[1].weight = 0; // round 2 set weights: 5B legitimately got 0
    const r2 = rounds[0];
    // round 3: weights not set (rate limit), so every weight reads 0 while the chain keeps round 2's
    const r3: RevealedRound = {
      ...clone(r2),
      id: 3,
      plan: { ...r2.plan, round_id: 3 },
      miners: r2.miners.map((m) => ({ ...clone(m), score: 0.9, ema: 0.6, weight: 0 })),
    };
    const [a, b] = minerStats([r3, ...rounds]);
    expect(a).toMatchObject({ lastScore: 0.9, ema: 0.6, weight: 0.7, weightRound: 2 });
    expect(b).toMatchObject({ weight: 0, weightRound: 2 });
  });

  it("no round in the window set weights: null (the table shows —), even where documents carry 0", () => {
    const rounds = twoRounds();
    rounds[0].miners[0].weight = 0;
    rounds[0].miners[1].weight = 0;
    for (const m of minerStats(rounds)) expect(m).toMatchObject({ weight: null, weightRound: null });
  });

  it("rows follow the slot order, then uid; no rounds -> no rows", () => {
    const rounds = twoRounds();
    rounds[0].miners.push({ hotkey: "5C", uid: 1, kind: "copier", verdicts: {}, score: 0 });
    expect(minerStats(rounds).map((m) => m.hotkey)).toEqual(["5A", "5C", "5B"]);
    expect(minerStats([])).toEqual([]);
  });

  it("no plant or control available: the rate is null, never 0", () => {
    const [r] = twoRounds();
    r.unavailable = ["ep-01", "ep-02", "ep-03", "ep-04"];
    const [a] = minerStats([r]);
    expect(a.plantAccuracy).toBeNull();
    expect(a.falseAccusationRate).toBeNull();
  });
});

describe("minerStats: an unprobed round is left out of that miner's figures", () => {
  function rounds(): RevealedRound[] {
    const base = clone(roundFixture) as unknown as RevealedRound;
    const plan = {
      ...base.plan,
      endpoints: [
        { ...base.plan.endpoints[0], label: "ep-01", role: "plant" as const },
        { ...base.plan.endpoints[0], label: "ep-02", role: "control" as const },
      ],
    };
    const mk = (id: number, miners: RevealedRound["miners"]): RevealedRound => ({ ...base, id, plan: { ...plan, round_id: id }, unavailable: [], miners });
    return [
      mk(1, [{ hotkey: "5A", uid: 2, kind: "reference", verdicts: { "ep-01": 0.9, "ep-02": 0.1 }, score: 0.6, ema: 0.3, weight: 1 }]),
      // round 2: 5A's probe set wasn't picked (score 0, no verdicts): not a 0 score, not a missed plant
      mk(2, [{ hotkey: "5A", uid: 2, kind: "reference", verdicts: {}, score: 0, ema: 0.3, weight: 1, unprobed: true }]),
      mk(3, [{ hotkey: "5A", uid: 2, kind: "reference", verdicts: { "ep-01": 0.2, "ep-02": 0.7 }, score: 0.2, ema: 0.25, weight: 1 }]),
    ];
  }

  it("mean, rates and n/N count only the probed rounds; the unprobed one is counted apart", () => {
    const [a] = minerStats(rounds());
    expect(a).toMatchObject({ rounds: 2, unprobed: 1, lastRound: 3, lastScore: 0.2, ema: 0.25, weight: 1, weightRound: 3 });
    expect(a.meanScore).toBeCloseTo(0.4, 9);
    expect(a.plantAccuracy).toBe(0.5);
    expect(a.falseAccusationRate).toBe(0.5);
  });

  it("newest round unprobed: no last score (null, shown —), EMA and weight still from it", () => {
    const rs = rounds().slice(0, 2);
    const [a] = minerStats(rs);
    expect(a).toMatchObject({ rounds: 1, unprobed: 1, lastRound: 2, lastScore: null, ema: 0.3, weightRound: 2 });
    expect(a.meanScore).toBeCloseTo(0.6, 9);
  });

  it("never probed in the window: no mean and no rates (null), never 0", () => {
    const [a] = minerStats([rounds()[1]]);
    expect(a).toMatchObject({ rounds: 0, unprobed: 1, meanScore: null, lastScore: null, plantAccuracy: null, falseAccusationRate: null });
  });
});

describe("minerRows: the Sybil hotkeys group under one summed row", () => {
  const stat = (over: Partial<MinerStat>): MinerStat => ({
    hotkey: "5X", uid: 1, kind: "reference", rounds: 10, unprobed: 0, lastRound: 20, meanScore: 0.5, lastScore: 0.5, ema: 0.5,
    weight: 0.4, weightRound: 20, plantAccuracy: 0.8, falseAccusationRate: 0.1, ...over,
  });
  const syb = (uid: number) => stat({ hotkey: `5S${uid}`, uid, kind: "sybil", meanScore: 0.125, lastScore: 0.136, ema: 0.129, weight: 0.068, plantAccuracy: 0.86, falseAccusationRate: 0.12 });

  it("two or more Sybils: one group in the Sybil slot with summed scores, EMA and weight; shared rates", () => {
    const rows = minerRows([stat({}), syb(6), syb(7), syb(8), stat({ hotkey: "5E", uid: 11, kind: "external" })]);
    expect(rows.map((r) => r.type)).toEqual(["miner", "sybils", "miner"]);
    const g = rows[1];
    if (g.type !== "sybils") throw new Error("no group");
    expect(g.members.map((m) => m.uid)).toEqual([6, 7, 8]);
    expect(g.sum.meanScore).toBeCloseTo(0.375, 9);
    expect(g.sum.lastScore).toBeCloseTo(0.408, 9);
    expect(g.sum.ema).toBeCloseTo(0.387, 9);
    expect(g.sum.weight).toBeCloseTo(0.204, 9);
    expect(g.sum.plantAccuracy).toBeCloseTo(0.86, 9);
    expect(g.sum.falseAccusationRate).toBeCloseTo(0.12, 9);
  });

  it("a lone Sybil stays a plain row", () => {
    expect(minerRows([stat({}), syb(6)]).map((r) => r.type)).toEqual(["miner", "miner"]);
  });
});

describe("sybilRule: the split shown as numbers from the newest round", () => {
  it("n hotkeys × the per-hotkey score = the one answer's score (arithmetic on the shown values)", () => {
    const base = clone(roundFixture) as unknown as RevealedRound;
    const sy = (uid: number) => ({ hotkey: `5S${uid}`, uid, kind: "sybil", verdicts: {}, score: 0.138954 });
    const r: RevealedRound = { ...base, id: 4, miners: [{ hotkey: "5A", uid: 2, kind: "reference", verdicts: {}, score: 0.7 }, ...[6, 7, 8, 9, 10].map(sy)] };
    expect(sybilRule([r])).toEqual({ roundId: 4, n: 5, each: "0.139", total: "0.695" });
  });

  it("unprobed Sybils and fewer than two: no rule (null)", () => {
    const base = clone(roundFixture) as unknown as RevealedRound;
    const r: RevealedRound = { ...base, id: 4, miners: [{ hotkey: "5S", uid: 6, kind: "sybil", verdicts: {}, score: 0.2 }] };
    expect(sybilRule([r])).toBeNull();
    expect(sybilRule([])).toBeNull();
  });
});

describe("incentive figures: one unit, a percentage with 1 decimal", () => {
  it("incentivePct", () => {
    expect(incentivePct(0.3532)).toBe("35.3%");
    expect(incentivePct(0)).toBe("0.0%");
    expect(incentivePct(0.6)).toBe("60.0%");
    expect(incentivePct(0.00017)).toBe("0.0%");
  });
});

describe("chartNotice (M7): a compact notice replaces an empty-looking plot", () => {
  const s = (kind: string, ...values: number[]): Series => ({ kind, points: values.map((value, i) => ({ round_id: i + 1, value })) });

  it("one round, all zero", () => {
    expect(chartNotice([s("reference", 0), s("copier", 0)])).toEqual({
      kind: "zero",
      text: "Incentive from the chain is 0 for every kind as of round 1: no validator weights had reached it by then. The chart starts at the first non-zero round.",
    });
  });

  it("one round, all zero, a newer weight set (the live state): names that round", () => {
    expect(chartNotice([s("reference", 0), s("copier", 0)], 2)!.text).toBe(
      "Incentive from the chain is 0 for every kind as of round 1: no validator weights had reached it by then. " +
        "Round 2's weights were set and show up in incentive one round later. The chart starts at the first non-zero round.",
    );
  });

  it("several rounds, all zero", () => {
    expect(chartNotice([s("reference", 0, 0, 0)])!.text).toBe(
      "Incentive from the chain is 0 for every kind in all 3 recorded rounds (1–3): no validator weights had reached it by then. The chart starts at the first non-zero round.",
    );
    expect(chartNotice([s("reference", 0, 0, 0)], 2)!.text).not.toMatch(/weights were set/); // an older set
  });

  it("one round with incentive: a notice plus that round's shares", () => {
    expect(chartNotice([s("reference", 0.75), s("copier", 0.25)])).toEqual({
      kind: "one",
      text: "One round recorded so far (round 1). The chart draws from the second round; this round's incentive:",
    });
  });

  it("two or more rounds with any non-zero value: the plot (null); no series: null (the empty state)", () => {
    expect(chartNotice([s("reference", 0, 0.5)])).toBeNull();
    expect(chartNotice([])).toBeNull();
  });
});

describe("niceTicks (y axis from 0 to a clean max)", () => {
  it("clean steps covering the max", () => {
    expect(niceTicks(0.61)).toEqual([0, 0.2, 0.4, 0.6, 0.8]);
    expect(niceTicks(1)).toEqual([0, 0.25, 0.5, 0.75, 1]);
    expect(niceTicks(0.083)).toEqual([0, 0.025, 0.05, 0.075, 0.1]);
  });

  it("an all-zero series still gets an axis (0 to 1)", () => {
    expect(niceTicks(0)).toEqual([0, 0.25, 0.5, 0.75, 1]);
  });
});

describe("lastWeightSetRound: the round the table's \"Last weight set\" names", () => {
  const stat = (weightRound: number | null) => ({ weightRound }) as MinerStat;
  it("the newest round any miner's weight comes from; null with none", () => {
    expect(lastWeightSetRound([stat(1), stat(2), stat(null)])).toBe(2);
    expect(lastWeightSetRound([stat(null)])).toBeNull();
    expect(lastWeightSetRound([])).toBeNull();
  });
});
