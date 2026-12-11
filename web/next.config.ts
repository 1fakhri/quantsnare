import type { NextConfig } from "next";

// Classic fetch caching (no cacheComponents): every Blob read is a tagged `fetch` with a long
// revalidate, refreshed on demand by POST /api/revalidate. See lib/data.ts for the read budget.
const nextConfig: NextConfig = {
  poweredByHeader: false,
};

export default nextConfig;
