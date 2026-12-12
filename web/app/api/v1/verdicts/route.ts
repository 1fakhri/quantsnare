import { ipAddress } from "@vercel/functions";
import { DEMO_HOTKEY_SS58, HEADERS, NonceStore, verifyBtauth } from "@/lib/btauth";
import { apiBody } from "@/lib/buyerApi";
import { FeedUnavailableError, getApiView } from "@/lib/data";
import { chargeApi } from "@/lib/limiter";

/**
 * GET /api/v1/verdicts?model=<model>   the validator's signed buyer list, for btauth/1 callers.
 *
 * Order (security recipes §1–3; Task 15 rulings):
 *   1. any declared body (content-length > 0, or transfer-encoding) on this GET -> 413, before anything
 *   2. client IP from ipAddress(request) only ("unknown" off Vercel: one shared bucket)
 *   3. charge the limiter on (claimed hotkey, IP) and IP -> 429 + Retry-After
 *   4. read index.json + verdicts/latest.json from the read cache (lib/data.ts; never a per-request Blob
 *      read); the receiver is the list's validator_ss58 -> 503 when there is no list
 *   5. btauth/1: receiver, freshness (30 s), signature -> 401 (generic)
 *   6. caller: registered_hotkeys from the index, or the public demo hotkey -> 403, checked before
 *      the nonce is recorded (an outsider's valid signatures never fill the nonce store)
 *   7. the nonce -> 401 on a replay
 *   8. ?model= -> 400 missing, 404 not the signed list's model
 * The data read (4) sits before verification because the receiver comes from the signed list; it
 * is a read-cache hit (missing documents included), so unauthenticated traffic still costs no Blob operation.
 *
 * 200: lib/buyerApi.ts apiBody. Every response is Cache-Control: no-store (it depends on auth).
 */

/** Per instance; a cross-instance replay inside the 30 s window is a documented known limit. */
const nonces = new NonceStore();

type ErrorCode =
  | "missing_model"
  | "unauthorized"
  | "not_registered"
  | "unknown_model"
  | "body_not_allowed"
  | "rate_limited"
  | "no_revealed_round"
  | "feed_unavailable";

function reply(status: number, body: object, headers: Record<string, string> = {}) {
  return Response.json(body, { status, headers: { "cache-control": "no-store", ...headers } });
}

const error = (status: number, code: ErrorCode, extra: object = {}, headers: Record<string, string> = {}) =>
  reply(status, { error: code, ...extra }, headers);

/**
 * A GET carries no body: any declared one is refused before anything else. This subsumes the
 * 4 KB request cap (content-length > 4096), and nothing is ever read from the stream.
 */
function hasBody(request: Request): boolean {
  if (request.headers.has("transfer-encoding")) return true;
  const length = request.headers.get("content-length");
  return length !== null && Number(length) !== 0;
}

/**
 * The target a caller signed ("path?query as sent"). Vercel hands the function a re-encoded query
 * (`?model=qwen/qwen3.8-27b` arrives as `?model=qwen%2Fqwen3.8-27b`), so the sent spelling is lost:
 * accept the received form and the same query with the RFC 3986 query-safe `/` `:` `@` unescaped.
 * Both spell the same request (the model is then matched on its parsed value), so this widens
 * nothing; at most two signature checks.
 */
function receivedTargets(url: URL): string[] {
  const received = url.pathname + url.search;
  const unescaped = url.pathname + url.search.replace(/%2F/gi, "/").replace(/%3A/gi, ":").replace(/%40/gi, "@");
  return [received, unescaped];
}

export async function GET(request: Request): Promise<Response> {
  if (hasBody(request)) return error(413, "body_not_allowed");

  const ip = ipAddress(request) ?? "unknown";
  const charged = await chargeApi(request.headers.get(HEADERS.hotkey), ip);
  if (!charged.ok) return error(429, "rate_limited", {}, { "retry-after": String(charged.retryAfterS) });

  let view: Awaited<ReturnType<typeof getApiView>>;
  try {
    view = await getApiView();
  } catch (err) {
    if (err instanceof FeedUnavailableError) return error(503, "feed_unavailable");
    throw err;
  }
  const list = view.verdicts;
  if (!list || !list.validatorSs58) return error(503, "no_revealed_round");

  const url = new URL(request.url);
  const registered = new Set(view.index?.registered_hotkeys ?? []);
  const auth = await verifyBtauth(request.headers, new Uint8Array(), {
    method: request.method,
    target: receivedTargets(url),
    selfSs58: list.validatorSs58,
    nonceStore: nonces,
    allowed: (sender) => sender === DEMO_HOTKEY_SS58 || registered.has(sender),
  });
  if (!auth.ok) {
    if (auth.reason === "not_allowed") return error(403, "not_registered");
    if (auth.reason === "nonce_store_full") return error(429, "rate_limited", {}, { "retry-after": "60" });
    return error(401, "unauthorized");
  }

  const model = url.searchParams.get("model");
  if (!model) return error(400, "missing_model");
  if (model !== list.payload.model) return error(404, "unknown_model", { models: [list.payload.model] });

  return reply(200, apiBody(list));
}
