import { defineConfig, devices } from "@playwright/test";

/*
 * Production project: the static build exactly as deployed (fixtures off, `/` prerendered),
 * served locally by `next build && next start`, reading the real public Blob store.
 * Cost: the build prerenders `/` once (index.json, the latest round, verdicts/latest.json = 3
 * reads); every request after that is served from the prerender / data cache.
 *
 *   BLOB_BASE_URL=https://<store>.public.blob.vercel-storage.com npx playwright test -c playwright.prod.config.ts
 */
const PORT = 3125;
const blob = process.env.BLOB_BASE_URL;
if (!blob?.startsWith("https://")) throw new Error("set BLOB_BASE_URL to the public Blob store for the production e2e");

export default defineConfig({
  testDir: "e2e/prod",
  reporter: "list",
  timeout: 30_000,
  use: { baseURL: `http://localhost:${PORT}` },
  projects: [{ name: "prod-static", use: { ...devices["Desktop Chrome"] } }],
  webServer: {
    command: `npx next build && npx next start -p ${PORT}`,
    url: `http://localhost:${PORT}/`,
    env: { BLOB_BASE_URL: blob, QS_FIXTURES: "", NEXT_TELEMETRY_DISABLED: "1" },
    timeout: 300_000,
    reuseExistingServer: false,
  },
});
