/**
 * When the reveal flip (and the hero count-up) may play. The design direction says the flip runs
 * once per reveal. The server always renders the revealed faces for a revealed round, so no-JS
 * clients, link-preview bots and the pre-hydration paint never see "sealed" for a revealed round.
 * Only for a fresh reveal (under 15 min, on the visitor's clock) that this browser hasn't seen,
 * with motion allowed, does the client reset the tiles to sealed before its first paint after
 * hydration and play the flip.
 */
import { isRecentReveal } from "./board";

export function shouldFlip(o: { revealedAtMs: number | undefined; nowMs: number; seen: boolean; reduce: boolean }): boolean {
  if (o.revealedAtMs === undefined || !isRecentReveal(o.revealedAtMs, o.nowMs)) return false;
  return !o.seen && !o.reduce;
}

/**
 * The newest reveal time (ms) found in a page's HTML / RSC payload, NaN when there is none. Takes
 * the maximum of every `revealedAtMs` (any casing, escaped or not), never the first one, so a
 * payload that lists an older round first can't pass for an old reveal (prod e2e).
 */
export function latestRevealedAtMs(html: string): number {
  const all = [...html.matchAll(/[rR]evealedAtMs\\?":(\d+)/g)].map((m) => Number(m[1]));
  return all.length ? Math.max(...all) : NaN;
}
