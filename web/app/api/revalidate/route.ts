import { ipAddress } from "@vercel/functions";
import { revalidateTag } from "next/cache";
import { after } from "next/server";
import { LATEST_TAG, roundTag } from "@/lib/data";
import {
  BodySchema,
  BodyTooLarge,
  SETTLE_MS,
  charge,
  readCappedBody,
  secretMatches,
  secretProblem,
} from "@/lib/revalidate";

// Long enough for the delayed settle pass that runs after the 204.
export const maxDuration = 90;

const status = (code: number, headers?: HeadersInit) => new Response(null, { status: code, headers });

function expire(tags: string[]) {
  for (const tag of tags) revalidateTag(tag, { expire: 0 });
}

/**
 * POST /api/revalidate  (validator ping after a round's Blob writes)
 * header x-revalidate-secret; body {round_id?: int}, at most 1 KB.
 * 204 done | 400 bad body | 401 wrong secret | 413 too large | 429 over 30/h per IP | 500 misconfigured
 */
export async function POST(request: Request): Promise<Response> {
  const secret = process.env.REVALIDATE_SECRET;
  const problem = secretProblem(secret);
  if (problem) {
    console.error(`[revalidate] refusing: ${problem}`);
    return status(500);
  }

  const limited = await charge(ipAddress(request) ?? "unknown");
  if (!limited.ok) return status(429, { "retry-after": String(limited.retryAfterS) });

  if (!secretMatches(request.headers.get("x-revalidate-secret"), secret!)) return status(401);

  let text: string;
  try {
    text = await readCappedBody(request);
  } catch (err) {
    if (err instanceof BodyTooLarge) return status(413);
    throw err;
  }
  let raw: unknown = {};
  if (text.trim()) {
    try {
      raw = JSON.parse(text);
    } catch {
      return status(400);
    }
  }
  const body = BodySchema.safeParse(raw);
  if (!body.success) return status(400);

  const tags = body.data.round_id === undefined ? [LATEST_TAG] : [LATEST_TAG, roundTag(body.data.round_id)];
  expire(tags);
  after(async () => {
    await new Promise((resolve) => setTimeout(resolve, SETTLE_MS));
    expire(tags);
  });
  return status(204);
}
