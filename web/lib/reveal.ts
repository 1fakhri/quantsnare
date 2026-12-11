/**
 * When the reveal flip (and the hero count-up) may play. The design direction says the flip runs
 * once per reveal: so only while the reveal is fresh (15 min), once per browser, never under
 * reduced motion. Anything older renders the revealed faces on the server and never animates.
 */
import { isRecentReveal } from "./board";

/** The server renders sealed faces only for a reveal younger than the window. */
export function serverShowsSealed(revealedAtMs: number | undefined, serverNowMs: number): boolean {
  return revealedAtMs !== undefined && isRecentReveal(revealedAtMs, serverNowMs);
}

export type FlipPlan = "static" | "animate" | "instant";

/**
 * static: the server already rendered revealed faces; nothing happens on the client.
 * animate: flip now (fresh reveal, not seen in this browser, motion allowed).
 * instant: the server rendered sealed faces but the client must not animate (seen, reduced motion,
 *          or the cached render is older than the window by now).
 */
export function flipPlan(o: {
  revealedAtMs: number | undefined;
  serverNowMs: number;
  clientNowMs: number;
  seen: boolean;
  reduce: boolean;
}): FlipPlan {
  if (!serverShowsSealed(o.revealedAtMs, o.serverNowMs)) return "static";
  if (o.seen || o.reduce || !isRecentReveal(o.revealedAtMs!, o.clientNowMs)) return "instant";
  return "animate";
}
