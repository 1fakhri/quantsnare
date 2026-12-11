import { defineConfig, devices } from "@playwright/test";

/*
 * e2e runs against `next build && next start` with the dev-only fixtures switched on locally
 * (QS_FIXTURES=1; never set on Vercel, where fixtures are off regardless). BLOB_BASE_URL points
 * at a dead host so no test can spend Blob read quota.
 */
const PORT = 3123;

export default defineConfig({
  testDir: "e2e",
  fullyParallel: true,
  reporter: "list",
  timeout: 30_000,
  use: { baseURL: `http://localhost:${PORT}` },
  projects: [{ name: "chromium", use: { ...devices["Desktop Chrome"] } }],
  webServer: {
    command: `npx next build && npx next start -p ${PORT}`,
    url: `http://localhost:${PORT}/?fixture=empty`,
    env: {
      QS_FIXTURES: "1",
      BLOB_BASE_URL: "https://e2e-no-blob.invalid",
      NEXT_TELEMETRY_DISABLED: "1",
    },
    timeout: 300_000,
    reuseExistingServer: false,
  },
});
