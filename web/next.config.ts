import type { NextConfig } from "next";

// Classic fetch caching (no cacheComponents): every Blob read is a tagged `fetch` with a long
// revalidate, refreshed on demand by POST /api/revalidate. See lib/data.ts for the read budget.
const nextConfig: NextConfig = {
  poweredByHeader: false,
  // dev-only UI-gate fixtures (lib/devFixtures.ts) are read with fs and never reachable on a
  // deploy; keep them out of the traced server bundle too
  outputFileTracingExcludes: { "/**": ["./fixtures/**/*"] },
};

export default nextConfig;
