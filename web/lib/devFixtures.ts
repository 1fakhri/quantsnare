/**
 * Dev-only UI-gate fixtures: `?fixture=<name>` on `/`, `/rounds/[id]` and `/miners` renders the page from
 * `web/fixtures/<name>.json`
 * instead of the Blob store, so every state (empty, sealed, stale, paused, error, …) can be shown
 * and screenshotted on demand.
 *
 * Never reachable on a deploy: fixturesEnabled() is false whenever VERCEL / VERCEL_ENV is set
 * (Vercel sets both at build and run time), and in any production build unless QS_FIXTURES=1 is
 * set locally (the Playwright run). The page doesn't even read searchParams when it is false,
 * so the production route stays statically rendered.
 */
import "server-only";
import { readFile } from "node:fs/promises";
import { join } from "node:path";
import { blobFeed, FeedUnavailableError, makeFeed, type Feed } from "./data";

export const FIXTURE_NAMES = [
  "revealed",
  "just-revealed",
  "sealed",
  "local",
  "paused",
  "failed",
  // failed rounds 4-8, one per published reason plus an unknown one (round 7)
  "failed-reasons",
  "stale",
  "no-valid",
  // headline null without no_valid_verdicts: every planted endpoint was unavailable
  "no-plants",
  "no-fp4",
  "empty",
  "error",
  "loading",
  // round view (/rounds/[id]?fixture=): a published plan that differs from the commit, a listed
  // reveal whose document is malformed, and an index window that starts at round 51
  "tampered",
  "unreadable",
  "window",
  // incentive page (/miners?fixture=): a 20-round synthetic series with 10 round documents (EMA and
  // weight included), one round with incentive, and several rounds that all read 0
  "incentive",
  "incentive-one",
  "incentive-zero",
  // the validator's spend cap (f7f6be2): round 3 left one probe set unprobed and carries a spend summary
  "unprobed",
] as const;
export type FixtureName = (typeof FIXTURE_NAMES)[number];

type Env = Record<string, string | undefined>;

export function fixturesEnabled(env: Env = process.env): boolean {
  if (env.VERCEL || env.VERCEL_ENV) return false;
  if (env.NODE_ENV === "development") return true;
  return env.QS_FIXTURES === "1";
}

type FixtureFile = {
  /** The moment the documents describe; every timestamp is shifted so this becomes the real now. */
  now: string;
  docs: Record<string, unknown>;
  /** Simulate an unreachable store (the error boundary). */
  error?: boolean;
  /** Delay the first read (the loading skeleton). */
  delayMs?: number;
};

export type Fixture = { docs: Record<string, unknown>; error: boolean; delayMs: number };

const ISO = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d+)?Z$/;

function shift(value: unknown, deltaMs: number, key?: string): unknown {
  if (Array.isArray(value)) return value.map((v) => shift(v, deltaMs));
  if (value && typeof value === "object") {
    return Object.fromEntries(Object.entries(value).map(([k, v]) => [k, shift(v, deltaMs, k)]));
  }
  if (key === "reveal_drand_round" && typeof value === "number") return value + Math.round(deltaMs / 3000);
  if (key?.endsWith("_at") && typeof value === "string" && ISO.test(value)) {
    return new Date(Date.parse(value) + deltaMs).toISOString().replace(/\.\d{3}Z$/, "Z");
  }
  return value;
}

/** A listed fixture, time-shifted to `nowMs`; null when fixtures are disabled or the name is unknown. */
export async function loadFixture(name: string, nowMs = Date.now()): Promise<Fixture | null> {
  if (!fixturesEnabled() || !(FIXTURE_NAMES as readonly string[]).includes(name)) return null;
  const file = JSON.parse(await readFile(join(process.cwd(), "fixtures", `${name}.json`), "utf8")) as FixtureFile;
  const deltaMs = Math.round((nowMs - Date.parse(file.now)) / 1000) * 1000;
  return { docs: shift(file.docs, deltaMs) as Record<string, unknown>, error: !!file.error, delayMs: file.delayMs ?? 0 };
}

/** The data layer over a fixture's documents (same zod validation as the Blob feed). */
export async function fixtureFeed(name: string): Promise<Feed | null> {
  const fx = await loadFixture(name);
  if (!fx) return null;
  return makeFeed(async (path) => {
    if (fx.error) throw new FeedUnavailableError(`fixture ${name}`);
    if (fx.delayMs && path === "index.json") await new Promise((r) => setTimeout(r, fx.delayMs));
    return path in fx.docs ? structuredClone(fx.docs[path]) : null;
  });
}

/**
 * The feed a page renders from: a dev fixture when fixtures are enabled and `?fixture=` names one,
 * else the Blob store. With fixtures off, searchParams is never awaited, so the route stays static.
 */
export async function feedFor(searchParams: Promise<Record<string, string | string[] | undefined>>): Promise<Feed> {
  return (await feedSourceFor(searchParams)).feed;
}

/** As feedFor, plus the fixture's name when one is in use (the page labels it), else null. */
export async function feedSourceFor(
  searchParams: Promise<Record<string, string | string[] | undefined>>,
): Promise<{ feed: Feed; fixture: string | null }> {
  if (!fixturesEnabled()) return { feed: blobFeed, fixture: null };
  const { fixture } = await searchParams;
  const feed = typeof fixture === "string" ? await fixtureFeed(fixture) : null;
  return feed ? { feed, fixture: fixture as string } : { feed: blobFeed, fixture: null };
}
