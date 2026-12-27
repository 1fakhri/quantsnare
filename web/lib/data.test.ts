import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import indexFixture from "./fixtures/index.json";
import roundFixture from "./fixtures/round-1-revealed.json";
import verdictsFixture from "./fixtures/verdicts-latest.json";
import { canonicalJson } from "./canonical";
import {
  FeedUnavailableError,
  forgetFeedFailures,
  getIncentiveSeries,
  getMinersView,
  MINERS_LOOKBACK_ROUNDS,
  getLatestRound,
  getRound,
  findKnownTruth,
  getRevealedRound,
  getRoundView,
  getScoreboard,
  lookupRound,
  makeFeed,
} from "./data";
import { nextCache } from "@/test/nextCache";

const BASE = "https://store.public.blob.vercel-storage.com";
type Docs = Record<string, unknown>;

let fetchMock: ReturnType<typeof vi.fn>;
let warn: ReturnType<typeof vi.spyOn>;

function serve(docs: Docs, status: Record<string, number> = {}) {
  fetchMock = vi.fn(async (url: string) => {
    const path = url.slice(BASE.length + 1);
    if (status[path]) return new Response("boom", { status: status[path] });
    if (!(path in docs)) return new Response("not found", { status: 404 });
    const body = docs[path];
    return new Response(typeof body === "string" ? body : JSON.stringify(body), { status: 200 });
  });
  vi.stubGlobal("fetch", fetchMock);
}

const clone = <T>(x: T): T => JSON.parse(JSON.stringify(x));
const urls = () => fetchMock.mock.calls.map((c) => String(c[0]).slice(BASE.length + 1));
const optsFor = (path: string) =>
  fetchMock.mock.calls.find((c) => String(c[0]).endsWith(`/${path}`))?.[1] as RequestInit & {
    next: { tags: string[]; revalidate: number };
  };

const ALL: Docs = {
  "index.json": indexFixture,
  "rounds/1.json": roundFixture,
  "verdicts/latest.json": verdictsFixture,
};

beforeEach(() => {
  vi.stubEnv("BLOB_BASE_URL", BASE);
  warn = vi.spyOn(console, "warn").mockImplementation(() => {});
});
afterEach(() => {
  vi.unstubAllGlobals();
  vi.unstubAllEnvs();
  vi.restoreAllMocks();
});

describe("getScoreboard", () => {
  it("returns null when index.json is missing (404)", async () => {
    serve({});
    expect(await getScoreboard()).toBeNull();
    expect(urls()).toEqual(["index.json"]);
  });

  it("builds the scoreboard from the live documents, local_chain exposed", async () => {
    serve(ALL);
    const sb = await getScoreboard();
    expect(sb).not.toBeNull();
    expect(sb!.status).toBe("local_chain");
    expect(sb!.localChain).toBe(true);
    expect(sb!.headline).toEqual({
      caught_pct: 90,
      false_accusation_pct: 0,
      n_plants: 10,
      n_controls: 4,
    });
    expect(sb!.latestRevealed?.id).toBe(1);
    expect(sb!.latestRevealed?.status).toBe("revealed");
    expect(sb!.noValidVerdicts).toBe(false);
    expect(sb!.verdicts?.payload.round_id).toBe(1);
    expect(sb!.verdicts?.payloadJson).toBe(verdictsFixture.payload_json);
    expect(sb!.verdicts?.payload.verdicts.map((v) => v.provider_slug)).toContain("nebius/fp4");
  });

  // the fetch's next options are passed through for reads outside unstable_cache; inside it they are
  // inert (no-store), and the entry's own tags are asserted in "the read cache" below
  it("tags index and verdicts 'latest' (2 h fallback); a revealed round only round-<id> (24 h)", async () => {
    serve(ALL);
    await getScoreboard();
    expect(optsFor("index.json").next).toEqual({ tags: ["latest"], revalidate: 7200 });
    expect(optsFor("verdicts/latest.json").next).toEqual({ tags: ["latest"], revalidate: 7200 });
    expect(optsFor("rounds/1.json").next).toEqual({ tags: ["round-1"], revalidate: 86400 });
  });

  it("keeps the LOCAL CHAIN disclosure when a local-chain run pauses for credit", async () => {
    const idx = clone(indexFixture);
    idx.status = "paused_credit";
    serve({ ...ALL, "index.json": idx });
    const sb = await getScoreboard();
    expect(sb!.status).toBe("paused_credit");
    expect(sb!.localChain).toBe(true); // network ws://chain:9944
    idx.network = "test";
    serve({ ...ALL, "index.json": idx });
    expect((await getScoreboard())!.localChain).toBe(false);
  });

  it("exposes the in-progress sealed round from its index entry, without reading a round doc", async () => {
    const idx = clone(indexFixture);
    idx.rounds.unshift({
      id: 2,
      status: "sealed",
      started_at: "2026-12-11T09:13:31Z",
      plan_hash: "ab".repeat(32),
      plan_commit_block: 17000,
      reveal_drand_round: 34730000,
      validator_ss58: "5DRtzzejJ2YVSa7D4BGjA56WJBSuG2McrRHyMAPJP2chu5Qm",
      labels: ["ep-01", "ep-02"],
      sealed_sha256: { "5Miner": "cd".repeat(32) },
    } as never);
    serve({ ...ALL, "index.json": idx });
    const sb = await getScoreboard();
    expect(sb!.inProgress).toMatchObject({
      id: 2,
      status: "sealed",
      plan_commit_block: 17000,
      reveal_drand_round: 34730000,
    });
    expect(sb!.latestRevealed?.id).toBe(1);
    expect(urls()).not.toContain("rounds/2.json");
  });

  it("rejects a malformed index with a warning instead of crashing", async () => {
    const bad = clone(indexFixture) as Record<string, unknown>;
    bad.status = "exploded";
    serve({ ...ALL, "index.json": bad });
    expect(await getScoreboard()).toBeNull();
    expect(warn).toHaveBeenCalled();
    serve({ ...ALL, "index.json": "{not json" });
    expect(await getScoreboard()).toBeNull();
  });

  it("exposes a revealed round with headline null and never invents 0%", async () => {
    const idx = clone(indexFixture);
    idx.rounds.unshift({
      id: 2,
      status: "revealed",
      started_at: "2026-12-11T09:13:31Z",
      headline: null,
      cost_usd: 0.02,
      no_valid_verdicts: true,
    } as never);
    const r2 = { ...clone(roundFixture), id: 2, headline: null, no_valid_verdicts: true };
    serve({ ...ALL, "index.json": idx, "rounds/2.json": r2 });
    const sb = await getScoreboard();
    expect(sb!.latestRevealed?.id).toBe(2);
    expect(sb!.noValidVerdicts).toBe(true);
    expect(sb!.latestRevealed?.status === "revealed" && sb!.latestRevealed.headline).toBeNull();
    expect(sb!.headline?.caught_pct).toBe(90); // index keeps the last valid headline
  });

  it("never treats a failed round as the latest revealed one", async () => {
    const idx = clone(indexFixture);
    idx.rounds.unshift({ id: 2, status: "failed", started_at: "2026-12-11T09:13:31Z" } as never);
    serve({ ...ALL, "index.json": idx });
    const sb = await getScoreboard();
    expect(sb!.latestRevealed?.id).toBe(1);
  });

  it("an unparseable signed list is null, the rest still renders", async () => {
    serve({ ...ALL, "verdicts/latest.json": { ...verdictsFixture, payload_json: "{oops" } });
    const sb = await getScoreboard();
    expect(sb!.verdicts).toBeNull();
    expect(sb!.latestRevealed?.id).toBe(1);
  });

  it("throws FeedUnavailableError when the store is unreachable (5xx)", async () => {
    serve(ALL, { "index.json": 503 });
    await expect(getScoreboard()).rejects.toBeInstanceOf(FeedUnavailableError);
  });
});

describe("getRound", () => {
  it.each([1.5, -1, Number.NaN, "1/../index", "01x", "", 2 ** 60])(
    "refuses id %s without fetching",
    async (id) => {
      serve(ALL);
      expect(await getRound(id as number)).toBeNull();
      expect(fetchMock).not.toHaveBeenCalled();
    },
  );

  it("accepts a numeric string id (route params)", async () => {
    serve(ALL);
    expect((await getRound("1"))?.id).toBe(1);
  });

  it("only ever fetches ids the index lists as revealed; others get a reason, no round read", async () => {
    const idx = clone(indexFixture);
    idx.rounds = [
      { id: 60, status: "sealed", started_at: "2026-12-11T09:13:31Z" },
      { id: 59, status: "failed", started_at: "2026-12-11T07:13:31Z" },
      { id: 58, status: "paused_credit", started_at: "2026-12-11T05:13:31Z" },
      { id: 57, status: "revealed", started_at: "2026-12-11T03:13:31Z" },
    ] as never;
    serve({ "index.json": idx });
    expect(await lookupRound(61)).toEqual({ round: null, reason: "not_found" });
    expect(await lookupRound(10 ** 9)).toEqual({ round: null, reason: "not_found" });
    expect(await lookupRound(60)).toEqual({ round: null, reason: "sealed" });
    expect(await lookupRound(59)).toEqual({ round: null, reason: "failed" });
    expect(await lookupRound(58)).toEqual({ round: null, reason: "paused_credit" });
    expect(await lookupRound(3)).toEqual({ round: null, reason: "older_than_window" });
    expect(await getRound(3)).toBeNull();
    expect(urls().every((u) => u === "index.json")).toBe(true); // no rounds/<id>.json read
    expect(await lookupRound(57)).toEqual({ round: null, reason: "unreadable" }); // listed, 404
    expect(urls()).toContain("rounds/57.json");
  });

  it("an index with no rounds yet answers not_found", async () => {
    serve({ "index.json": { ...clone(indexFixture), rounds: [] } });
    expect(await lookupRound(1)).toEqual({ round: null, reason: "not_found" });
  });

  it("no index means no round read at all", async () => {
    serve({ "rounds/1.json": roundFixture });
    expect(await lookupRound(1)).toEqual({ round: null, reason: "not_found" });
    expect(urls()).toEqual(["index.json"]);
  });

  it("returns the revealed round with reason null", async () => {
    serve(ALL);
    const r = await lookupRound(1);
    expect(r.reason).toBeNull();
    expect(r.round?.status).toBe("revealed");
  });

  it("rejects a sealed document that carries a plan (zod), even when the index says revealed", async () => {
    const leaked = { ...clone(roundFixture), status: "sealed" } as Record<string, unknown>;
    for (const k of ["unavailable", "miners", "real_target_verdicts", "headline", "cost_usd"])
      delete leaked[k];
    serve({ "index.json": indexFixture, "rounds/1.json": leaked });
    expect(await getRound(1)).toBeNull();
    expect(warn).toHaveBeenCalled();
  });

  it("a lagging CDN copy that is still sealed is reported as sealed, never with a plan", async () => {
    const sealed = clone(roundFixture) as Record<string, unknown>;
    for (const k of ["plan", "unavailable", "miners", "real_target_verdicts", "headline", "cost_usd"])
      delete sealed[k];
    sealed.status = "sealed";
    serve({ "index.json": indexFixture, "rounds/1.json": sealed });
    expect(await lookupRound(1)).toEqual({ round: null, reason: "sealed" });
  });
});

describe("getRoundView (the round page's one index read)", () => {
  it("returns the index with the lookup, reading index.json once", async () => {
    serve(ALL);
    const v = await getRoundView(1);
    expect(v.index?.netuid).toBe(2);
    expect(v.lookup.round?.id).toBe(1);
    expect(urls()).toEqual(["index.json", "rounds/1.json"]);
  });

  it("unknown, failed, paused and older ids cause no round read", async () => {
    const idx = clone(indexFixture);
    idx.rounds = [
      { id: 60, status: "failed", started_at: "2026-12-11T09:13:31Z" },
      { id: 59, status: "paused_credit", started_at: "2026-12-11T07:13:31Z" },
      { id: 58, status: "revealed", started_at: "2026-12-11T05:13:31Z" },
    ] as never;
    serve({ "index.json": idx });
    for (const [id, reason] of [[99, "not_found"], [60, "failed"], [59, "paused_credit"], [12, "older_than_window"]] as const) {
      expect((await getRoundView(id)).lookup.reason).toBe(reason);
    }
    expect(urls().every((u) => u === "index.json")).toBe(true);
  });

  it("a listed reveal whose document is malformed is 'unreadable', not 'not_found'", async () => {
    serve({ "index.json": indexFixture, "rounds/1.json": { id: 1, status: "revealed" } });
    expect((await getRoundView(1)).lookup).toEqual({ round: null, reason: "unreadable" });
  });

  it("with plan_canonical, the round's plan is the parsed canonical bytes (what is shown is what was hashed)", async () => {
    const doc = clone(roundFixture) as Record<string, unknown> & { plan: { endpoints: { provider_slug: string }[] } };
    const canonicalPlan = clone(doc.plan);
    canonicalPlan.endpoints[0].provider_slug = "from-canonical";
    doc.plan_canonical = canonicalJson(canonicalPlan);
    serve({ "index.json": indexFixture, "rounds/1.json": doc });
    const { round } = (await getRoundView(1)).lookup;
    expect(round?.plan.endpoints[0].provider_slug).toBe("from-canonical");
    expect(round?.plan_canonical).toBe(doc.plan_canonical);
  });

  it("an unparseable or invalid plan_canonical makes the round unreadable", async () => {
    for (const bad of ["{not json", JSON.stringify({ round_id: 1 })]) {
      serve({ "index.json": indexFixture, "rounds/1.json": { ...clone(roundFixture), plan_canonical: bad } });
      expect((await getRoundView(1)).lookup).toEqual({ round: null, reason: "unreadable" });
    }
    expect(warn).toHaveBeenCalled();
  });

  it("a plan_canonical for another round is unreadable (a round can't borrow another round's plan)", async () => {
    const other = { ...clone(roundFixture).plan, round_id: 2 };
    serve({ "index.json": indexFixture, "rounds/1.json": { ...clone(roundFixture), plan_canonical: canonicalJson(other) } });
    expect((await getRoundView(1)).lookup).toEqual({ round: null, reason: "unreadable" });
    expect(warn).toHaveBeenCalled();
  });

  it("plan_canonical must be the canonical encoding of what it parses to (no spaced, reordered or duplicate-key bytes)", async () => {
    const plan = clone(roundFixture).plan;
    const canonical = canonicalJson(plan)!;
    for (const bad of [JSON.stringify(plan, null, 1), canonical.replace('"endpoints":', '"round_id":9,"endpoints":')]) {
      serve({ "index.json": indexFixture, "rounds/1.json": { ...clone(roundFixture), plan_canonical: bad } });
      expect((await getRoundView(1)).lookup).toEqual({ round: null, reason: "unreadable" });
    }
    serve({ "index.json": indexFixture, "rounds/1.json": { ...clone(roundFixture), plan_canonical: canonical } });
    expect((await getRoundView(1)).lookup.reason).toBeNull();
  });

  it("a sealed document carrying plan_canonical is rejected (strict pre-reveal keys)", async () => {
    const sealed = clone(roundFixture) as Record<string, unknown>;
    for (const k of ["plan", "unavailable", "miners", "real_target_verdicts", "headline", "cost_usd"]) delete sealed[k];
    sealed.status = "sealed";
    sealed.plan_canonical = "{}";
    serve({ "index.json": indexFixture, "rounds/1.json": sealed });
    expect((await getRoundView(1)).lookup.round).toBeNull();
    expect(warn).toHaveBeenCalled();
  });
});

describe("getLatestRound / getIncentiveSeries", () => {
  it("getLatestRound is the newest round with a document", async () => {
    serve(ALL);
    expect((await getLatestRound())?.id).toBe(1);
  });

  it("series follow the fixed miner-kind order and are empty without an index", async () => {
    serve(ALL);
    const series = await getIncentiveSeries();
    expect(series.map((s) => s.kind)).toEqual([
      "reference",
      "always_clean",
      "copier",
      "sybil",
      "lookup",
    ]);
    expect(series[0].points).toEqual([{ round_id: 1, value: 0 }]);
    serve({});
    expect(await getIncentiveSeries()).toEqual([]);
  });
});

describe("findKnownTruth (lookback for a declared-fp4 target)", () => {
  /** n revealed rounds; the fp4 target exists only in the rounds listed in `withFp4`. */
  function rounds(n: number, withFp4: number[]): Docs {
    const docs: Docs = {};
    const idx = clone(indexFixture) as { rounds: unknown[] };
    idx.rounds = [];
    for (let id = n; id >= 1; id--) {
      const r = clone(roundFixture) as typeof roundFixture;
      r.id = id;
      r.plan.round_id = id;
      if (!withFp4.includes(id)) {
        r.plan.endpoints = r.plan.endpoints.map((e) =>
          e.role === "target" && e.declared_quant === "fp4" ? { ...e, declared_quant: "fp8" } : e,
        );
      }
      docs[`rounds/${id}.json`] = r;
      idx.rounds.push({ id, status: "revealed", started_at: r.started_at, headline: r.headline, cost_usd: r.cost_usd });
    }
    docs["index.json"] = idx;
    docs["verdicts/latest.json"] = verdictsFixture;
    return docs;
  }
  const roundReads = () => urls().filter((u) => u.startsWith("rounds/"));

  it("uses the latest revealed round when it sampled a declared-fp4 target (no extra read)", async () => {
    serve(rounds(3, [3]));
    const sb = (await getScoreboard())!;
    const kt = await findKnownTruth(sb);
    expect(kt.roundId).toBe(3);
    expect(kt.rows.map((r) => r.slug)).toEqual(["nebius/fp4"]);
    expect(roundReads()).toEqual(["rounds/3.json"]);
  });

  it("looks back through earlier revealed rounds until one is found", async () => {
    serve(rounds(6, [3]));
    const kt = await findKnownTruth((await getScoreboard())!);
    expect(kt.roundId).toBe(3);
    expect(roundReads()).toEqual(["rounds/6.json", "rounds/5.json", "rounds/4.json", "rounds/3.json"]);
  });

  it("reads at most 5 round documents in all, then reports none found", async () => {
    serve(rounds(8, [1]));
    const kt = await findKnownTruth((await getScoreboard())!);
    expect(kt).toEqual({ roundId: null, rows: [], scanned: 5 });
    expect(roundReads()).toHaveLength(5);
  });

  it("carries the round's health.reference when the document records it, and nothing when it doesn't", async () => {
    const docs = rounds(2, [2, 1]);
    (docs["rounds/2.json"] as Record<string, unknown>).health = { checked: 9, dropped: ["cerebras/fp16"], reference: "parasail/bf16" };
    serve(docs);
    const kt = await findKnownTruth((await getScoreboard())!);
    expect(kt.roundId).toBe(2);
    expect(kt.roundId !== null && kt.reference).toBe("parasail/bf16");
  });

  it("a document without health.reference carries no reference (the component falls back)", async () => {
    serve(rounds(1, [1]));
    const kt = await findKnownTruth((await getScoreboard())!);
    expect(kt.roundId).toBe(1);
    expect(kt.roundId !== null && kt.reference).toBeUndefined();
  });

  it("skips rounds that are not revealed without reading them", async () => {
    const docs = rounds(2, [1]);
    (docs["index.json"] as { rounds: unknown[] }).rounds.unshift({ id: 3, status: "failed", started_at: "x" });
    serve(docs);
    const kt = await findKnownTruth((await getScoreboard())!);
    expect(kt.roundId).toBe(1);
    expect(roundReads()).toEqual(["rounds/2.json", "rounds/1.json"]);
  });
});

describe("getMinersView (the /miners page: series + a 10-round lookback)", () => {
  /** n revealed rounds (ids 1..n), each with its document; optional extra index entries on top. */
  function history(n: number, extra: unknown[] = []): Docs {
    const docs: Docs = {};
    const idx = clone(indexFixture) as { rounds: unknown[] };
    idx.rounds = [...extra];
    for (let id = n; id >= 1; id--) {
      const r = clone(roundFixture) as typeof roundFixture;
      r.id = id;
      r.plan.round_id = id;
      docs[`rounds/${id}.json`] = r;
      idx.rounds.push({ id, status: "revealed", started_at: r.started_at, headline: r.headline, cost_usd: r.cost_usd });
    }
    docs["index.json"] = idx;
    return docs;
  }
  const roundReads = () => urls().filter((u) => u.startsWith("rounds/"));

  it("reads index.json once and every listed revealed round; the table takes the newest 10", async () => {
    expect(MINERS_LOOKBACK_ROUNDS).toBe(10);
    serve(history(15, [{ id: 17, status: "sealed", started_at: "2026-12-11T09:13:31Z" }, { id: 16, status: "failed", started_at: "x" }]));
    const view = await getMinersView();
    expect(urls().filter((u) => u === "index.json")).toHaveLength(1);
    // only a document says which chain a round ran on; sealed and failed entries are never read
    const all = Array.from({ length: 15 }, (_, i) => 15 - i);
    expect(roundReads()).toEqual(all.map((id) => `rounds/${id}.json`));
    expect(Object.keys(view.chains)).toHaveLength(15);
    expect(view.chains[1]).toEqual({ network: roundFixture.network, netuid: roundFixture.netuid });
    expect(view.rounds.map((r) => r.id)).toEqual([15, 14, 13, 12, 11, 10, 9, 8, 7, 6]);
    expect(view.series.map((s) => s.kind)).toEqual(["reference", "always_clean", "copier", "sybil", "lookup"]);
    expect(view.index?.rounds).toHaveLength(17);
    // each read is cached a day: a revealed round never changes
    expect(optsFor("rounds/15.json").next).toEqual({ tags: ["round-15"], revalidate: 86400 });
  });

  it("an unreadable round is skipped, not retried past the window", async () => {
    const docs = history(3);
    docs["rounds/2.json"] = { not: "a round" };
    serve(docs);
    const view = await getMinersView();
    expect(roundReads()).toEqual(["rounds/3.json", "rounds/2.json", "rounds/1.json"]);
    expect(view.rounds.map((r) => r.id)).toEqual([3, 1]);
  });

  it("an unreachable round fails the view rather than returning a short count", async () => {
    vi.spyOn(console, "warn").mockImplementation(() => {});
    serve(history(3));
    const real = fetch;
    let down = true;
    vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
      if (down && String(url).endsWith("rounds/1.json")) throw new TypeError("down");
      return real(url, init);
    }));
    await expect(getMinersView()).rejects.toBeInstanceOf(FeedUnavailableError);
    // the failure is not cached: once the store answers, all three count again
    down = false;
    forgetFeedFailures();
    expect((await getMinersView()).rounds.map((r) => r.id)).toEqual([3, 2, 1]);
  });

  it("no index: nothing else is read", async () => {
    serve({});
    expect(await getMinersView()).toEqual({ index: null, series: [], rounds: [], chains: {}, scope: null });
    expect(urls()).toEqual(["index.json"]);
  });
});

describe("getRevealedRound / makeFeed", () => {
  it("getRevealedRound reads a listed revealed round against a given index", async () => {
    serve(ALL);
    const sb = (await getScoreboard())!;
    const r = await getRevealedRound(1, sb.index);
    expect(r?.id).toBe(1);
    expect(await getRevealedRound(9, sb.index)).toBeNull();
  });

  it("a feed over an in-memory document map (dev fixtures) never touches fetch", async () => {
    serve({});
    const feed = makeFeed(async (path) => (path in ALL ? ALL[path] : null));
    const sb = await feed.getScoreboard();
    expect(sb?.latestRevealed?.id).toBe(1);
    expect(fetchMock).not.toHaveBeenCalled();
  });
});

describe("the read cache (unstable_cache entries; test/nextCache.ts in store mode)", () => {
  /** A 200 whose body stream dies after the first bytes, as an undici read cut mid-body does. */
  function droppedBody() {
    let sent = false;
    const body = new ReadableStream<Uint8Array>({
      pull(controller) {
        if (!sent) {
          sent = true;
          controller.enqueue(new TextEncoder().encode('{"schema_version": 1, "rou'));
        } else controller.error(new TypeError("terminated"));
      },
    });
    return new Response(body, { status: 200 });
  }

  it("a connection dropped mid-body is unavailable, not malformed: nothing cached, 60 s quiet, then re-read", async () => {
    nextCache.mode = "store";
    vi.useFakeTimers({ toFake: ["Date"] });
    try {
      fetchMock = vi.fn(async () => droppedBody());
      vi.stubGlobal("fetch", fetchMock);
      await expect(getScoreboard()).rejects.toBeInstanceOf(FeedUnavailableError);
      expect(nextCache.store.has("qs-blob-doc-v2|index.json")).toBe(false); // a throw is never an entry
      expect(warn).not.toHaveBeenCalled(); // not reported as a malformed document
      const reads = fetchMock.mock.calls.length;
      await expect(getScoreboard()).rejects.toBeInstanceOf(FeedUnavailableError);
      expect(fetchMock).toHaveBeenCalledTimes(reads); // inside the 60 s failure memo
      vi.setSystemTime(Date.now() + 61_000);
      serve(ALL);
      expect((await getScoreboard())?.latestRevealed?.id).toBe(1);
    } finally {
      vi.useRealTimers();
    }
  });

  it("bytes that arrive whole but aren't JSON are malformed, and that is cached like a 404", async () => {
    nextCache.mode = "store";
    serve({ ...ALL, "index.json": "{not json" });
    expect(await getScoreboard()).toBeNull();
    expect(nextCache.store.get("qs-blob-doc-v2|index.json")).toEqual({ found: false, malformed: true });
    fetchMock.mockClear();
    expect(await getScoreboard()).toBeNull();
    expect(urls()).not.toContain("index.json");
  });

  it("each document is one entry carrying its fetch's tags and revalidate (the only cache layer)", async () => {
    nextCache.mode = "store";
    serve(ALL);
    await getScoreboard();
    const byKey = Object.fromEntries(nextCache.calls.map((c) => [c.key, c]));
    expect(byKey["qs-blob-doc-v2|index.json"]).toMatchObject({ tags: ["latest"], revalidate: 7200 });
    expect(byKey["qs-blob-doc-v2|verdicts/latest.json"]).toMatchObject({ tags: ["latest"], revalidate: 7200 });
    expect(byKey["qs-blob-doc-v2|rounds/1.json"]).toMatchObject({ tags: ["round-1"], revalidate: 86400 });
  });

  it("a found document's entry holds the stored bytes as they arrived (what /data serves), not a re-encoding", async () => {
    nextCache.mode = "store";
    const raw = JSON.stringify(indexFixture, null, 1) + "\n";
    serve({ ...ALL, "index.json": raw });
    expect((await getScoreboard())?.index.netuid).toBe(2);
    expect(nextCache.store.get("qs-blob-doc-v2|index.json")).toEqual({ found: true, text: raw });
  });
});
