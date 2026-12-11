import { readdirSync } from "node:fs";
import { join } from "node:path";
import { afterEach, describe, expect, it, vi } from "vitest";
import { FIXTURE_NAMES, fixturesEnabled, loadFixture } from "./devFixtures";

afterEach(() => {
  vi.unstubAllEnvs();
});

describe("fixturesEnabled (dev-only UI-gate states)", () => {
  it("is never on for a Vercel deploy, whatever else is set", () => {
    expect(fixturesEnabled({ NODE_ENV: "production", VERCEL: "1", VERCEL_ENV: "production", QS_FIXTURES: "1" })).toBe(false);
    expect(fixturesEnabled({ NODE_ENV: "development", VERCEL: "1", QS_FIXTURES: "1" })).toBe(false);
    expect(fixturesEnabled({ NODE_ENV: "production", VERCEL_ENV: "preview", QS_FIXTURES: "1" })).toBe(false);
  });

  it("is off in a production build unless QS_FIXTURES=1 is set locally", () => {
    expect(fixturesEnabled({ NODE_ENV: "production" })).toBe(false);
    expect(fixturesEnabled({ NODE_ENV: "production", QS_FIXTURES: "true" })).toBe(false);
    expect(fixturesEnabled({ NODE_ENV: "production", QS_FIXTURES: "1" })).toBe(true);
  });

  it("is on for next dev", () => {
    expect(fixturesEnabled({ NODE_ENV: "development" })).toBe(true);
  });

  it("reads process.env by default", () => {
    vi.stubEnv("NODE_ENV", "production");
    vi.stubEnv("QS_FIXTURES", "");
    expect(fixturesEnabled()).toBe(false);
  });
});

describe("loadFixture", () => {
  it("refuses everything while fixtures are disabled", async () => {
    vi.stubEnv("NODE_ENV", "production");
    vi.stubEnv("QS_FIXTURES", "");
    expect(await loadFixture("revealed")).toBeNull();
  });

  it("refuses names outside the list (no path tricks)", async () => {
    vi.stubEnv("NODE_ENV", "development");
    expect(await loadFixture("../package")).toBeNull();
    expect(await loadFixture("nope")).toBeNull();
  });

  it("every listed fixture exists on disk and every file is listed", async () => {
    const files = readdirSync(join(process.cwd(), "fixtures"))
      .filter((f) => f.endsWith(".json"))
      .map((f) => f.replace(/\.json$/, ""))
      .sort();
    expect(files).toEqual([...FIXTURE_NAMES].sort());
  });

  it("time-shifts a fixture so its 'now' is the real now", async () => {
    vi.stubEnv("NODE_ENV", "development");
    const now = Date.parse("2027-01-01T00:00:00Z");
    const fx = await loadFixture("sealed", now);
    expect(fx).not.toBeNull();
    const index = fx!.docs["index.json"] as { updated_at: string; rounds: { status: string; reveal_drand_round?: number }[] };
    // the sealed fixture's index was written 2 min before its "now"
    expect(Date.parse(index.updated_at)).toBe(now - 2 * 60_000);
    const sealed = index.rounds.find((r) => r.status === "sealed")!;
    const revealAt = (1692803367 + (sealed.reveal_drand_round! - 1) * 3) * 1000;
    // reveals 2 min 13 s after "now" (within one 3 s drand period)
    expect(Math.abs(revealAt - (now + 133_000))).toBeLessThanOrEqual(3000);
  });
});
