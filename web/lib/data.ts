/**
 * Typed, validated reads of the public Blob documents (server-side only).
 *
 * Freshness: on-demand, not polling. Every read is a tagged `fetch` held in Next's data cache:
 *   index.json, verdicts/latest.json   tags ["latest"]               revalidate 3600 s
 *   rounds/<id>.json                   tags ["round-<id>", "latest"] revalidate 86400 s once
 *                                      the round is revealed (it never changes again), else 3600 s
 * After each round's writes the validator POSTs /api/revalidate, which expires "latest" (and
 * "round-<id>") at once and again ~65 s later, once Blob's CDN has picked up the overwrite.
 *
 * Read budget (Vercel Blob Hobby: 10,000 simple operations / 30 days; every CDN cache MISS on a
 * blob URL counts; going over locks the store for 30 days). Worst case, charging EVERY read:
 *   pings      24 rounds/day max x 3 documents x 2 passes      = 144/day -> 4,320 / 30 d
 *              (the default 2 h spacing is 12 rounds/day         ->  2,160 / 30 d)
 *   fallback   index + verdicts + newest round, hourly          =  72/day -> 2,160 / 30 d
 *   old rounds ~10 revealed round pages visited a day, daily    =  10/day ->   300 / 30 d
 *   copier adversary + `quantsnare verify`                     ~  50/day -> 1,500 / 30 d
 *   total: 8,280 at 24 rounds/day, 6,120 at the 12/day default (< 10,000)
 * In practice it is far lower: re-reading an unchanged blob is a CDN HIT (not charged; the store
 * holds objects for hours past their 60 s max-age and purges on overwrite), so the settle pass and
 * the hourly fallback are mostly free and each overwrite costs about one MISS: ~3 per round.
 * Never add a short `revalidate`, a cache-busting query or a client-side poll here.
 *
 * Errors: a 404 is null; a malformed document is null plus a console warning; an unreachable store
 * (network error, 5xx) throws FeedUnavailableError, so ISR keeps serving the last good page and a
 * first render falls back to the error boundary instead of caching an error page for an hour.
 */
import type { ZodType } from "zod";
import {
  IndexSchema,
  RoundSchema,
  SignedEnvelopeSchema,
  VerdictPayloadSchema,
  type PublicIndex,
  type PublicRound,
  type RevealedRound,
  type Scoreboard,
  type Series,
  type SignedVerdictList,
} from "./schema";
import { kindRank } from "./status";

export const LATEST_TAG = "latest";
export const roundTag = (id: number) => `round-${id}`;
const FALLBACK_S = 3600;
const REVEALED_S = 86400;

export class FeedUnavailableError extends Error {
  constructor(what: string) {
    super(`round feed unavailable: ${what}`);
    this.name = "FeedUnavailableError";
  }
}

function blobBase(): string {
  const base = process.env.BLOB_BASE_URL?.trim();
  if (!base || base.includes("REPLACE-ME") || !base.startsWith("https://")) {
    throw new FeedUnavailableError("BLOB_BASE_URL is not configured");
  }
  return base.replace(/\/+$/, "");
}

const MALFORMED = Symbol("malformed");

async function readJson(path: string, tags: string[], revalidate: number): Promise<unknown> {
  let res: Response;
  try {
    res = await fetch(`${blobBase()}/${path}`, { next: { tags, revalidate } });
  } catch (err) {
    if (err instanceof FeedUnavailableError) throw err;
    throw new FeedUnavailableError(`${path}: ${(err as Error).name}`);
  }
  if (res.status === 404) return null;
  if (!res.ok) throw new FeedUnavailableError(`${path}: HTTP ${res.status}`);
  try {
    return await res.json();
  } catch {
    return MALFORMED;
  }
}

function validate<T>(path: string, raw: unknown, schema: ZodType<T>): T | null {
  if (raw === null) return null;
  const parsed = raw === MALFORMED ? null : schema.safeParse(raw);
  if (!parsed?.success) {
    const issue = parsed?.error.issues[0];
    console.warn(
      `[data] ignoring malformed ${path}: ${issue ? `${issue.path.join(".") || "(root)"} ${issue.message}` : "invalid JSON"}`,
    );
    return null;
  }
  return parsed.data;
}

async function getIndex(): Promise<PublicIndex | null> {
  return validate("index.json", await readJson("index.json", [LATEST_TAG], FALLBACK_S), IndexSchema);
}

function toRoundId(id: number | string): number | null {
  const n = typeof id === "string" ? (/^\d{1,15}$/.test(id) ? Number(id) : NaN) : id;
  return Number.isSafeInteger(n) && n >= 0 ? n : null;
}

/** Newest first, whatever order the index happens to hold. */
const byIdDesc = (index: PublicIndex) => [...index.rounds].sort((a, b) => b.id - a.id);

async function readRound(id: number, index: PublicIndex | null): Promise<PublicRound | null> {
  const entry = index?.rounds.find((r) => r.id === id);
  if (entry?.status === "failed") return null; // aborted after its commit: no round document
  const revalidate = entry?.status === "revealed" ? REVEALED_S : FALLBACK_S;
  const path = `rounds/${id}.json`;
  const round = validate(path, await readJson(path, [roundTag(id), LATEST_TAG], revalidate), RoundSchema);
  if (round && round.id !== id) {
    console.warn(`[data] ignoring ${path}: it holds round ${round.id}`);
    return null;
  }
  return round;
}

/** One round document. Non-integer or negative ids return null without any fetch. */
export async function getRound(id: number | string): Promise<PublicRound | null> {
  const n = toRoundId(id);
  if (n === null) return null;
  return readRound(n, await getIndex());
}

/**
 * The newest round the index lists that has a document (sealed, revealed or paused).
 * A round still in progress joins the index only at its reveal, so this is usually revealed.
 */
export async function getLatestRound(): Promise<PublicRound | null> {
  const index = await getIndex();
  const entry = index && byIdDesc(index).find((r) => r.status !== "failed");
  return entry ? readRound(entry.id, index) : null;
}

async function getSignedVerdicts(): Promise<SignedVerdictList | null> {
  const path = "verdicts/latest.json";
  const env = validate(path, await readJson(path, [LATEST_TAG], FALLBACK_S), SignedEnvelopeSchema);
  if (!env) return null;
  let raw: unknown;
  try {
    raw = JSON.parse(env.payload_json);
  } catch {
    raw = MALFORMED;
  }
  const payload = validate(`${path} payload_json`, raw, VerdictPayloadSchema);
  return payload
    ? { payloadJson: env.payload_json, signatureHex: env.signature_hex, validatorSs58: env.validator_ss58, payload }
    : null;
}

/** null when index.json does not exist yet (no round has been published) or is malformed. */
export async function getScoreboard(): Promise<Scoreboard | null> {
  const index = await getIndex();
  if (!index) return null;
  const newestRevealed = byIdDesc(index).find((r) => r.status === "revealed");
  const [round, verdicts] = await Promise.all([
    newestRevealed ? readRound(newestRevealed.id, index) : Promise.resolve(null),
    getSignedVerdicts(),
  ]);
  const latestRevealed: RevealedRound | null = round?.status === "revealed" ? round : null;
  return {
    index,
    status: index.status,
    localChain: index.status === "local_chain",
    headline: index.headline,
    latestRevealed,
    noValidVerdicts: latestRevealed !== null && latestRevealed.headline === null,
    verdicts,
  };
}

/**
 * Incentive per miner kind, in the fixed kind order (which also fixes palette slots).
 * Lagged: point {round_id: N} was read at the start of round N + 1 (see `Series`).
 */
export async function getIncentiveSeries(): Promise<Series[]> {
  const index = await getIndex();
  if (!index) return [];
  return Object.entries(index.incentive)
    .map(([kind, points]) => ({ kind, points: [...points].sort((a, b) => a.round_id - b.round_id) }))
    .sort((a, b) => kindRank(a.kind) - kindRank(b.kind) || a.kind.localeCompare(b.kind));
}
