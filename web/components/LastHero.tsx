"use client";

import { useEffect } from "react";

export const LAST_HERO_KEY = "qs:last-hero";

/** The figures the error state can still show when the feed is unreachable (UI gate 1, M15). */
export type LastHero = {
  roundId: number;
  caught: number;
  nPlants: number;
  falseAccusationPct: number;
  /** When this browser last saw them (ms). */
  savedAtMs: number;
  /** Saved from a dev fixture render: the error state labels it synthetic. */
  fixture: boolean;
};

/** Remembers the scoreboard's hero figures in this browser; renders nothing. */
export function RememberHero({ hero }: { hero: Omit<LastHero, "savedAtMs"> }) {
  const { roundId, caught, nPlants, falseAccusationPct, fixture } = hero;
  useEffect(() => {
    try {
      const saved: LastHero = { roundId, caught, nPlants, falseAccusationPct, fixture, savedAtMs: Date.now() };
      localStorage.setItem(LAST_HERO_KEY, JSON.stringify(saved));
    } catch {
      /* storage blocked: the error state shows its composed panel instead */
    }
  }, [roundId, caught, nPlants, falseAccusationPct, fixture]);
  return null;
}

/** The remembered hero, or null when there is none or it doesn't parse. */
export function readLastHero(): LastHero | null {
  try {
    const raw = localStorage.getItem(LAST_HERO_KEY);
    if (!raw) return null;
    const h = JSON.parse(raw) as Partial<LastHero>;
    const ok =
      [h.roundId, h.caught, h.nPlants, h.falseAccusationPct, h.savedAtMs].every((n) => typeof n === "number" && Number.isFinite(n)) &&
      (h.nPlants ?? 0) > 0;
    return ok ? ({ ...h, fixture: h.fixture === true } as LastHero) : null;
  } catch {
    return null;
  }
}
