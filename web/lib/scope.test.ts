import { describe, expect, it } from "vitest";
import { heroFigures, incentiveShares, pooledHeadline } from "./board";
import { chartSeries, seriesOn } from "./miners";
import type { PublicIndex, RoundChain } from "./schema";
import { chainScope, roundRange, roundsPhrase } from "./scope";

const local: RoundChain = { network: "ws://chain:9944", netuid: 2 };
const testnet: RoundChain = { network: "test", netuid: 803 };
const H = (caught_pct: number) => ({ caught_pct, false_accusation_pct: 0, n_plants: 10, n_controls: 5 });

function index(chain: RoundChain, ids: number[]): PublicIndex {
  return {
    status: "running",
    ...chain,
    headline: null,
    updated_at: "2026-12-28T00:00:00Z",
    rounds: ids.map((id) => ({ id, status: "revealed" as const, started_at: "x", headline: H(id * 10), cost_usd: 0.02 })),
    incentive: { reference: ids.map((id) => ({ round_id: id, value: id / 10 })) },
  };
}
const chainsOf = (ids: number[], of: (id: number) => RoundChain) => Object.fromEntries(ids.map((id) => [id, of(id)]));
const IDS = [4, 3, 2, 1];

describe("chainScope: the one filter behind every count on /, /judge and /miners", () => {
  it("testnet only: everything counts, no history", () => {
    const s = chainScope(index(testnet, IDS), chainsOf(IDS, () => testnet));
    expect([...s.current].sort()).toEqual([1, 2, 3, 4]);
    expect(s.local).toEqual([]);
    expect(s.chain).toBe("testnet");
  });

  it("local only: the local rounds are the current ones, not history", () => {
    const s = chainScope(index(local, IDS), chainsOf(IDS, () => local));
    expect([...s.current].sort()).toEqual([1, 2, 3, 4]);
    expect(s.local).toEqual([]);
    expect(s.chain).toBe("local chain");
  });

  it("mixed: pooled, hero and incentive figures use testnet rounds; local ones are history", () => {
    const idx = index(testnet, IDS);
    const s = chainScope(idx, chainsOf(IDS, (id) => (id < 3 ? local : testnet)));
    expect(s.local).toEqual([1, 2]);
    expect(pooledHeadline(idx, s.current)).toMatchObject({ rounds: 2, caught: 7, plants: 20 });
    expect(pooledHeadline(idx, new Set(s.local))).toMatchObject({ rounds: 2, caught: 3, plants: 20 });
    expect(heroFigures(idx, new Set([1, 2]))?.entry.id).toBe(2);
    expect(incentiveShares(idx, new Set([1, 2]))?.roundId).toBe(2);
  });

  it("another netuid on the same network doesn't count, and an unread round is claimed for neither", () => {
    const s = chainScope(index(testnet, IDS), { 4: testnet, 3: { network: "test", netuid: 417 }, 1: local });
    expect([...s.current]).toEqual([4]);
    expect(s.local).toEqual([1]);
  });

  it("words: the adjective and the range follow the data", () => {
    expect(roundsPhrase(1, "testnet")).toBe("1 testnet round");
    expect(roundsPhrase(9, "local chain", "scored")).toBe("9 scored local-chain rounds");
    expect(roundRange([1, 2, 3, 5], new Set([11]))).toBe("Rounds 1–5");
    expect(roundRange([7], new Set())).toBe("Round 7");
    expect(roundRange([1, 2, 5], new Set([3]))).toBe("Rounds 1–2, 5");
  });
});

describe("chartSeries: no point that could sit unmarked on the wrong side of a switch", () => {
  const series = [{ kind: "reference", points: [1, 2, 3, 4, 5].map((id) => ({ round_id: id, value: 0.1 })) }];
  const ids = (s: typeof series) => s[0].points.map((p) => p.round_id);

  it("drops points older than the index window that have no document", () => {
    expect(ids(chartSeries(series, index(testnet, [5, 4, 3]), chainsOf([3, 4, 5], () => testnet)))).toEqual([3, 4, 5]);
  });

  it("drops an unread round between the two chains, keeps one inside a chain", () => {
    const idx = index(testnet, [5, 4, 3, 2, 1]);
    expect(ids(chartSeries(series, idx, { 1: local, 2: local, 4: testnet, 5: testnet }))).toEqual([1, 2, 4, 5]);
    expect(ids(chartSeries(series, idx, { 1: testnet, 2: testnet, 4: testnet, 5: testnet }))).toEqual([1, 2, 3, 4, 5]);
  });

  it("seriesOn keeps only the given rounds", () => {
    expect(ids(seriesOn(series, new Set([4, 5])))).toEqual([4, 5]);
  });
});
