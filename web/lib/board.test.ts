import { describe, expect, it } from "vitest";
import indexFixture from "./fixtures/index.json";
import roundFixture from "./fixtures/round-1-revealed.json";
import verdictsFixture from "./fixtures/verdicts-latest.json";
import {
  costPerVerdict,
  effectiveClock,
  isRecentReveal,
  railValues,
  heroFigures,
  incentiveShares,
  indexIsStale,
  knownTruthRows,
  networkVerdicts,
  pooledHeadline,
  roundClock,
  stripModel,
  truthOutcome,
  verdictRows,
  caughtCount,
  closestCall,
  offGradeControls,
  roleCounts,
  weightsReported,
} from "./board";
import { drandRoundTimeMs } from "./drand";
import type { IndexEntry, PublicIndex, RevealedRound, Scoreboard, SealedEntry } from "./schema";

const clone = <T>(x: T): T => JSON.parse(JSON.stringify(x));
const ROUND = roundFixture as unknown as RevealedRound;
const H = (caught: number, fa: number, n_plants = 10, n_controls = 4) => ({
  caught_pct: caught,
  false_accusation_pct: fa,
  n_plants,
  n_controls,
});

function index(rounds: IndexEntry[], extra: Partial<PublicIndex> = {}): PublicIndex {
  return { ...(clone(indexFixture) as unknown as PublicIndex), rounds, ...extra };
}

const revealed = (id: number, headline: ReturnType<typeof H> | null, cost = 0.02): IndexEntry =>
  headline
    ? { id, status: "revealed", started_at: "2026-12-11T07:13:31Z", headline, cost_usd: cost }
    : { id, status: "revealed", started_at: "2026-12-11T07:13:31Z", headline: null, cost_usd: cost, no_valid_verdicts: true };

function board(over: Partial<Scoreboard> = {}): Scoreboard {
  const idx = (over.index ?? clone(indexFixture)) as PublicIndex;
  const payload = JSON.parse(verdictsFixture.payload_json);
  return {
    index: idx,
    status: idx.status,
    localChain: true,
    headline: idx.headline,
    latestRevealed: clone(ROUND),
    inProgress: null,
    noHeadline: false,
    verdicts: {
      payloadJson: verdictsFixture.payload_json,
      signatureHex: verdictsFixture.signature_hex,
      validatorSs58: verdictsFixture.validator_ss58,
      payload,
    },
    ...over,
  };
}

/** Every round counts: the chain filter itself is lib/scope.test.ts. */
const ALL: ReadonlySet<number> = new Set(Array.from({ length: 100 }, (_, i) => i));

describe("hero numbers", () => {
  it("uses the latest revealed round with a valid headline", () => {
    const hero = heroFigures(index([revealed(3, H(80, 25)), revealed(2, H(90, 0)), revealed(1, H(70, 0))]), ALL);
    expect(hero?.entry.id).toBe(3);
    expect(hero?.fallbackFrom).toBeNull();
  });

  it("a no_valid_verdicts round never shows as 0%: the hero falls back and says so", () => {
    const hero = heroFigures(
      index([{ id: 5, status: "failed", started_at: "x" }, revealed(4, null), revealed(3, H(80, 25))]), ALL);
    expect(hero?.entry.id).toBe(3);
    expect(hero?.fallbackFrom).toBe(4);
  });

  it("is null before any valid headline", () => {
    expect(heroFigures(index([revealed(1, null)]), ALL)).toBeNull();
    expect(heroFigures(index([]), ALL)).toBeNull();
  });

  it("pools caught over plants and false accusations over controls, valid rounds only", () => {
    const pooled = pooledHeadline(
      index([revealed(3, H(80, 25, 10, 4)), revealed(2, null), revealed(1, H(100, 0, 5, 2))]), ALL);
    // caught = (80*10 + 100*5) / 15 = 86.67; false = (25*4 + 0*2) / 6 = 16.67
    expect(pooled?.rounds).toBe(2);
    expect(pooled?.caughtPct).toBeCloseTo(86.6667, 3);
    expect(pooled?.falseAccusationPct).toBeCloseTo(16.6667, 3);
  });

  it("pooled is null without valid rounds and guards zero denominators", () => {
    expect(pooledHeadline(index([revealed(1, null)]), ALL)).toBeNull();
    const p = pooledHeadline(index([revealed(1, H(0, 0, 0, 0))]), ALL);
    expect(p).toEqual({ caughtPct: 0, falseAccusationPct: 0, caught: 0, plants: 0, rounds: 1 });
  });

  it("$ per verdict = cost_usd / real-target verdicts", () => {
    // live round 1: $0.024515 over 4 real-target verdicts
    expect(costPerVerdict(ROUND)).toBeCloseTo(0.00612875, 10);
    expect(costPerVerdict({ ...ROUND, real_target_verdicts: {} })).toBeNull();
  });
});

describe("network verdicts", () => {
  it("score-weighted mean p of scoring miners reproduces the validator headline", () => {
    const nv = networkVerdicts(ROUND);
    const plants = ROUND.plan.endpoints.filter((e) => e.role === "plant" && !ROUND.unavailable.includes(e.label));
    const controls = ROUND.plan.endpoints.filter((e) => e.role === "control" && !ROUND.unavailable.includes(e.label));
    const caught = plants.filter((e) => nv[e.label].status === "flagged").length;
    const accused = controls.filter((e) => nv[e.label].status === "flagged").length;
    expect((100 * caught) / plants.length).toBe(ROUND.headline!.caught_pct);
    expect((100 * accused) / controls.length).toBe(ROUND.headline!.false_accusation_pct);
  });

  it("matches the validator's real_target_verdicts for targets", () => {
    const nv = networkVerdicts(ROUND);
    // ep-05 is the nebius/fp4 target
    expect(nv["ep-05"].p).toBeCloseTo(ROUND.real_target_verdicts["nebius/fp4"], 3);
    // 6 scoring miners (reference + 5 sybils) gave a p
    expect(nv["ep-05"].agreement).toBe(6);
  });

  it("marks unavailable labels and labels no scoring miner covered", () => {
    const r = clone(ROUND);
    r.miners = r.miners.map((m) => ({ ...m, score: 0 }));
    const nv = networkVerdicts(r);
    expect(nv["ep-01"].status).toBe("unavailable");
    expect(nv["ep-03"].status).toBeNull();
    expect(nv["ep-03"].p).toBeNull();
  });

  it("weights by score: a higher-scoring miner pulls the mean", () => {
    const r = clone(ROUND);
    r.unavailable = [];
    r.miners = [
      { hotkey: "a", uid: 1, kind: "reference", verdicts: { "ep-03": 0.9 }, score: 3 },
      { hotkey: "b", uid: 2, kind: "sybil", verdicts: { "ep-03": 0.1 }, score: 1 },
      { hotkey: "c", uid: 3, kind: "copier", verdicts: { "ep-03": 0 }, score: 0 },
    ];
    const v = networkVerdicts(r)["ep-03"];
    expect(v.p).toBeCloseTo(0.7, 10);
    expect(v.status).toBe("flagged");
    expect(v.agreement).toBe(2);
  });

  it("truth outcome: plants should be flagged, controls clean, targets have no truth", () => {
    expect(truthOutcome("plant", "flagged")).toBe("correct");
    expect(truthOutcome("plant", "uncertain")).toBe("wrong");
    expect(truthOutcome("control", "clean")).toBe("correct");
    expect(truthOutcome("control", "flagged")).toBe("wrong");
    expect(truthOutcome("target", "flagged")).toBeNull();
    expect(truthOutcome("plant", null)).toBeNull();
  });
});

describe("endpoint strip and round clock", () => {
  const NOW = Date.parse("2026-12-11T10:00:00Z");
  const sealedEntry = (id: number, revealAtMs: number): SealedEntry => ({
    id,
    status: "sealed",
    started_at: "2026-12-11T09:50:00Z",
    plan_hash: "a".repeat(64),
    plan_commit_block: 17000,
    reveal_drand_round: Math.round((revealAtMs / 1000 - 1692803367) / 3) + 1,
    labels: Array.from({ length: 20 }, (_, i) => `ep-${String(i + 1).padStart(2, "0")}`),
    sealed_sha256: {},
  });

  it("a sealed newest round: 20 sealed tiles and a countdown to the drand reveal", () => {
    const entry = sealedEntry(2, NOW + 133_000);
    const sb = board({ index: index([entry, revealed(1, H(90, 0))]), inProgress: entry });
    const clock = roundClock(sb, NOW);
    expect(clock.kind).toBe("sealed");
    if (clock.kind === "sealed") expect(clock.revealAtMs).toBe(drandRoundTimeMs(entry.reveal_drand_round!));
    const strip = stripModel(sb, clock);
    expect(strip.mode).toBe("sealed");
    expect(strip.roundId).toBe(2);
    expect(strip.tiles).toHaveLength(20);
    expect(strip.tiles.every((t) => t.state === "sealed")).toBe(true);
  });

  it("a sealed round 15+ min past its reveal time didn't reveal: show the latest revealed round", () => {
    const entry = sealedEntry(2, NOW - 16 * 60_000);
    const sb = board({ index: index([entry, revealed(1, H(90, 0))]), inProgress: entry });
    const clock = roundClock(sb, NOW);
    expect(clock).toEqual({ kind: "no_reveal", roundId: 2 });
    const strip = stripModel(sb, clock);
    expect(strip.mode).toBe("revealed");
    expect(strip.roundId).toBe(1);
  });

  it("still in the 15-minute grace window: in progress (the client shows revealing…)", () => {
    const entry = sealedEntry(2, NOW - 5 * 60_000);
    const sb = board({ index: index([entry, revealed(1, H(90, 0))]), inProgress: entry });
    expect(roundClock(sb, NOW).kind).toBe("sealed");
  });

  it("a failed newest round: the latest revealed round with a 'did not complete' note", () => {
    const sb = board({ index: index([{ id: 2, status: "failed", started_at: "x" }, revealed(1, H(90, 0))]) });
    const clock = roundClock(sb, NOW);
    expect(clock).toEqual({ kind: "did_not_complete", roundId: 2 });
    expect(stripModel(sb, clock).roundId).toBe(1);
  });

  it.each([
    ["beacon_unreachable", "the drand beacon couldn't be reached"],
    ["validator_offline", "the validator lost its connection"],
    ["provider_unreachable", "OpenRouter couldn't be reached"],
    ["too_late_to_seal", "it ran out of time to seal verdicts"],
    ["too_few_scorable", "too few endpoints could be tested to score fairly"],
    ["disk_full", undefined],
    ["constructor", undefined],
  ])("a failed newest round for %s: the clock carries only our own words", (reason, why) => {
    const sb = board({ index: index([{ id: 2, status: "failed", started_at: "x", reason }, revealed(1, H(90, 0))]) });
    expect(roundClock(sb, NOW)).toStrictEqual({ kind: "did_not_complete", roundId: 2, ...(why && { why }) });
  });

  it("revealed tiles carry provider, role, network verdict and truth; unavailable stays unavailable", () => {
    const sb = board();
    const clock = roundClock(sb, NOW);
    expect(clock.kind).toBe("revealed");
    const strip = stripModel(sb, clock);
    expect(strip.mode).toBe("revealed");
    expect(strip.tiles.map((t) => t.label)).toEqual([...ROUND.labels].sort());
    const t4 = strip.tiles.find((t) => t.label === "ep-04")!;
    expect(t4).toMatchObject({ state: "revealed", provider: "darkbloom/fp4", role: "plant" });
    const t1 = strip.tiles.find((t) => t.label === "ep-01")!;
    expect(t1).toMatchObject({ state: "unavailable", provider: "streamlake", role: "control" });
    const t5 = strip.tiles.find((t) => t.label === "ep-05")!;
    expect(t5).toMatchObject({ state: "revealed", role: "target", truth: null });
  });

  it("no data: 20 hatched placeholders", () => {
    const sb = board({ index: index([]), latestRevealed: null });
    const clock = roundClock(sb, NOW);
    expect(clock.kind).toBe("none");
    const strip = stripModel(sb, clock);
    expect(strip.mode).toBe("empty");
    expect(strip.tiles).toHaveLength(20);
  });

  it("index older than 2 x round spacing (12 h) is stale; a healthy 6 h cycle never is", () => {
    expect(indexIsStale(index([], { updated_at: "2026-12-10T21:59:00Z" }), NOW)).toBe(true);
    expect(indexIsStale(index([], { updated_at: "2026-12-10T22:01:00Z" }), NOW)).toBe(false);
    expect(indexIsStale(index([], { updated_at: "2026-12-11T03:45:00Z" }), NOW)).toBe(false); // 6 h 15 min
  });
});

describe("tables", () => {
  it("verdict rows come from the signed list, with declared precision, agreement and miners", () => {
    const rows = verdictRows(board());
    expect(rows.map((r) => r.slug)).toEqual(["alibaba", "nebius/fp4", "parasail/fp8", "primeintellect/flex"]);
    const nebius = rows.find((r) => r.slug === "nebius/fp4")!;
    expect(nebius.status).toBe("uncertain");
    expect(nebius.declared).toBe("fp4");
    expect(nebius.agreement).toEqual({ n: 6, of: 9 });
    expect(nebius.auditedAt).toBe(ROUND.started_at);
    expect(nebius.miners[0]).toMatchObject({ kind: "reference", p: 0.307 });
    expect(nebius.miners.length).toBe(ROUND.miners.length);
  });

  it("uses the signed status, not p", () => {
    const sb = board();
    sb.verdicts!.payload.verdicts = [{ provider_slug: "alibaba", p: 0.6, status: "uncertain" }];
    expect(verdictRows(sb)[0].status).toBe("uncertain");
  });

  it("known-truth rows: declared-fp4 targets with the network verdict", () => {
    const rows = knownTruthRows(ROUND);
    expect(rows).toEqual([
      { slug: "nebius/fp4", declared: "fp4", p: ROUND.real_target_verdicts["nebius/fp4"], status: "uncertain", flagged: false },
    ]);
    const r = clone(ROUND);
    r.plan.endpoints = r.plan.endpoints.filter((e) => !/fp4/.test(e.declared_quant) || e.role !== "target");
    expect(knownTruthRows(r)).toEqual([]);
  });

  it("incentive shares: the last recorded round per kind; null when nothing is recorded", () => {
    expect(incentiveShares(index([], { incentive: {} }), ALL)).toBeNull(); // nothing recorded
    expect(incentiveShares(index([]), ALL)).toEqual({ roundId: 1, rows: [] }); // recorded, all zero
    const shares = incentiveShares(
      index([], {
        incentive: {
          sybil: [{ round_id: 1, value: 0.1 }, { round_id: 2, value: 0.3 }],
          reference: [{ round_id: 1, value: 0.5 }, { round_id: 2, value: 0.6 }],
          lookup: [{ round_id: 2, value: 0.1 }],
        },
      }), ALL);
    expect(shares?.roundId).toBe(2);
    expect(shares?.rows.map((r) => [r.kind, r.share.toFixed(3)])).toEqual([
      ["reference", "0.600"],
      ["sybil", "0.300"],
      ["lookup", "0.100"],
    ]);
  });
});

describe("fix round 1", () => {
  const NOW = Date.parse("2026-12-11T10:00:00Z");

  it("a revealed strip carries its reveal time (drand) so the flip can be gated", () => {
    const sb = board();
    const strip = stripModel(sb, roundClock(sb, NOW));
    expect(strip.revealedAtMs).toBe(drandRoundTimeMs(ROUND.reveal_drand_round));
  });

  it("isRecentReveal: only within 15 min of the reveal", () => {
    const at = Date.parse("2026-12-11T07:18:15Z");
    expect(isRecentReveal(at, at + 60_000)).toBe(true);
    expect(isRecentReveal(at, at + 15 * 60_000 + 1)).toBe(false);
    expect(isRecentReveal(at, at - 1000)).toBe(true); // clock skew: not yet past
    expect(isRecentReveal(null, at)).toBe(false);
  });

  it("a paused newest round is 'paused', not 'did not complete'", () => {
    const sb = board({ index: index([{ id: 2, status: "paused_credit", started_at: "x" }, revealed(1, H(90, 0))]) });
    expect(roundClock(sb, NOW)).toEqual({ kind: "paused", roundId: 2 });
    expect(stripModel(sb, roundClock(sb, NOW)).roundId).toBe(1);
  });

  it("effectiveClock re-derives 'didn't reveal' from the embedded reveal time (client, no fetch)", () => {
    const revealAtMs = NOW;
    const sealed = { kind: "sealed", roundId: 4, revealAtMs } as const;
    expect(effectiveClock(sealed, NOW + 14 * 60_000)).toBe(sealed);
    expect(effectiveClock(sealed, NOW + 16 * 60_000)).toEqual({ kind: "no_reveal", roundId: 4 });
    expect(effectiveClock({ kind: "sealed", roundId: 4, revealAtMs: null }, NOW + 99 * 60_000).kind).toBe("sealed");
    const revealedClock = { kind: "revealed", roundId: 3, startedAt: "x" } as const;
    expect(effectiveClock(revealedClock, NOW)).toBe(revealedClock);
  });

  it("a label missing from the plan of a revealed round is 'no data', never sealed", () => {
    const r = clone(ROUND);
    r.plan.endpoints = r.plan.endpoints.filter((e) => e.label !== "ep-07");
    const sb = board({ latestRevealed: r });
    const t = stripModel(sb, roundClock(sb, NOW)).tiles.find((x) => x.label === "ep-07");
    expect(t).toEqual({ label: "ep-07", state: "nodata" });
  });

  it("revealed rounds listed but the latest document unreadable: 'missing', not the first-round empty state", () => {
    const sb = board({ latestRevealed: null });
    const strip = stripModel(sb, roundClock(sb, NOW));
    expect(strip.mode).toBe("missing");
    expect(strip.roundId).toBe(1);
  });

  it("rail: a revealed round with no scoring miners sets no weights", () => {
    const r = clone(ROUND);
    r.miners = r.miners.map((m) => ({ ...m, score: 0 }));
    const sb = board({ latestRevealed: r });
    expect(railValues(sb, roundClock(sb, NOW))?.weights).toBe("none");
    expect(railValues(board(), roundClock(board(), NOW))?.weights).toBe("computed");
  });
});

describe("UI gate 1 (pass A)", () => {
  const NOW = Date.parse("2026-12-11T10:00:00Z");

  it("hero fraction: caught plants out of planted, from the headline", () => {
    expect(caughtCount(H(90, 0, 10, 4))).toEqual({ caught: 9, of: 10 });
    expect(caughtCount(H(86.66666, 0, 15, 4))).toEqual({ caught: 13, of: 15 });
  });

  it("pooled headline also carries the pooled plant counts", () => {
    const p = pooledHeadline(index([revealed(3, H(80, 25, 10, 4)), revealed(2, H(100, 0, 5, 2))]), ALL);
    expect(p).toMatchObject({ caught: 13, plants: 15, rounds: 2 });
  });

  it("off-grade controls: available controls declaring anything but fp16/bf16/fp8, one per slug", () => {
    // live round 1: ep-06 and ep-07 are nebius/fp4 controls; ep-01 (streamlake, unknown) was unavailable
    expect(offGradeControls(ROUND)).toEqual({ roundId: 1, controls: [{ slug: "nebius/fp4", declared: "fp4" }] });
    const r = clone(ROUND);
    for (const e of r.plan.endpoints) if (e.role === "control") e.declared_quant = "BF16";
    expect(offGradeControls(r)).toBeNull();
    const u = clone(ROUND);
    u.unavailable = [];
    expect(offGradeControls(u)?.controls.map((c) => c.slug)).toEqual(["streamlake", "nebius/fp4"]);
  });

  it("role counts: planned and unavailable per role", () => {
    expect(roleCounts(ROUND)).toEqual({
      target: { planned: 5, unavailable: 1 },
      control: { planned: 5, unavailable: 1 },
      plant: { planned: 10, unavailable: 0 },
    });
  });

  it("closest call: the highest P on the signed list that isn't flagged", () => {
    expect(closestCall(verdictRows(board()))).toMatchObject({ slug: "alibaba", p: 0.5453, status: "uncertain" });
    expect(closestCall([])).toBeNull();
  });

  it("agreement: miners whose own P lands in the network's band, of every miner queried", () => {
    const rows = verdictRows(board());
    const by = (s: string) => rows.find((r) => r.slug === s)!.agreement;
    // alibaba is uncertain: only the reference detector (0.468) says so; 5 Sybils say 0.628 (flagged)
    expect(by("alibaba")).toEqual({ n: 1, of: 9 });
    expect(by("nebius/fp4")).toEqual({ n: 6, of: 9 });
    expect(by("parasail/fp8")).toEqual({ n: 9, of: 9 });
  });

  it("agreement: an unprobed miner was not queried, so it is in neither count", () => {
    const r = clone(ROUND);
    Object.assign(r.miners.find((m) => m.kind === "always_clean")!, { verdicts: {}, score: 0, unprobed: true });
    const rows = verdictRows(board({ latestRevealed: r }));
    expect(rows.find((x) => x.slug === "parasail/fp8")!.agreement).toEqual({ n: 8, of: 8 });
  });

  it("verdict rows use the signed list's own round when the latest revealed round is newer", () => {
    const newer = clone(ROUND);
    newer.id = 2;
    const sb = board({ latestRevealed: newer });
    expect(verdictRows(sb)[0].declared).toBeNull();
    const rows = verdictRows(sb, clone(ROUND));
    expect(rows.find((r) => r.slug === "nebius/fp4")).toMatchObject({ declared: "fp4", agreement: { n: 6, of: 9 } });
  });

  it("weights: set only when the validator reported weights summing above 0; else computed from scores", () => {
    expect(weightsReported(ROUND)).toBe(false); // the live round predates miners[].weight
    const r = clone(ROUND);
    r.miners.forEach((m, i) => (m.weight = i === 0 ? 1 : 0));
    expect(weightsReported(r)).toBe(true);
    const z = clone(ROUND);
    z.miners.forEach((m) => (m.weight = 0));
    expect(weightsReported(z)).toBe(false);
    expect(railValues(board(), roundClock(board(), NOW))?.weights).toBe("computed");
    const sb = board({ latestRevealed: r });
    expect(railValues(sb, roundClock(sb, NOW))?.weights).toBe("set");
  });
});
