import { cryptoWaitReady, decodeAddress, sr25519Verify } from "@polkadot/util-crypto";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import revealedFixture from "@/fixtures/revealed.json";
import { DEMO_HOTKEY_SS58 } from "@/lib/btauth";
import { signRequest } from "@/lib/btauth.testing";
import indexFixture from "@/lib/fixtures/index.json";
import verdictsFixture from "@/lib/fixtures/verdicts-latest.json";
import { nextCache } from "@/test/nextCache";
import { GET } from "./route";

/* Next's cache: test/nextCache.ts in "store" mode (one entry per key, a missing document included). */
const cacheCalls = nextCache.calls;
const cacheStore = nextCache.store;
vi.mock("next/cache", () => ({
  unstable_cache:
    <T,>(cb: () => Promise<T>, keyParts: string[], opts: { tags?: string[]; revalidate?: number | false } = {}) =>
    async () => {
      const key = keyParts.join("|");
      cacheCalls.push({ key, tags: opts.tags ?? [], revalidate: opts.revalidate });
      if (cacheStore.has(key)) return cacheStore.get(key) as T;
      const value = await cb(); // a throw is not cached, as in Next
      cacheStore.set(key, value);
      return value;
    },
}));

/*
 * verdicts-latest.json is the live signed list: payload_json signed by the validator hotkey with the
 * Python SDK (store.signed_verdict_list). The web never holds that key; it serves the bytes as stored.
 */
const BASE = "https://store.public.blob.vercel-storage.com";
const ORIGIN = "https://quantsnare.test";
const TARGET = "/api/v1/verdicts?model=qwen/qwen3.8-27b";
const VALIDATOR = verdictsFixture.validator_ss58;
const ALICE = "5GrwvaEF5zXb26Fz9rcQpDWS57CtERHpNehXCPcNoHGKutQY";

type Docs = Record<string, unknown>;
let fetchMock: ReturnType<typeof vi.fn>;
let ipCounter = 0;
/** A new client IP per test, so the module-level limiter buckets never leak between tests. */
function freshIp() {
  ipCounter += 1;
  return `10.${(ipCounter >> 16) & 255}.${(ipCounter >> 8) & 255}.${ipCounter & 255}`;
}

function serve(docs: Docs) {
  cacheStore.clear(); // new documents: as if the validator's ping expired the "latest" tag
  fetchMock = vi.fn(async (url: string) => {
    const path = String(url).slice(BASE.length + 1);
    if (!(path in docs)) return new Response("not found", { status: 404 });
    const body = docs[path];
    return new Response(typeof body === "string" ? body : JSON.stringify(body), { status: 200 });
  });
  vi.stubGlobal("fetch", fetchMock);
}

const withRegistered = (hotkeys: string[]) => ({ ...indexFixture, registered_hotkeys: hotkeys });
const LIVE: Docs = { "index.json": indexFixture, "verdicts/latest.json": verdictsFixture };

function req(target = TARGET, headers: Record<string, string> = {}) {
  return new Request(ORIGIN + target, { method: "GET", headers });
}

async function signed(opts: { ip: string; target?: string; uri?: string; receiver?: string; extra?: Record<string, string> }) {
  const target = opts.target ?? TARGET;
  const h = await signRequest({ method: "GET", target, receiver: opts.receiver ?? VALIDATOR, uri: opts.uri });
  return req(target, { ...h, "x-real-ip": opts.ip, ...(opts.extra ?? {}) });
}

async function json(res: Response) {
  return JSON.parse(await res.text());
}

beforeEach(() => {
  nextCache.mode = "store";
  vi.stubEnv("BLOB_BASE_URL", BASE);
  vi.spyOn(console, "warn").mockImplementation(() => {});
  serve(LIVE);
});
afterEach(() => {
  vi.unstubAllGlobals();
  vi.unstubAllEnvs();
  vi.restoreAllMocks();
});

describe("GET /api/v1/verdicts: 200", () => {
  it("serves the stored signed bytes verbatim, plus the parsed payload and the derived ignore list", async () => {
    const res = await GET(await signed({ ip: freshIp() }));
    expect(res.status).toBe(200);
    expect(res.headers.get("cache-control")).toBe("no-store");
    const text = await res.text();
    const body = JSON.parse(text);
    expect(Object.keys(body).sort()).toEqual(["ignore", "payload", "payload_json", "scheme", "signature_hex", "validator_ss58"]);
    expect(body.payload_json).toBe(verdictsFixture.payload_json); // byte-identical, never re-serialized
    expect(body.payload).toEqual(JSON.parse(verdictsFixture.payload_json));
    expect(body.signature_hex).toBe(verdictsFixture.signature_hex);
    expect(body.validator_ss58).toBe(VALIDATOR);
    expect(body.scheme).toBe("sr25519 over utf-8(payload_json)");
    expect(body.ignore).toEqual([]); // nothing flagged in the live list
  });

  it("the response signature verifies with the validator's public key, over the exact bytes", async () => {
    const body = await json(await GET(await signed({ ip: freshIp() })));
    await cryptoWaitReady();
    const msg = new TextEncoder().encode(body.payload_json);
    expect(sr25519Verify(msg, "0x" + body.signature_hex, decodeAddress(body.validator_ss58))).toBe(true);
    const tampered = new TextEncoder().encode(body.payload_json.replace("0.0659", "0.0658"));
    expect(sr25519Verify(tampered, "0x" + body.signature_hex, decodeAddress(body.validator_ss58))).toBe(false);
  });

  it("ignore = the sorted slugs the signed list marks flagged (from the signed status)", async () => {
    const docs = revealedFixture.docs as Docs;
    serve({ "index.json": docs["index.json"], "verdicts/latest.json": docs["verdicts/latest.json"] });
    const validator = (docs["verdicts/latest.json"] as { validator_ss58: string }).validator_ss58;
    const body = await json(await GET(await signed({ ip: freshIp(), receiver: validator })));
    expect(body.ignore).toEqual(["darkbloom/fp4"]);
  });

  it("admits a registered hotkey from index.json, and the demo hotkey either way", async () => {
    serve({ ...LIVE, "index.json": withRegistered([ALICE]) });
    expect((await GET(await signed({ ip: freshIp(), uri: "//Alice" }))).status).toBe(200);
    expect((await GET(await signed({ ip: freshIp() }))).status).toBe(200);
  });

  it("verifies the target as sent even when the platform re-encodes the query (Vercel: / -> %2F)", async () => {
    // a client (call_api.py, httpx) signs and sends ?model=qwen/qwen3.8-27b; Vercel hands the function
    // ?model=qwen%2Fqwen3.8-27b. A client that signs the %2F form still verifies too.
    const encoded = "/api/v1/verdicts?model=qwen%2Fqwen3.8-27b";
    let h = await signRequest({ method: "GET", target: TARGET, receiver: VALIDATOR });
    expect((await GET(req(encoded, { ...h, "x-real-ip": freshIp() }))).status).toBe(200);
    h = await signRequest({ method: "GET", target: encoded, receiver: VALIDATOR });
    expect((await GET(req(encoded, { ...h, "x-real-ip": freshIp() }))).status).toBe(200);
    // still bound to the query: another model, even re-encoded, fails
    h = await signRequest({ method: "GET", target: "/api/v1/verdicts?model=qwen/qwen3.8-flash", receiver: VALIDATOR });
    expect((await GET(req(encoded, { ...h, "x-real-ip": freshIp() }))).status).toBe(401);
  });

  it("spellings: lowercase %2f is accepted; %252F, or an extra parameter, never matches a signature over /", async () => {
    const sign = (target: string) => signRequest({ method: "GET", target, receiver: VALIDATOR });
    const send = async (target: string, h: Record<string, string>) =>
      (await GET(req(target, { ...h, "x-real-ip": freshIp() }))).status;
    const lower = "/api/v1/verdicts?model=qwen%2fqwen3.8-27b";
    expect(await send(lower, await sign(TARGET))).toBe(200);
    expect(await send(lower, await sign(lower))).toBe(200);
    expect(await send("/api/v1/verdicts?model=qwen%252Fqwen3.8-27b", await sign(TARGET))).toBe(401);
    expect(await send(`${TARGET}&x=1`, await sign(TARGET))).toBe(401);
    expect(await send("/api/v1/verdicts?model=qwen%2Fqwen3.8-27b&x=1", await sign(TARGET))).toBe(401);
  });

  it("reads only the two cached documents: zero uncached Blob reads per call", async () => {
    for (let i = 0; i < 3; i++) {
      fetchMock.mockClear();
      expect((await GET(await signed({ ip: freshIp() }))).status).toBe(200);
      const calls = fetchMock.mock.calls.map(([url, init]) => ({ path: String(url).slice(BASE.length + 1), init }));
      // first call fills the cache (2 tagged reads); every later call is served from it
      expect(calls.map((c) => c.path).sort()).toEqual(i === 0 ? ["index.json", "verdicts/latest.json"] : []);
      for (const { init } of calls) {
        expect(init.cache).toBeUndefined(); // never "no-store"
        expect(init.next.tags).toEqual(["latest"]); // on-demand revalidation by the validator's ping
        expect(init.next.revalidate).toBeGreaterThanOrEqual(3600);
      }
    }
    for (const c of cacheCalls) {
      expect(c.tags).toEqual(["latest"]); // a reveal's ping expires it
      expect(c.revalidate).toBe(7200); // fallback <= 7200 s
    }
  });

  it("a missing signed list is cached too: repeated anonymous 503s make 0 Blob reads", async () => {
    serve({ "index.json": indexFixture }); // a fresh store between the first seal and the first reveal
    expect((await GET(req(TARGET, { "x-real-ip": freshIp() }))).status).toBe(503);
    expect(fetchMock).toHaveBeenCalledTimes(2);
    fetchMock.mockClear();
    for (let i = 0; i < 5; i++) {
      expect((await GET(req(TARGET, { "x-real-ip": freshIp() }))).status).toBe(503);
      expect((await GET(await signed({ ip: freshIp() }))).status).toBe(503);
    }
    expect(fetchMock).not.toHaveBeenCalled();
    serve({}); // no index either (before the first seal)
    cacheStore.clear();
    await GET(req(TARGET, { "x-real-ip": freshIp() }));
    fetchMock.mockClear();
    await GET(req(TARGET, { "x-real-ip": freshIp() }));
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("an unreachable store isn't hammered: after a failed read, calls answer 503 without a read for 60 s", async () => {
    vi.useFakeTimers({ toFake: ["Date"] });
    const failing = vi.fn(async () => new Response("boom", { status: 502 }));
    vi.stubGlobal("fetch", failing);
    expect(await json(await GET(req(TARGET, { "x-real-ip": freshIp() })))).toEqual({ error: "feed_unavailable" });
    const after = failing.mock.calls.length;
    expect(after).toBeGreaterThan(0);
    for (let i = 0; i < 5; i++) {
      expect((await GET(await signed({ ip: freshIp() }))).status).toBe(503);
    }
    expect(failing).toHaveBeenCalledTimes(after);
    vi.setSystemTime(Date.now() + 61_000);
    serve(LIVE);
    // unsigned (a signer nonce 61 s ahead would outlive this test): past the feed, so a 401
    expect((await GET(req(TARGET, { "x-real-ip": freshIp() }))).status).toBe(401);
    expect(fetchMock).toHaveBeenCalledTimes(2);
    vi.useRealTimers();
  });
});

describe("GET /api/v1/verdicts: errors", () => {
  it("401 unsigned, with a generic body", async () => {
    const res = await GET(req(TARGET, { "x-real-ip": freshIp(), "X-Bittensor-Hotkey": "5EchoMe" }));
    expect(res.status).toBe(401);
    expect(res.headers.get("cache-control")).toBe("no-store");
    const text = await res.text();
    expect(JSON.parse(text)).toEqual({ error: "unauthorized" });
    expect(text).not.toContain("5EchoMe"); // never echoes header values
  });

  it("401 on a replayed nonce", async () => {
    const ip = freshIp();
    const first = await signed({ ip });
    const replay = new Request(first.url, { headers: first.headers });
    expect((await GET(first)).status).toBe(200);
    const res = await GET(replay);
    expect(res.status).toBe(401);
    expect(await json(res)).toEqual({ error: "unauthorized" });
  });

  it("401 when signed for another receiver, or for another query", async () => {
    expect((await GET(await signed({ ip: freshIp(), receiver: ALICE }))).status).toBe(401);
    const h = await signRequest({ method: "GET", target: TARGET, receiver: VALIDATOR });
    expect((await GET(req("/api/v1/verdicts?model=qwen/qwen3.8-flash", { ...h, "x-real-ip": freshIp() }))).status).toBe(401);
  });

  it("403 not_registered for a valid signature from a hotkey outside registered_hotkeys", async () => {
    const res = await GET(await signed({ ip: freshIp(), uri: "//Alice" })); // index has no registered_hotkeys
    expect(res.status).toBe(403);
    expect(await json(res)).toEqual({ error: "not_registered" });
    serve({ ...LIVE, "index.json": withRegistered(["5SomeoneElse"]) });
    expect((await GET(await signed({ ip: freshIp(), uri: "//Alice" }))).status).toBe(403);
  });

  it("an unregistered caller is refused before its nonce is recorded (cannot fill the nonce store)", async () => {
    const ip = freshIp();
    const first = await signed({ ip, uri: "//Alice" });
    const again = new Request(first.url, { headers: first.headers });
    expect((await GET(first)).status).toBe(403);
    // had the nonce been stored, the identical request would now be a replay (401); once Alice is
    // registered it goes through, so the 403 wrote nothing
    serve({ ...LIVE, "index.json": withRegistered([ALICE]) });
    cacheStore.clear();
    expect((await GET(again)).status).toBe(200);
  });

  it("400 without ?model=, 404 unknown_model listing the served model", async () => {
    let res = await GET(await signed({ ip: freshIp(), target: "/api/v1/verdicts" }));
    expect(res.status).toBe(400);
    expect(await json(res)).toEqual({ error: "missing_model" });
    res = await GET(await signed({ ip: freshIp(), target: "/api/v1/verdicts?model=qwen/qwen3.8-flash" }));
    expect(res.status).toBe(404);
    expect(await json(res)).toEqual({ error: "unknown_model", models: ["qwen/qwen3.8-27b"] });
  });

  it.each([
    ["no signed list", { "index.json": indexFixture }],
    ["an unparseable signed list", { ...LIVE, "verdicts/latest.json": "{not json" }],
    ["a payload_json that isn't the payload", { ...LIVE, "verdicts/latest.json": { ...verdictsFixture, payload_json: "[]" } }],
    ["no documents at all", {}],
  ])("503 no_revealed_round with %s", async (_why, docs) => {
    serve(docs as Docs);
    const res = await GET(await signed({ ip: freshIp() }));
    expect(res.status).toBe(503);
    expect(await json(res)).toEqual({ error: "no_revealed_round" });
  });

  it("503 feed_unavailable when the store can't be reached", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => new Response("boom", { status: 502 })));
    const res = await GET(await signed({ ip: freshIp() }));
    expect(res.status).toBe(503);
    expect(await json(res)).toEqual({ error: "feed_unavailable" });
  });

  it("413 for content-length > 4096 or any body on a GET, before the limiter or any read", async () => {
    const ip = freshIp();
    const bodies: Record<string, string>[] = [{ "content-length": "4097" }, { "content-length": "12" }, { "transfer-encoding": "chunked" }];
    for (const extra of bodies) {
      const res = await GET(req(TARGET, { "x-real-ip": ip, "X-Bittensor-Hotkey": DEMO_HOTKEY_SS58, ...extra }));
      expect(res.status).toBe(413);
      expect(await json(res)).toEqual({ error: "body_not_allowed" });
    }
    expect(fetchMock).not.toHaveBeenCalled();
    for (let i = 0; i < 40; i++) {
      await GET(req(TARGET, { "x-real-ip": ip, "content-length": "5000", "X-Bittensor-Hotkey": DEMO_HOTKEY_SS58 }));
    }
    expect((await GET(await signed({ ip }))).status).toBe(200); // 413s were never charged
  });
});

describe("GET /api/v1/verdicts: limits (charged before verification)", () => {
  it("429 after 30 requests from one (hotkey, IP), with Retry-After and a generic body", async () => {
    const ip = freshIp();
    for (let i = 0; i < 30; i++) {
      // unsigned: charged anyway, before the signature is even looked at
      expect((await GET(req(TARGET, { "x-real-ip": ip, "X-Bittensor-Hotkey": DEMO_HOTKEY_SS58 }))).status).toBe(401);
    }
    fetchMock.mockClear();
    const res = await GET(await signed({ ip }));
    expect(res.status).toBe(429);
    expect(await json(res)).toEqual({ error: "rate_limited" });
    expect(Number(res.headers.get("retry-after"))).toBeGreaterThan(0);
    expect(res.headers.get("cache-control")).toBe("no-store");
    expect(fetchMock).not.toHaveBeenCalled();
    // the same hotkey from another IP is unaffected (no per-hotkey lock-out of the public demo key)
    expect((await GET(await signed({ ip: freshIp() }))).status).toBe(200);
  });

  it("429 at request 121 from one IP across rotating claimed hotkeys", async () => {
    const ip = freshIp();
    for (let i = 0; i < 120; i++) {
      const res = await GET(req(TARGET, { "x-real-ip": ip, "X-Bittensor-Hotkey": `5Rotating${i}` }));
      expect(res.status).toBe(401);
    }
    expect((await GET(await signed({ ip }))).status).toBe(429);
  });

  it("the IP comes from ipAddress() only: a spoofed X-Forwarded-For does not change the limiter key", async () => {
    const ip = freshIp();
    for (let i = 0; i < 30; i++) {
      await GET(req(TARGET, { "x-real-ip": ip, "x-forwarded-for": `203.0.113.${i}`, "X-Bittensor-Hotkey": DEMO_HOTKEY_SS58 }));
    }
    expect((await GET(await signed({ ip, extra: { "x-forwarded-for": "203.0.113.200" } }))).status).toBe(429);
  });

  it("no platform IP (local dev): one shared 'unknown' bucket, whatever X-Forwarded-For says", async () => {
    const hotkey = `5UnknownBucket${Date.now()}`;
    for (let i = 0; i < 30; i++) {
      await GET(req(TARGET, { "x-forwarded-for": `203.0.113.${i}`, "X-Bittensor-Hotkey": hotkey }));
    }
    const res = await GET(req(TARGET, { "x-forwarded-for": "198.51.100.1", "X-Bittensor-Hotkey": hotkey }));
    expect(res.status).toBe(429);
  });

  it("IPv6 callers share one per-IP bucket per /64; another /64 has its own", async () => {
    const prefix = `2001:db8:${(++ipCounter).toString(16)}:1`;
    for (let i = 0; i < 120; i++) {
      // a different address in the same /64 each time, and a different claimed hotkey
      await GET(req(TARGET, { "x-real-ip": `${prefix}::${i.toString(16)}`, "X-Bittensor-Hotkey": `5V6Rotate${i}` }));
    }
    expect((await GET(await signed({ ip: `${prefix}:ffff:ffff:ffff:fffe` }))).status).toBe(429);
    expect((await GET(await signed({ ip: `2001:db8:${(++ipCounter).toString(16)}:2::1` }))).status).toBe(200);
  });

  it("the claimed hotkey is the raw header truncated to 64 chars", async () => {
    const ip = freshIp();
    const long = "5".repeat(64);
    for (let i = 0; i < 30; i++) {
      await GET(req(TARGET, { "x-real-ip": ip, "X-Bittensor-Hotkey": `${long}${i}` }));
    }
    expect((await GET(req(TARGET, { "x-real-ip": ip, "X-Bittensor-Hotkey": `${long}zz` }))).status).toBe(429);
  });
});
