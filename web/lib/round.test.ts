import { describe, expect, it } from "vitest";
import roundFixture from "./fixtures/round-1-revealed.json";
import type { RevealedRound, SealedEntry } from "./schema";
import { explorerSubnetUrl,
  costFigures,
  explorerBlockUrl,
  formatParams,
  isWithheldFamily,
  networkLabel,
  revealedMatrix,
  revealedTimeline,
  sealedMatrix,
  sealedTimeline,
  truthOf,
  verifyCommand,
  verifySource,
  sybilsCollapsible,
} from "./round";
import { drandRoundTimeMs } from "./drand";

const round = roundFixture as unknown as RevealedRound;
const clone = <T>(x: T): T => JSON.parse(JSON.stringify(x));

describe("withheld family detection", () => {
  it("is any family outside the 5 documented ones (no hard-coded withheld name)", () => {
    for (const f of ["system_prompt", "truncate_context", "sampling", "sibling_swap", "sibling_dilution"]) {
      expect(isWithheldFamily(f)).toBe(false);
    }
    expect(isWithheldFamily(null)).toBe(false);
    expect(isWithheldFamily("quiet_requant")).toBe(true);
  });

  it("tags exactly the live round's withheld plant", () => {
    const m = revealedMatrix(round);
    const tagged = m.rows.filter((r) => r.withheld).map((r) => r.label);
    const expected = round.plan.endpoints
      .filter((e) => e.family && !["system_prompt", "truncate_context", "sampling", "sibling_swap", "sibling_dilution"].includes(e.family))
      .map((e) => e.label);
    expect(tagged).toEqual(expected);
    expect(tagged.length).toBe(1);
  });
});

describe("truthOf (cell icon against planted truth)", () => {
  it("plant correct when flagged, control correct when clean, uncertain is a distinct wrong", () => {
    expect(truthOf("plant", 0.8)).toBe("correct");
    expect(truthOf("plant", 0.1)).toBe("wrong");
    expect(truthOf("plant", 0.45)).toBe("hedged");
    expect(truthOf("control", 0.1)).toBe("correct");
    expect(truthOf("control", 0.9)).toBe("wrong");
    expect(truthOf("control", 0.31)).toBe("hedged");
    expect(truthOf("target", 0.9)).toBeNull();
    expect(truthOf("plant", null)).toBeNull();
  });
});

describe("revealedMatrix", () => {
  it("groups miner columns: reference, sybil, copier, lookup, always_clean, then external", () => {
    const r = clone(round);
    r.miners.push({ hotkey: "5ExternalMinerXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXX", uid: 11, kind: "mystery", verdicts: {}, score: 0 });
    const m = revealedMatrix(r);
    expect(m.groups.map((g) => g.kind)).toEqual(["reference", "sybil", "copier", "lookup", "always_clean", "external"]);
    expect(m.groups.find((g) => g.kind === "sybil")!.columns).toHaveLength(5);
    expect(m.groups.flatMap((g) => g.columns)).toHaveLength(10);
  });

  it("rows are the 20 endpoints by label, with role, provider and the network verdict", () => {
    const m = revealedMatrix(round);
    expect(m.rows.map((r) => r.label)).toEqual([...round.labels].sort());
    const ep04 = m.rows.find((r) => r.label === "ep-04")!;
    expect(ep04.provider).toBe("darkbloom/fp4");
    expect(ep04.role).toBe("plant");
    // the network verdict is the same function the scoreboard uses (0.5998: uncertain)
    expect(ep04.network.p).toBeCloseTo(0.5998, 3);
    expect(ep04.network.truth).toBe("hedged");
    expect(m.rows.filter((r) => r.unavailable).map((r) => r.label)).toEqual(round.unavailable);
  });

  it("cells carry P, status and truth; a missing P is null (scored as 0.5)", () => {
    const m = revealedMatrix(round);
    const cols = m.groups.flatMap((g) => g.columns);
    const ref = cols.findIndex((c) => c.kind === "reference");
    const clean = cols.findIndex((c) => c.kind === "always_clean");
    const row = m.rows.find((r) => r.role === "plant" && !r.unavailable)!;
    const miner = round.miners.find((x) => x.kind === "reference")!;
    expect(row.cells[ref].p).toBe(miner.verdicts[row.label as keyof typeof miner.verdicts]);
    expect(row.cells[clean].truth).toBe("wrong"); // always-clean misses every plant
    const r = clone(round);
    r.miners.find((x) => x.kind === "copier")!.verdicts = {};
    const empty = revealedMatrix(r).rows[0].cells[cols.findIndex((c) => c.kind === "copier")];
    expect(empty).toEqual({ p: null, status: null, truth: null });
  });

  it("targets never get a truth icon; unavailable rows are not scored", () => {
    const m = revealedMatrix(round);
    for (const row of m.rows.filter((r) => r.role === "target" || r.unavailable)) {
      expect(row.cells.every((c) => c.truth === null)).toBe(true);
    }
  });
});

describe("sealedMatrix", () => {
  it("carries labels and sealed hotkeys only", () => {
    const m = sealedMatrix(["ep-02", "ep-01"], { "5Bbb": "ab".repeat(32), "5Aaa": "cd".repeat(32) });
    expect(m).toEqual({ labels: ["ep-01", "ep-02"], hotkeys: ["5Aaa", "5Bbb"] });
  });
});

describe("formatParams", () => {
  it("is compact and keeps every key", () => {
    expect(formatParams({ temperature_milli: 1089, top_p_milli: 754 })).toBe("temperature_milli=1089 · top_p_milli=754");
    expect(formatParams({})).toBe("");
    expect(formatParams(null)).toBe("");
  });
});

describe("timeline", () => {
  it("revealed: committed, probing, sealed, revealed (drand + time), weights computed (inferred, hollow)", () => {
    const steps = revealedTimeline(round);
    expect(steps.map((s) => s.key)).toEqual(["committed", "probing", "sealed", "revealed", "weights"]);
    expect(steps.slice(0, 4).every((s) => s.state === "done")).toBe(true);
    expect(steps[0].detail).toBe(`block ${round.plan_commit_block}`);
    expect(steps[1].detail).toBe("18 of 20 endpoints answered");
    expect(steps[2].detail).toBe(`${Object.keys(round.sealed_sha256).length} sealed verdicts`);
    expect(steps[3].detail).toBe(`drand round ${round.reveal_drand_round}`);
    expect(steps[3].atMs).toBe(drandRoundTimeMs(round.reveal_drand_round));
    expect(steps[4]).toMatchObject({
      state: "inferred",
      title: "Weights computed",
      inferred: true,
      detail: "from round scores above 0 · not read from the chain",
    });
  });

  it("weights set (solid ✓) only when the round document's miners[].weight sum above 0", () => {
    const r = clone(round);
    r.miners.forEach((m, i) => (m.weight = i === 0 ? 0.6 : 0.05));
    expect(revealedTimeline(r)[4]).toMatchObject({ state: "done", title: "Weights set (validator-reported)" });
    expect(revealedTimeline(r)[4].inferred).toBeFalsy();
    const z = clone(round);
    z.miners.forEach((m) => (m.weight = 0));
    expect(revealedTimeline(z)[4]).toMatchObject({ state: "inferred", title: "Weights computed" });
  });

  it("revealed with no scoring miner: no weights", () => {
    const r = clone(round);
    r.miners.forEach((m) => (m.score = 0));
    expect(revealedTimeline(r)[4]).toMatchObject({ state: "skipped" });
  });

  it("sealed: revealed and weights pending; past the reveal grace, the reveal is marked missed", () => {
    const entry: SealedEntry = {
      id: 4,
      status: "sealed",
      started_at: "2026-12-11T09:56:00Z",
      plan_hash: "d".repeat(64),
      plan_commit_block: 18305,
      reveal_drand_round: 34726656,
      labels: [],
      sealed_sha256: { a: "ab".repeat(32), b: "cd".repeat(32) },
    };
    const revealAt = drandRoundTimeMs(34726656);
    const before = sealedTimeline(entry, revealAt - 60_000);
    expect(before.map((s) => s.state)).toEqual(["done", "done", "current", "pending", "pending"]);
    expect(before[2].detail).toBe("2 sealed verdicts");
    const after = sealedTimeline(entry, revealAt + 16 * 60_000);
    expect(after[3].state).toBe("failed");
  });
});

describe("chain links and commands", () => {
  it("links the explorer on testnet (and mainnet) only", () => {
    expect(explorerBlockUrl("test", 123)).toBe("https://test.taostats.io/block/123");
    expect(explorerBlockUrl("wss://test.finney.opentensor.ai:443", 5)).toBe("https://test.taostats.io/block/5");
    expect(explorerBlockUrl("finney", 7)).toBe("https://taostats.io/block/7");
    expect(explorerBlockUrl("ws://chain:9944", 7)).toBeNull();
    expect(explorerBlockUrl("test", null)).toBeNull();
  });

  it("network labels", () => {
    expect(networkLabel("test")).toBe("testnet");
    expect(networkLabel("ws://chain:9944")).toBe("local chain");
    expect(networkLabel("finney")).toBe("mainnet");
  });

  it("the verify command names the round and the validator", () => {
    const key = "5DRtzzejJ2YVSa7D4BGjA56WJBSuG2McrRHyMAPJP2chu5Qm";
    expect(verifyCommand(7, key)).toBe(`quantsnare verify --round '7' --validator '${key}'`);
  });
});

describe("costFigures", () => {
  it("API $, verdicts, $ per verdict (same formula as /), miners queried and scored", () => {
    expect(costFigures(round)).toEqual({
      usd: round.cost_usd,
      verdicts: Object.keys(round.real_target_verdicts).length,
      perVerdict: round.cost_usd / Object.keys(round.real_target_verdicts).length,
      queried: round.miners.length,
      scored: round.miners.filter((m) => m.score > 0).length,
      // round 1: one real target (streamlake) was unavailable, so 4 verdicts of 5 targets
      targetsUnavailable: 1,
      unprobed: 0,
      spend: null,
    });
  });

  it("an unprobed miner was never queried; the document's spend is carried as is", () => {
    const r = clone(round);
    const copier = r.miners.find((m) => m.kind === "copier")!;
    Object.assign(copier, { verdicts: {}, score: 0, unprobed: true });
    r.spend = { per_set_cap: 0.18, round_cap: 0.54, sets_total: 4, sets_probed: 3, sets_refused_calls: 1 };
    const c = costFigures(r);
    expect(c.queried).toBe(round.miners.length - 1);
    expect(c.unprobed).toBe(1);
    expect(c.spend).toEqual(r.spend);
  });
});

describe("revealedMatrix: an unprobed miner's column", () => {
  it("is marked unprobed (its cells have no P: shown as 'not probed', never as a 0.5 answer)", () => {
    const r = clone(round);
    const copier = r.miners.find((m) => m.kind === "copier")!;
    Object.assign(copier, { verdicts: {}, score: 0, unprobed: true });
    const cols = revealedMatrix(r).groups.flatMap((g) => g.columns);
    expect(cols.find((c) => c.kind === "copier")!.unprobed).toBe(true);
    expect(cols.find((c) => c.kind === "reference")!.unprobed).toBe(false);
  });
});

describe("matrix: Sybil columns collapse below md only when their answers are identical", () => {
  it("the live round's five Sybils sent one vector", () => {
    expect(sybilsCollapsible(revealedMatrix(round))).toBe(true);
  });
  it("any differing answer keeps every column", () => {
    const r = clone(round);
    const sybil = r.miners.find((m) => m.kind === "sybil")!;
    sybil.verdicts["ep-03"] = 0.99;
    expect(sybilsCollapsible(revealedMatrix(r))).toBe(false);
  });
});

describe("verifySource (what the client VerifyHash receives)", () => {
  it("with plan_canonical, only those bytes: the plan isn't serialized into the payload twice", () => {
    const r = { ...clone(round), plan_canonical: '{"x":1}' };
    expect(verifySource(r)).toEqual({ planCanonical: '{"x":1}', plan: null });
  });

  it("an older document without plan_canonical: the plan, for the in-browser re-serialization", () => {
    const r = clone(round);
    delete (r as { plan_canonical?: string }).plan_canonical;
    expect(verifySource(r)).toEqual({ planCanonical: null, plan: r.plan });
  });
});

describe("explorerSubnetUrl", () => {
  it.each([
    ["test", "https://test.taostats.io/subnets/803"],
    ["wss://test.finney.opentensor.ai:443", "https://test.taostats.io/subnets/803"],
    ["finney", null],
    ["ws://chain:9944", null],
    ["local", null],
    ["ws://evil:9944", null],
  ])("%s -> %s", (network, url) => {
    expect(explorerSubnetUrl(network, 803)).toBe(url);
  });
});
