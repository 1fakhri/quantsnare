import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import indexFixture from "./fixtures/index.json";
import roundFixture from "./fixtures/round-1-revealed.json";
import verdictsFixture from "./fixtures/verdicts-latest.json";
import {
  FeedUnavailableError,
  getIncentiveSeries,
  getLatestRound,
  getRound,
  getScoreboard,
} from "./data";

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

  it("tags index and verdict reads 'latest' with a 1 h fallback", async () => {
    serve(ALL);
    await getScoreboard();
    expect(optsFor("index.json").next).toEqual({ tags: ["latest"], revalidate: 3600 });
    expect(optsFor("verdicts/latest.json").next).toEqual({ tags: ["latest"], revalidate: 3600 });
    expect(optsFor("rounds/1.json").next).toEqual({
      tags: ["round-1", "latest"],
      revalidate: 86400,
    });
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

  it("returns null on 404", async () => {
    serve({ "index.json": indexFixture });
    expect(await getRound(7)).toBeNull();
  });

  it("accepts a numeric string id (route params)", async () => {
    serve(ALL);
    expect((await getRound("1"))?.id).toBe(1);
  });

  it("rejects a sealed document that carries a plan", async () => {
    const leaked = {
      ...clone(roundFixture),
      status: "sealed",
    } as Record<string, unknown>;
    for (const k of ["unavailable", "miners", "real_target_verdicts", "headline", "cost_usd"])
      delete leaked[k];
    const idx = clone(indexFixture);
    idx.rounds[0].status = "sealed";
    serve({ "index.json": idx, "rounds/1.json": leaked });
    expect(await getRound(1)).toBeNull();
    expect(warn).toHaveBeenCalled();
  });

  it("parses a proper sealed document with a 1 h fallback", async () => {
    const sealed = clone(roundFixture) as Record<string, unknown>;
    for (const k of ["plan", "unavailable", "miners", "real_target_verdicts", "headline", "cost_usd"])
      delete sealed[k];
    sealed.status = "sealed";
    const idx = clone(indexFixture);
    idx.rounds[0].status = "sealed";
    serve({ "index.json": idx, "rounds/1.json": sealed });
    const r = await getRound(1);
    expect(r?.status).toBe("sealed");
    expect(r && "plan" in r).toBe(false);
    expect(optsFor("rounds/1.json").next).toEqual({ tags: ["round-1", "latest"], revalidate: 3600 });
  });

  it("returns null for a round the index lists as failed, without reading its document", async () => {
    const idx = clone(indexFixture);
    idx.rounds[0].status = "failed";
    serve({ ...ALL, "index.json": idx });
    expect(await getRound(1)).toBeNull();
    expect(urls()).not.toContain("rounds/1.json");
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
