/**
 * Deletes .next/cache/fetch-cache (the data cache of `fetch` reads) before a fixture build.
 *
 * A real-store `npm run build` leaves its Blob reads in that cache, and a later fixture build
 * (QS_FIXTURES=1, dead Blob host) reused them, so an e2e test rendered real data and failed
 * (UI gate 1 pass B, concern 3). The Playwright fixture server and `npm run e2e` run this first.
 * Everything else under .next/cache is kept.
 *
 *   node scripts/clear-fetch-cache.mjs
 */
import { rmSync } from "node:fs";
import { join, resolve } from "node:path";
import { fileURLToPath } from "node:url";

/** Removes `<root>/.next/cache/fetch-cache` if it exists; returns the path. */
export function clearFetchCache(root = process.cwd()) {
  const dir = join(root, ".next", "cache", "fetch-cache");
  rmSync(dir, { recursive: true, force: true });
  return dir;
}

if (process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  console.log(`cleared ${clearFetchCache()}`);
}
