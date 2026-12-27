/**
 * Typed, validated reads of the public Blob documents (server-side only).
 *
 * Freshness: on-demand, not polling. Every read is one `unstable_cache` entry per document (the
 * only cache layer: Next runs the fetch inside it as no-store), with tags and revalidate:
 *   index.json, verdicts/latest.json   tags ["latest"]       revalidate 7200 s (= round spacing)
 *   rounds/<id>.json                   tags ["round-<id>"]   revalidate 86400 s; fetched ONLY for
 *                                      ids the index lists as "revealed" (a revealed round never
 *                                      changes, so pings never touch it)
 * A round in progress is never fetched: its sealed details are in its index entry (ruling B).
 * After each publishing step (the seal-time index write and the reveal) the validator POSTs
 * /api/revalidate, which expires "latest" (and "round-<id>") at once and again ~65 s later, once
 * Blob's CDN has picked up the overwrite.
 *
 * Read budget (Vercel Blob Hobby: 10,000 simple operations / 30 days; every CDN cache MISS on a
 * blob URL counts; going over locks the store for 30 days). Worst case, charging EVERY read:
 *   pings      bounded by the validator's own Blob write cap: <= 2 pings per 4 writes. The seal
 *              ping re-reads index + verdicts, the reveal ping index + verdicts + the round,
 *              each twice (immediate + settle pass) = 10 reads per round
 *              QS_BLOB_MAX_WRITES_30D 1,500 -> <= 375 rounds -> 3,750 / 30 d
 *              (even at the Hobby hard limit of 2,000 writes: 500 rounds -> 5,000 / 30 d)
 *   fallback   index + verdicts every 2 h                     =  24/day ->   720 / 30 d
 *   old rounds at most the 50 indexed revealed rounds, daily  <= 50/day -> 1,500 / 30 d
 *   copier adversary (reads the store directly)               ~  50/day -> 1,500 / 30 d
 *   `quantsnare verify` reads through this site's /data proxy (the route below), so it shares
 *              the cached entries and adds nothing here; it can't read a round outside the
 *              50-round index (it says so and takes --base-url for a mirror)
 *   unlisted / 404 round ids: 0 (never fetched)
 *   missing documents: 0 extra. The entry keeps a 404 (or whole bytes that aren't JSON) as a value,
 *              unlike Next's fetch cache, which keeps only 200s: a missing index.json or
 *              verdicts/latest.json costs one read per ping or 2 h fallback, the same lines as
 *              above, however often pages or the API ask
 *   outages:   a failed read (network, 5xx, a body cut off mid-stream) throws and is never an
 *              entry; each instance remembers it for FAILURE_MEMO_S = 60 s and answers
 *              FeedUnavailableError without a fetch meanwhile
 *   deploys:   the entry key includes the closure's source text, so a build that changes it starts
 *              cold: about one read per document per such deploy (mostly CDN HITs), negligible
 *   total <= 7,470 at the configured write cap (8,720 at the Hobby write limit), < 10,000
 * In practice it is far lower: re-reading an unchanged blob is a CDN HIT (not charged; the store
 * holds objects for hours past their 60 s max-age and purges on overwrite), so the settle pass and
 * the fallback are mostly free and each overwrite costs about one MISS: ~4 per round.
 * Never add a short `revalidate`, a cache-busting query, a client-side poll, or a fetch of a
 * round id the index does not list as revealed.
 *
 * Page cadence: app/page.tsx re-renders at most every 300 s (`export const revalidate`). That only
 * re-runs the render (fresh relative times, staleness, the reveal clock); the cached reads below keep
 * their own revalidate, so a page re-render is served from the read cache and costs no Blob read.
 *
 * Known-truth lookback (Task 12): at most 5 revealed round documents per data-cache period, each
 * cached 24 h like any revealed round, so it adds nothing beyond the "old rounds" line above.
 *
 * Round view (Task 13, /rounds/[id], revalidate 300): one index read (the shared "latest" entry)
 * plus that round's document only when the index lists it as revealed. A build prerenders the
 * newest 5 revealed ids (<= 5 round reads per build, all inside the "old rounds" set). Unknown,
 * sealed, failed, paused or out-of-window ids cost 0 round reads; non-integer ids 404 before any
 * read. So the page adds nothing beyond the lines above.
 *
 * History (getHistory: /, /judge and /miners): every revealed round the index lists (at most 50),
 * each cached 24 h, because only a round's document says which chain it ran on. These are the "old
 * rounds" line above, in one shared cache entry per round: the three pages together add at most 50
 * reads a day. A cold cache reads them in parallel once. Failed, sealed and paused entries are never
 * read. The /miners table uses the newest MINERS_LOOKBACK_ROUNDS = 10 of the current chain's.
 *
 * Buyer API (Task 15, GET /api/v1/verdicts, dynamic per request): index.json (registered_hotkeys)
 * and verdicts/latest.json through getApiView, both the shared "latest" data-cache entries above.
 * A call never reads the store itself, present or missing (the route test counts fetches, their
 * cache options and the cache entries' tags, including repeated 503s while the list is missing and
 * a 60 s quiet period after a failed read), so API traffic adds nothing to the budget; it is also
 * rate-limited before any read. Pages share the same read path, so the same holds for them.
 *
 * Public documents (security gate 1, GET /data/<doc>, app/data/[...path]/route.ts): the site
 * republishes index.json, verdicts/latest.json and revealed rounds/<id>.json from these same entries
 * (getPublicDocText; the entry keeps the stored bytes, so they are served verbatim), so the store
 * origin is never published and nobody outside can spend its read quota. The route ignores the
 * query string and reads round documents only for ids the index lists as revealed, so it adds
 * nothing to the budget; its CDN cache (s-maxage) means most requests never reach the function.
 *
 * Errors: a 404 is null; a malformed document is null plus a console warning; an unreachable store
 * (network error, 5xx) throws FeedUnavailableError, so ISR keeps serving the last good page and a
 * first render falls back to the error boundary instead of caching an error page.
 */
import "server-only";
import { unstable_cache } from "next/cache";
import type { ZodType } from "zod";
import {
  IndexSchema,
  PlanSchema,
  RoundSchema,
  SignedEnvelopeSchema,
  VerdictPayloadSchema,
  type PublicIndex,
  type PublicRound,
  type RevealedRound,
  type Scoreboard,
  type SealedEntry,
  type RoundChain,
  type Series,
  type SignedVerdictList,
} from "./schema";
import { knownTruthRows, type KnownTruthRow } from "./board";
import { canonicalJson } from "./canonical";
import { chartSeries, incentiveSeries } from "./miners";
import { chainScope, sameChain, type ChainScope } from "./scope";
import { isLocalNetwork } from "./status";

export const LATEST_TAG = "latest";
export const roundTag = (id: number) => `round-${id}`;
const LATEST_S = 7200;
const REVEALED_S = 86400;

/** The public documents' paths in the store (and, under /data/, on the site). */
const INDEX_PATH = "index.json";
const LATEST_PATH = "verdicts/latest.json";
const roundPath = (id: number) => `rounds/${id}.json`;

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

/**
 * Reads one public document: its parsed JSON, null for a 404, MALFORMED for unparseable bytes.
 * Throws FeedUnavailableError when the store can't be reached.
 */
export type DocReader = (path: string, tags: string[], revalidate: number) => Promise<unknown>;

/**
 * What a read found, as a plain JSON value so Next's cache can hold it (misses included). A found
 * document keeps its bytes exactly as stored (already checked to parse), so /data can serve them
 * verbatim and every reader parses the same text.
 */
type ReadOutcome = { found: true; text: string } | { found: false; malformed: boolean };

/**
 * The cache entry key prefix. Bump it whenever ReadOutcome's shape changes: Next keys an entry by the
 * closure's source text plus these parts, and that closure doesn't change, so an entry written by an
 * older build (Vercel keeps the data cache across deploys) would otherwise come back in the old shape.
 * v2: { found: true, text } replaced { found: true, body } (the /data proxy, security gate 1).
 */
const ENTRY_KEY = "qs-blob-doc-v2";

async function fetchDoc(path: string, tags: string[], revalidate: number): Promise<ReadOutcome> {
  let res: Response;
  try {
    res = await fetch(`${blobBase()}/${path}`, { next: { tags, revalidate } });
  } catch (err) {
    if (err instanceof FeedUnavailableError) throw err;
    throw new FeedUnavailableError(`${path}: ${(err as Error).name}`);
  }
  if (res.status === 404) return { found: false, malformed: false };
  if (!res.ok) throw new FeedUnavailableError(`${path}: HTTP ${res.status}`);
  // Inside unstable_cache the fetch is no-store, so the body streams from the network: a dropped
  // connection here is the store being unreachable (thrown, never cached), not a malformed document.
  let text: string;
  try {
    text = await res.text();
  } catch (err) {
    throw new FeedUnavailableError(`${path}: body ${(err as Error).name}`);
  }
  try {
    JSON.parse(text);
  } catch {
    return { found: false, malformed: true }; // bytes arrived whole and aren't JSON: cached like a 404
  }
  return { found: true, text };
}

/** A failed read answers again without a fetch for this long (per instance): an outage isn't hammered. */
export const FAILURE_MEMO_S = 60;
const failures = new Map<string, { until: number; message: string }>();

/** Test hook (vitest.setup.ts): forget remembered store failures. */
export function forgetFeedFailures() {
  failures.clear();
}

/** One document's cache entry. Throws FeedUnavailableError when the store can't be reached. */
async function blobEntry(path: string, tags: string[], revalidate: number): Promise<ReadOutcome> {
  const failed = failures.get(path);
  if (failed && Date.now() < failed.until) throw new FeedUnavailableError(failed.message);
  let outcome: ReadOutcome;
  try {
    // The only cache layer (the fetch inside runs no-store). It keeps a 404 or bad JSON as a value,
    // under the document's tags and revalidate, so a missing document is re-read once per ping or
    // fallback, not per call. A throw is never stored: the failure memo above covers it.
    outcome = await unstable_cache(() => fetchDoc(path, tags, revalidate), [ENTRY_KEY, path], { tags, revalidate })();
  } catch (err) {
    if (err instanceof FeedUnavailableError && !err.message.includes("BLOB_BASE_URL")) {
      failures.set(path, { until: Date.now() + FAILURE_MEMO_S * 1000, message: err.message.replace(/^round feed unavailable: /, "") });
    }
    throw err;
  }
  failures.delete(path);
  return outcome;
}

/** An entry as the feed reads it: the parsed document, null for a 404, MALFORMED for bad bytes. */
const entryValue = (outcome: ReadOutcome): unknown =>
  outcome.found ? JSON.parse(outcome.text) : outcome.malformed ? MALFORMED : null;

const blobRead: DocReader = async (path, tags, revalidate) => entryValue(await blobEntry(path, tags, revalidate));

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

/** Why a round has no document to show. `unreadable`: listed as revealed, but its document is missing or malformed. */
export type RoundMiss = "not_found" | "failed" | "sealed" | "paused_credit" | "older_than_window" | "unreadable";
export type RoundLookup = { round: RevealedRound; reason: null } | { round: null; reason: RoundMiss };

/**
 * Known-truth lookback result: the newest round (of at most 5 read) with a declared-fp4 target.
 * `reference`: that round's health.reference (the reference it was audited against), when recorded.
 */
export type KnownTruth =
  | { roundId: number; rows: KnownTruthRow[]; scanned: number; reference?: string }
  | { roundId: null; rows: []; scanned: number };
export const KNOWN_TRUTH_MAX_ROUNDS = 5;

/** Every revealed round the index lists whose document reads, newest first, and what counts. */
export type History = { rounds: RevealedRound[]; chains: Record<number, RoundChain>; scope: ChainScope };

/** The /miners page: the incentive series and the newest current-chain rounds for the per-miner table. */
export type MinersView = {
  index: PublicIndex | null;
  series: Series[];
  rounds: RevealedRound[];
  /** By round id, for the rounds whose document could be read. */
  chains: Record<number, RoundChain>;
  /** null with no index. */
  scope: ChainScope | null;
};
export const MINERS_LOOKBACK_ROUNDS = 10;

/** A route or API id as a round number: a non-negative safe integer, else null. */
export function toRoundId(id: number | string): number | null {
  const n = typeof id === "string" ? (/^\d{1,15}$/.test(id) ? Number(id) : NaN) : id;
  return Number.isSafeInteger(n) && n >= 0 ? n : null;
}

/** Newest first, whatever order the index happens to hold. */
const byIdDesc = (index: PublicIndex) => [...index.rounds].sort((a, b) => b.id - a.id);

/**
 * The data layer over one document source. The app uses the Blob feed below; dev-only UI-gate
 * fixtures (lib/devFixtures.ts) use an in-memory map with exactly the same validation.
 */
export function makeFeed(read: DocReader) {
  async function getIndex(): Promise<PublicIndex | null> {
    return validate(INDEX_PATH, await read(INDEX_PATH, [LATEST_TAG], LATEST_S), IndexSchema);
  }



  /**
   * Reads rounds/<id>.json only when the index lists `id` as revealed; everything else is answered
   * from the index without a Blob read (each unlisted id fetched would be a new cache entry and a
   * Blob read, so any visitor could spend the read quota).
   */
  async function readRound(id: number, index: PublicIndex | null): Promise<RoundLookup> {
    if (!index) return { round: null, reason: "not_found" };
    const entry = index.rounds.find((r) => r.id === id);
    if (!entry) {
      const older = index.rounds.length > 0 && id < Math.min(...index.rounds.map((r) => r.id));
      return { round: null, reason: older ? "older_than_window" : "not_found" };
    }
    if (entry.status !== "revealed") return { round: null, reason: entry.status };
    const path = roundPath(id);
    const round = validate(path, await read(path, [roundTag(id)], REVEALED_S), RoundSchema);
    if (!round) return { round: null, reason: "unreadable" };
    if (round.id !== id) {
      console.warn(`[data] ignoring ${path}: it holds round ${round.id}`);
      return { round: null, reason: "unreadable" };
    }
    // a CDN copy that still predates the reveal: never shown as revealed, never with a plan
    if (round.status !== "revealed") return { round: null, reason: "sealed" };
    if (round.plan_canonical === undefined) return { round, reason: null };
    // what is shown is what was hashed: the plan comes from the exact published bytes
    let raw: unknown;
    try {
      raw = JSON.parse(round.plan_canonical);
    } catch {
      raw = MALFORMED;
    }
    const plan = validate(`${path} plan_canonical`, raw, PlanSchema);
    if (!plan) return { round: null, reason: "unreadable" };
    // the plan must be this round's, and the bytes its canonical encoding (no spacing, reordering or
    // duplicate keys that parse to something other than what was hashed); null = not determinable here
    const reencoded = canonicalJson(raw);
    if (plan.round_id !== id || (reencoded !== null && reencoded !== round.plan_canonical)) {
      console.warn(`[data] ignoring ${path}: plan_canonical isn't round ${id}'s canonical plan`);
      return { round: null, reason: "unreadable" };
    }
    return { round: { ...round, plan }, reason: null };
  }

  /**
   * The round page's data: the index (one cached read) and the round's lookup. A round document is
   * read only when the index lists the id as revealed; unknown, failed, paused, sealed and older ids
   * cost nothing beyond the cached index.json. Invalid ids read nothing at all.
   */
  async function getRoundView(id: number | string): Promise<{ index: PublicIndex | null; lookup: RoundLookup }> {
    const n = toRoundId(id);
    if (n === null) return { index: null, lookup: { round: null, reason: "not_found" } };
    const index = await getIndex();
    return { index, lookup: await readRound(n, index) };
  }

  /** A round with the reason it is missing. Invalid ids are "not_found" without any fetch. */
  async function lookupRound(id: number | string): Promise<RoundLookup> {
    return (await getRoundView(id)).lookup;
  }

  /** One revealed round document, or null (see lookupRound for why). */
  async function getRound(id: number | string): Promise<PublicRound | null> {
    return (await lookupRound(id)).round;
  }

  /** The newest revealed round. A round in progress has no document: see Scoreboard.inProgress. */
  async function getLatestRound(): Promise<PublicRound | null> {
    const index = await getIndex();
    const entry = index && byIdDesc(index).find((r) => r.status === "revealed");
    return entry ? (await readRound(entry.id, index)).round : null;
  }

  async function getSignedVerdicts(): Promise<SignedVerdictList | null> {
    const path = LATEST_PATH;
    const env = validate(path, await read(path, [LATEST_TAG], LATEST_S), SignedEnvelopeSchema);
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

  /**
   * The buyer API's data: the index (for registered_hotkeys) and the signed list, both from the
   * cached "latest" reads. Either may be null (missing or malformed).
   */
  async function getApiView(): Promise<{ index: PublicIndex | null; verdicts: SignedVerdictList | null }> {
    const [index, verdicts] = await Promise.all([getIndex(), getSignedVerdicts()]);
    return { index, verdicts };
  }

  /** null when index.json does not exist yet (no round has been published) or is malformed. */
  async function getScoreboard(): Promise<Scoreboard | null> {
    const index = await getIndex();
    if (!index) return null;
    const ordered = byIdDesc(index);
    const newestRevealed = ordered.find((r) => r.status === "revealed");
    const [lookup, verdicts] = await Promise.all([
      newestRevealed ? readRound(newestRevealed.id, index) : Promise.resolve(null),
      getSignedVerdicts(),
    ]);
    const latestRevealed = lookup?.round ?? null;
    const newest = ordered[0];
    const inProgress: SealedEntry | null = newest?.status === "sealed" ? newest : null;
    return {
      index,
      status: index.status,
      // paused_credit overwrites "local_chain" in status, so the network decides too
      localChain: index.status === "local_chain" || isLocalNetwork(index.network),
      headline: index.headline,
      latestRevealed,
      inProgress,
      noValidVerdicts: latestRevealed !== null && latestRevealed.headline === null,
      verdicts,
    };
  }

  /**
   * Incentive per miner kind, in the fixed kind order (which also fixes palette slots).
   * Lagged: point {round_id: N} was read at the start of round N + 1 (see `Series`).
   */
  async function getIncentiveSeries(): Promise<Series[]> {
    const index = await getIndex();
    return index ? incentiveSeries(index) : [];
  }

  /**
   * The index's revealed rounds (at most 50, each cached 24 h): only a round's own document says
   * which chain it ran on. A round that fails to load is left out of every figure.
   */
  async function getHistory(index: PublicIndex): Promise<History> {
    const ids = byIdDesc(index)
      .filter((r) => r.status === "revealed")
      .map((r) => r.id);
    const looked = await Promise.all(
      ids.map((id) =>
        readRound(id, index).catch((err: unknown) => {
          console.warn(`[data] round ${id} left out: ${(err as Error).message}`);
          return null;
        }),
      ),
    );
    const rounds = looked.flatMap((l) => (l?.round ? [l.round] : []));
    const chains: Record<number, RoundChain> = {};
    for (const r of rounds) chains[r.id] = { network: r.network, netuid: r.netuid };
    return { rounds, chains, scope: chainScope(index, chains) };
  }

  /**
   * The /miners page's data: one index read (the series comes with it) and the history above. The
   * table's rounds are the newest MINERS_LOOKBACK_ROUNDS on the current chain, newest first.
   */
  async function getMinersView(): Promise<MinersView> {
    const index = await getIndex();
    if (!index) return { index: null, series: [], rounds: [], chains: {}, scope: null };
    const { rounds, chains, scope } = await getHistory(index);
    return {
      index,
      series: chartSeries(incentiveSeries(index), index, chains),
      rounds: rounds.filter((r) => scope.current.has(r.id)).slice(0, MINERS_LOOKBACK_ROUNDS),
      chains,
      scope,
    };
  }

  /** A revealed round listed in `index`, or null (no read unless the index lists it as revealed). */
  async function getRevealedRound(id: number, index: PublicIndex): Promise<RevealedRound | null> {
    return (await readRound(id, index)).round;
  }

  /**
   * Targets declaring fp4 in the latest revealed round, else the newest earlier revealed round
   * that sampled one. Reads at most KNOWN_TRUTH_MAX_ROUNDS round documents in all (the latest
   * one is reused from the scoreboard), each cached 24 h.
   */
  async function findKnownTruth(sb: Scoreboard): Promise<KnownTruth> {
    const candidates = byIdDesc(sb.index)
      .filter((r) => r.status === "revealed")
      .slice(0, KNOWN_TRUTH_MAX_ROUNDS);
    let scanned = 0;
    for (const entry of candidates) {
      const round =
        sb.latestRevealed?.id === entry.id ? sb.latestRevealed : (await readRound(entry.id, sb.index)).round;
      // a local-chain round is never shown as the current subnet's finding
      if (round && !sameChain(round, sb.index)) continue;
      scanned += 1;
      if (!round) continue;
      const rows = knownTruthRows(round);
      if (rows.length) {
        const reference = round.health?.reference;
        return { roundId: round.id, rows, scanned, ...(reference ? { reference } : {}) };
      }
    }
    return { roundId: null, rows: [], scanned };
  }

  return {
    getIndex,
    getScoreboard,
    getRound,
    lookupRound,
    getRoundView,
    getLatestRound,
    getIncentiveSeries,
    getHistory,
  getMinersView,
    getRevealedRound,
    findKnownTruth,
    getApiView,
    getSignedVerdicts,
  };
}

export type Feed = ReturnType<typeof makeFeed>;

/** The production feed: the public Blob documents. */
export const blobFeed: Feed = makeFeed(blobRead);
export const {
  getScoreboard,
  getRound,
  lookupRound,
  getRoundView,
  getLatestRound,
  getIncentiveSeries,
  getHistory,
  getMinersView,
  getRevealedRound,
  findKnownTruth,
  getApiView,
} = blobFeed;

/** A document the site republishes under /data/ (app/data/[...path]/route.ts). */
export type PublicDoc = { kind: "index" } | { kind: "latest" } | { kind: "round"; id: number };

/**
 * The /data/ allowlist, matched on the decoded path segments exactly as the route receives them:
 * index.json, verdicts/latest.json, rounds/<canonical integer>.json. Anything else is null and is
 * answered before any read, so a dot-segment, an encoded slash (it arrives inside one segment), a
 * leading zero or a sign never reaches the store, and every allowed path maps to one cache entry.
 */
export function parsePublicDocPath(segments: readonly string[]): PublicDoc | null {
  const [a, b, ...rest] = segments;
  if (rest.length > 0) return null;
  if (b === undefined) return a === INDEX_PATH ? { kind: "index" } : null;
  if (a === "verdicts" && b === "latest.json") return { kind: "latest" };
  const m = a === "rounds" ? /^(0|[1-9]\d{0,14})\.json$/.exec(b) : null;
  const id = m ? toRoundId(m[1]) : null;
  return id === null ? null : { kind: "round", id };
}

/**
 * The exact stored bytes of a public document, from the same cache entries the pages read (no other
 * read path, no fetch outside unstable_cache), or null when the site would not show it: missing,
 * malformed, failing its schema, or a round the cached index doesn't list as revealed (no round read
 * then, the same rules and reasons as getRound). Throws FeedUnavailableError when the store can't
 * be reached.
 *
 * Read budget: nothing beyond the header's lines. index.json and verdicts/latest.json are the
 * shared "latest" entries; a round document is read only for ids the index lists as revealed, each
 * cached 24 h. A request is one feed call over those entries, whatever its query string.
 */
export async function getPublicDocText(doc: PublicDoc): Promise<string | null> {
  const texts = new Map<string, string>();
  // the production reader, also keeping each found entry's bytes for this one request
  const feed = makeFeed(async (path, tags, revalidate) => {
    const outcome = await blobEntry(path, tags, revalidate);
    if (outcome.found) texts.set(path, outcome.text);
    return entryValue(outcome);
  });
  switch (doc.kind) {
    case "index":
      return (await feed.getIndex()) ? (texts.get(INDEX_PATH) ?? null) : null;
    case "latest":
      return (await feed.getSignedVerdicts()) ? (texts.get(LATEST_PATH) ?? null) : null;
    case "round":
      return (await feed.lookupRound(doc.id)).round ? (texts.get(roundPath(doc.id)) ?? null) : null;
  }
}

