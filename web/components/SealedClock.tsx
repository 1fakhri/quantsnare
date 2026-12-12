"use client";

import { effectiveClock, type Clock } from "@/lib/board";
import { useNow } from "@/lib/useNow";
import { RoundClock } from "./RoundClock";

/**
 * The round page's clock pill for a round in progress: counts down to the drand reveal, and because
 * an ISR render can be served long after, re-derives "didn't reveal" from the embedded reveal time
 * on the visitor's clock (no fetch).
 */
export function SealedClock({ clock, renderedAtMs }: { clock: Clock; renderedAtMs: number }) {
  const now = useNow();
  return <RoundClock clock={effectiveClock(clock, now ?? renderedAtMs)} stale={false} paused={false} />;
}
