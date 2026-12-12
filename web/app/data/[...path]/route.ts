import { FeedUnavailableError, getPublicDocText, parsePublicDocPath } from "@/lib/data";

/**
 * GET /data/index.json | /data/verdicts/latest.json | /data/rounds/<id>.json
 *
 * The validator's public documents, served from the site's read cache (lib/data.ts) so the store
 * origin is never published (security gate 1, M-1: anyone holding it could spend the store's read
 * quota and lock it for 30 days).
 *
 *   1. the path must be one of the three kinds (lib/data.ts parsePublicDocPath), else 404 before
 *      any read: no dot-segments, encoded slashes, other files or non-canonical round ids
 *   2. the bytes come from the same unstable_cache entries the pages use (getPublicDocText); a round
 *      document only for an id the cached index lists as revealed, else 404 with no round read
 *   3. the query string is never read: it can't change a cache key or cause a read
 *
 * 200: the stored bytes verbatim, public CDN cache (5 min for the "latest" documents, a day and
 * immutable for a revealed round, which never changes). 404 not_found / 503 feed_unavailable:
 * no-store, so an error is never pinned at the CDN.
 */

const LATEST_CACHE = "public, s-maxage=300, stale-while-revalidate=60";
const ROUND_CACHE = "public, s-maxage=86400, immutable";

const COMMON = {
  "content-type": "application/json; charset=utf-8",
  "access-control-allow-origin": "*",
  "x-content-type-options": "nosniff",
};

const error = (status: 404 | 503, code: "not_found" | "feed_unavailable") =>
  new Response(JSON.stringify({ error: code }), { status, headers: { ...COMMON, "cache-control": "no-store" } });

export async function GET(_request: Request, ctx: RouteContext<"/data/[...path]">): Promise<Response> {
  const { path } = await ctx.params;
  const doc = parsePublicDocPath(path);
  if (!doc) return error(404, "not_found");

  let text: string | null;
  try {
    text = await getPublicDocText(doc);
  } catch (err) {
    if (err instanceof FeedUnavailableError) return error(503, "feed_unavailable");
    throw err;
  }
  if (text === null) return error(404, "not_found");

  return new Response(text, {
    status: 200,
    headers: { ...COMMON, "cache-control": doc.kind === "round" ? ROUND_CACHE : LATEST_CACHE },
  });
}
