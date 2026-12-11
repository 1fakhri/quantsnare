import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const revalidateTag = vi.fn();
const afterCallbacks: Array<() => Promise<void> | void> = [];
vi.mock("next/cache", () => ({ revalidateTag: (...a: unknown[]) => revalidateTag(...a) }));
vi.mock("next/server", async (orig) => ({
  ...(await orig<typeof import("next/server")>()),
  after: (cb: () => Promise<void> | void) => afterCallbacks.push(cb),
}));

import { EXAMPLE_SECRET, SETTLE_MS } from "@/lib/revalidate";
import { POST } from "./route";

const SECRET = "k".repeat(64);
let ipCounter = 0;

function req(opts: { secret?: string; body?: string; ip?: string; headers?: Record<string, string> } = {}) {
  const headers: Record<string, string> = {
    "content-type": "application/json",
    "x-real-ip": opts.ip ?? `203.0.113.${++ipCounter}`,
    ...(opts.headers ?? {}),
  };
  if (opts.secret !== undefined) headers["x-revalidate-secret"] = opts.secret;
  return new Request("https://quantsnare.test/api/revalidate", {
    method: "POST",
    headers,
    body: opts.body ?? "{}",
  });
}

beforeEach(() => {
  revalidateTag.mockClear();
  afterCallbacks.length = 0;
  vi.spyOn(console, "error").mockImplementation(() => {});
});
afterEach(() => {
  vi.unstubAllEnvs();
  vi.restoreAllMocks();
  vi.useRealTimers();
});

describe("POST /api/revalidate", () => {
  it.each([
    ["missing", undefined],
    ["short", "x".repeat(31)],
    ["the .env.example value", EXAMPLE_SECRET],
  ])("returns 500 when REVALIDATE_SECRET is %s", async (_why, value) => {
    if (value === undefined) vi.stubEnv("REVALIDATE_SECRET", "");
    else vi.stubEnv("REVALIDATE_SECRET", value);
    const res = await POST(req({ secret: value ?? "" }));
    expect(res.status).toBe(500);
    expect(revalidateTag).not.toHaveBeenCalled();
  });

  it("returns 401 for a wrong or missing secret", async () => {
    vi.stubEnv("REVALIDATE_SECRET", SECRET);
    expect((await POST(req({ secret: "k".repeat(63) + "j" }))).status).toBe(401);
    expect((await POST(req({}))).status).toBe(401);
    expect(revalidateTag).not.toHaveBeenCalled();
  });

  it("returns 204 and revalidates 'latest' and the round's tag", async () => {
    vi.stubEnv("REVALIDATE_SECRET", SECRET);
    const res = await POST(req({ secret: SECRET, body: JSON.stringify({ round_id: 12 }) }));
    expect(res.status).toBe(204);
    expect(revalidateTag.mock.calls.map((c) => c[0])).toEqual(["latest", "round-12"]);
    expect(revalidateTag.mock.calls[0][1]).toEqual({ expire: 0 });
  });

  it("revalidates only 'latest' without a round_id, then again after the Blob CDN settles", async () => {
    vi.useFakeTimers();
    vi.stubEnv("REVALIDATE_SECRET", SECRET);
    const res = await POST(req({ secret: SECRET, body: "" }));
    expect(res.status).toBe(204);
    expect(revalidateTag.mock.calls.map((c) => c[0])).toEqual(["latest"]);
    expect(afterCallbacks).toHaveLength(1);
    const pending = afterCallbacks[0]();
    await vi.advanceTimersByTimeAsync(SETTLE_MS);
    await pending;
    expect(revalidateTag.mock.calls.map((c) => c[0])).toEqual(["latest", "latest"]);
  });

  it("rejects a bad body: 400 for a non-integer round_id or bad JSON, 413 over 1 KB", async () => {
    vi.stubEnv("REVALIDATE_SECRET", SECRET);
    expect((await POST(req({ secret: SECRET, body: '{"round_id":1.5}' }))).status).toBe(400);
    expect((await POST(req({ secret: SECRET, body: '{"round_id":-1}' }))).status).toBe(400);
    expect((await POST(req({ secret: SECRET, body: "{nope" }))).status).toBe(400);
    const big = JSON.stringify({ round_id: 1, pad: "x".repeat(1100) });
    expect((await POST(req({ secret: SECRET, body: big }))).status).toBe(413);
    expect(revalidateTag).not.toHaveBeenCalled();
  });

  it("rate-limits 30 per hour per IP; wrong secrets count; over the limit is 429", async () => {
    vi.stubEnv("REVALIDATE_SECRET", SECRET);
    const ip = "198.51.100.77";
    for (let i = 0; i < 10; i++) expect((await POST(req({ ip, secret: "wrong" }))).status).toBe(401);
    for (let i = 0; i < 20; i++) expect((await POST(req({ ip, secret: SECRET }))).status).toBe(204);
    const over = await POST(req({ ip, secret: SECRET }));
    expect(over.status).toBe(429);
    expect(over.headers.get("retry-after")).toMatch(/^\d+$/);
    // another IP is unaffected
    expect((await POST(req({ ip: "198.51.100.78", secret: SECRET }))).status).toBe(204);
  });
});
