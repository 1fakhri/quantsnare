import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import indexFixture from "@/lib/fixtures/index.json";
import roundFixture from "@/lib/fixtures/round-1-revealed.json";
import verdictsFixture from "@/lib/fixtures/verdicts-latest.json";
import { getScoreboard } from "@/lib/data";
import { nextCache } from "@/test/nextCache";
import * as routeModule from "./route";
import { GET } from "./route";

/*
 * GET /data/<doc>: the three public documents, served from the read cache the pages use
 * (test/nextCache.ts in "store" mode: one entry per key, a missing document included).
 */
const BASE = "https://store.public.blob.vercel-storage.com";
const ORIGIN = "https://quantsnare.test";

/* The stored bytes, deliberately not JSON.stringify's spelling, so a re-serialization would show. */
const RAW = {
  "index.json": JSON.stringify(indexFixture, null, 1) + "\n",
  "verdicts/latest.json": JSON.stringify(verdictsFixture, null, 2),
  "rounds/1.json": JSON.stringify(roundFixture, null, 3) + "\n",
};

type Docs = Record<string, string | object>;
let fetchMock: ReturnType<typeof vi.fn>;
const urls = () => fetchMock.mock.calls.map((c) => String(c[0]).slice(BASE.length + 1));
const roundReads = () => urls().filter((u) => u.startsWith("rounds/"));

function serve(docs: Docs, status: Record<string, number> = {}) {
  fetchMock = vi.fn(async (url: string) => {
    const path = String(url).slice(BASE.length + 1);
    if (status[path]) return new Response("boom", { status: status[path] });
    if (!(path in docs)) return new Response("not found", { status: 404 });
    const body = docs[path];
    return new Response(typeof body === "string" ? body : JSON.stringify(body), { status: 200 });
  });
  vi.stubGlobal("fetch", fetchMock);
}

/** Calls the handler as Next does: the decoded catch-all segments in params, the request alongside. */
function get(segments: string[], query = "") {
  const url = `${ORIGIN}/data/${segments.map(encodeURIComponent).join("/")}${query}`;
  return GET(new Request(url), { params: Promise.resolve({ path: segments }) } as never);
}

const clone = <T>(x: T): T => JSON.parse(JSON.stringify(x));
const LATEST_CC = "public, s-maxage=300, stale-while-revalidate=60";
const ROUND_CC = "public, s-maxage=86400, immutable";

async function expectError(res: Response, status: number, code: string) {
  expect(res.status).toBe(status);
  expect(await res.text()).toBe(`{"error":"${code}"}`);
  expect(res.headers.get("cache-control")).toBe("no-store");
  expect(res.headers.get("content-type")).toBe("application/json; charset=utf-8");
}

beforeEach(() => {
  nextCache.mode = "store";
  vi.stubEnv("BLOB_BASE_URL", BASE);
  vi.spyOn(console, "warn").mockImplementation(() => {});
  serve(RAW);
});
afterEach(() => {
  vi.unstubAllGlobals();
  vi.unstubAllEnvs();
  vi.restoreAllMocks();
});

describe("GET /data/<doc>: the allowlisted documents", () => {
  it.each([
    [["index.json"], "index.json", LATEST_CC],
    [["verdicts", "latest.json"], "verdicts/latest.json", LATEST_CC],
    [["rounds", "1.json"], "rounds/1.json", ROUND_CC],
  ] as const)("%j: 200 with the stored bytes, verbatim, and the specified headers", async (segments, path, cc) => {
    const res = await get([...segments]);
    expect(res.status).toBe(200);
    expect(await res.text()).toBe(RAW[path]);
    expect(res.headers.get("content-type")).toBe("application/json; charset=utf-8");
    expect(res.headers.get("cache-control")).toBe(cc);
    expect(res.headers.get("access-control-allow-origin")).toBe("*");
  });

  it("only GET is exported (Next answers 405 for the rest)", () => {
    const methods = ["GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"];
    expect(Object.keys(routeModule).filter((k) => methods.includes(k))).toEqual(["GET"]);
  });

  it("reads through the pages' cache entries: same keys, tags and revalidate, no new read path", async () => {
    await get(["index.json"]);
    await get(["verdicts", "latest.json"]);
    await get(["rounds", "1.json"]);
    const byKey = Object.fromEntries(nextCache.calls.map((c) => [c.key, c]));
    expect(byKey["qs-blob-doc-v2|index.json"]).toMatchObject({ tags: ["latest"], revalidate: 7200 });
    expect(byKey["qs-blob-doc-v2|verdicts/latest.json"]).toMatchObject({ tags: ["latest"], revalidate: 7200 });
    expect(byKey["qs-blob-doc-v2|rounds/1.json"]).toMatchObject({ tags: ["round-1"], revalidate: 86400 });
    expect(urls().sort()).toEqual(["index.json", "rounds/1.json", "verdicts/latest.json"]);
    // the pages then render from the same entries: not one more Blob read
    fetchMock.mockClear();
    expect((await getScoreboard())?.latestRevealed?.id).toBe(1);
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("query strings never change the cache key or cause a read", async () => {
    expect((await get(["rounds", "1.json"], "?x=1")).status).toBe(200);
    const reads = fetchMock.mock.calls.length;
    for (const q of ["?x=2", "?cb=" + Math.random(), "?", "?index.json"]) {
      expect((await get(["rounds", "1.json"], q)).status).toBe(200);
      expect((await get(["index.json"], q)).status).toBe(200);
    }
    expect(fetchMock).toHaveBeenCalledTimes(reads);
    expect(nextCache.calls.every((c) => !c.key.includes("?"))).toBe(true);
  });
});

describe("GET /data/<anything else>: 404 with zero Blob reads", () => {
  it.each([
    [[]],
    [[""]],
    [["index.json", ""]],
    [["INDEX.json"]],
    [["index.json "]],
    [["index.json%00"]],
    [["index.json\u0000"]],
    [["index"]],
    [[".."]],
    [["..", "index.json"]],
    [["rounds", "..", "index.json"]],
    [["verdicts", "..", "index.json"]],
    [["verdicts", "latest.json", ""]],
    [["verdicts", "older.json"]],
    [["verdicts/latest.json"]], // an encoded slash arrives as one segment
    [["rounds/1.json"]],
    [["rounds%2F1.json"]],
    [["rounds", "1.json", "x"]],
    [["rounds", "1"]],
    [["rounds", "01.json"]],
    [["rounds", "+1.json"]],
    [["rounds", "-1.json"]],
    [["rounds", "1.5.json"]],
    [["rounds", "1e2.json"]],
    [["rounds", "0x1.json"]],
    [["rounds", " 1.json"]],
    [["rounds", "1.JSON"]],
    [["rounds", "1234567890123456.json"]],
    [["rounds", "..%2Findex.json"]],
    [["rounds", "%2e%2e", "index.json"]],
    [[".well-known", "index.json"]],
    [["call_api.py"]],
  ])("%j", async (segments) => {
    await expectError(await get(segments), 404, "not_found");
    expect(fetchMock).not.toHaveBeenCalled();
    expect(nextCache.calls).toHaveLength(0);
  });
});

describe("GET /data/rounds/<id>.json: only rounds the cached index lists as revealed", () => {
  it("unknown, sealed, failed, paused and older ids: 404 from the index alone, no round read", async () => {
    const idx = clone(indexFixture);
    idx.rounds = [
      { id: 60, status: "sealed", started_at: "2026-12-11T09:13:31Z" },
      { id: 59, status: "failed", started_at: "2026-12-11T07:13:31Z" },
      { id: 58, status: "paused_credit", started_at: "2026-12-11T05:13:31Z" },
      { id: 57, status: "revealed", started_at: "2026-12-11T03:13:31Z" },
    ] as never;
    serve({ "index.json": idx, "rounds/60.json": roundFixture, "rounds/59.json": roundFixture, "rounds/3.json": roundFixture });
    for (const id of [61, 60, 59, 58, 3, 0, 10 ** 9]) {
      await expectError(await get(["rounds", `${id}.json`]), 404, "not_found");
    }
    expect(roundReads()).toEqual([]);
    expect(urls()).toEqual(["index.json"]); // one cached index read for all of them
  });

  it("no index yet: a round is 404 without a round read", async () => {
    serve({ "rounds/1.json": roundFixture });
    await expectError(await get(["rounds", "1.json"]), 404, "not_found");
    expect(urls()).toEqual(["index.json"]);
  });

  it("a revealed listing whose document is missing, malformed or still sealed on the CDN: 404, never immutable", async () => {
    const sealed = clone(roundFixture) as Record<string, unknown>;
    for (const k of ["plan", "unavailable", "miners", "real_target_verdicts", "headline", "cost_usd"]) delete sealed[k];
    sealed.status = "sealed";
    for (const doc of [undefined, "{not json", { id: 1, status: "revealed" }, sealed]) {
      nextCache.store.clear();
      serve(doc === undefined ? { "index.json": RAW["index.json"] } : { "index.json": RAW["index.json"], "rounds/1.json": doc });
      await expectError(await get(["rounds", "1.json"]), 404, "not_found");
    }
  });
});

describe("GET /data: missing documents and outages", () => {
  it("a missing document is 404 and negatively cached: 0 fetches on repeat", async () => {
    serve({});
    await expectError(await get(["index.json"]), 404, "not_found");
    await expectError(await get(["verdicts", "latest.json"]), 404, "not_found");
    expect(urls().sort()).toEqual(["index.json", "verdicts/latest.json"]);
    fetchMock.mockClear();
    for (let i = 0; i < 3; i++) {
      await expectError(await get(["index.json"]), 404, "not_found");
      await expectError(await get(["verdicts", "latest.json"]), 404, "not_found");
      await expectError(await get(["rounds", "1.json"]), 404, "not_found");
    }
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("a listed round whose document is missing is negatively cached too", async () => {
    serve({ "index.json": RAW["index.json"] });
    await expectError(await get(["rounds", "1.json"]), 404, "not_found");
    fetchMock.mockClear();
    await expectError(await get(["rounds", "1.json"], "?again"), 404, "not_found");
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("a malformed document is 404 (the site never shows it either)", async () => {
    serve({ ...RAW, "index.json": "{not json", "verdicts/latest.json": { not: "an envelope" } });
    await expectError(await get(["index.json"]), 404, "not_found");
    await expectError(await get(["verdicts", "latest.json"]), 404, "not_found");
  });

  it("an unreachable store is 503 feed_unavailable, not cached at the CDN, and not re-read for 60 s", async () => {
    serve(RAW, { "index.json": 503, "verdicts/latest.json": 502 });
    await expectError(await get(["index.json"]), 503, "feed_unavailable");
    await expectError(await get(["verdicts", "latest.json"]), 503, "feed_unavailable");
    await expectError(await get(["rounds", "1.json"]), 503, "feed_unavailable"); // its index read failed
    const reads = fetchMock.mock.calls.length;
    await expectError(await get(["index.json"], "?retry"), 503, "feed_unavailable");
    expect(fetchMock).toHaveBeenCalledTimes(reads); // inside the failure memo
  });

  it("an unconfigured store is 503, never a 500", async () => {
    vi.stubEnv("BLOB_BASE_URL", "");
    await expectError(await get(["index.json"]), 503, "feed_unavailable");
    expect(fetchMock).not.toHaveBeenCalled();
  });
});
