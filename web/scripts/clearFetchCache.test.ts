import { existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { afterEach, describe, expect, it } from "vitest";
import config from "../playwright.config";
import { clearFetchCache } from "./clear-fetch-cache.mjs";

/*
 * UI gate 1 pass B, concern 3: a real-store `npm run build` leaves Blob reads in
 * .next/cache/fetch-cache, and a later fixture build reused them (an e2e test then rendered real
 * data). The fixture build and the e2e script clear that cache first.
 */
const dirs: string[] = [];
afterEach(() => {
  for (const d of dirs.splice(0)) rmSync(d, { recursive: true, force: true });
});

describe("clearFetchCache", () => {
  it("removes .next/cache/fetch-cache and nothing else", () => {
    const root = mkdtempSync(join(tmpdir(), "qs-fetch-cache-"));
    dirs.push(root);
    mkdirSync(join(root, ".next", "cache", "fetch-cache"), { recursive: true });
    writeFileSync(join(root, ".next", "cache", "fetch-cache", "abc"), "real Blob read");
    mkdirSync(join(root, ".next", "cache", "images"), { recursive: true });
    clearFetchCache(root);
    expect(existsSync(join(root, ".next", "cache", "fetch-cache"))).toBe(false);
    expect(existsSync(join(root, ".next", "cache", "images"))).toBe(true);
  });

  it("is a no-op without a build", () => {
    const root = mkdtempSync(join(tmpdir(), "qs-fetch-cache-"));
    dirs.push(root);
    expect(() => clearFetchCache(root)).not.toThrow();
  });
});

describe("fixture builds start from an empty fetch cache", () => {
  it("the Playwright fixture server clears it before `next build`", () => {
    const server = config.webServer as { command: string };
    expect(server.command).toMatch(/^node scripts\/clear-fetch-cache\.mjs && npx next build && /);
  });

  it("`npm run e2e` clears it before running the fixture suite", () => {
    const pkg = JSON.parse(readFileSync(join(__dirname, "..", "package.json"), "utf8"));
    expect(pkg.scripts.e2e).toMatch(/^node scripts\/clear-fetch-cache\.mjs && playwright test/);
  });
});
