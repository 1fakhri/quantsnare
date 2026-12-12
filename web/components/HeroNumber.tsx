import type { Pooled } from "@/lib/board";
import { pct, usd } from "@/lib/format";
import { CountUp } from "./CountUp";

type HeroNumberProps = {
  /** The latest revealed round with a valid headline; null before the first one. */
  hero: { roundId: number; caughtPct: number; falseAccusationPct: number; nPlants: number; nControls: number } | null;
  /** That round's API cost over its real-provider verdicts. */
  cost: { perVerdict: number; usd: number; verdicts: number } | null;
  /** Every revealed round with a valid headline, weighted by plants / controls. */
  pooled: Pooled | null;
  /** A newer revealed round that opened no valid verdicts (the hero fell back from it). */
  fallbackFrom: number | null;
  /** When the hero round revealed: the count-up plays only for a fresh reveal. */
  revealedAtMs?: number | null;
};

/** The spec's one number: caught X% at Y% false accusations, at $Z per verdict. */
export function HeroNumber({ hero, cost, pooled, fallbackFrom, revealedAtMs = null }: HeroNumberProps) {
  if (!hero) {
    return (
      <div>
        <p className="font-mono text-hero font-medium text-fg-3">
          <span aria-hidden>—</span>
          <span className="sr-only">No headline yet</span>
        </p>
        <p className="mt-4 text-lead text-fg-2">
          No round has produced valid verdicts yet
          {fallbackFrom !== null ? `: round ${fallbackFrom} opened none.` : "."}
        </p>
      </div>
    );
  }

  return (
    <div>
      <p className="flex flex-wrap items-baseline gap-x-4 gap-y-1">
        <CountUp
          value={hero.caughtPct}
          revealedAtMs={revealedAtMs}
          className="font-mono text-hero font-medium tracking-tight tabular-nums text-fg-1"
        />
        <span className="text-h3 font-medium text-fg-2">caught</span>
      </p>
      <p className="mt-4 text-pretty text-lead text-fg-2">
        at <span className="font-mono tabular-nums text-fg-1">{pct(hero.falseAccusationPct)}</span> false accusations
        {cost && (
          <>
            {" · "}
            <span className="font-mono tabular-nums text-fg-1">{usd(cost.perVerdict)}</span> per verdict
            <span aria-hidden className="font-mono text-fg-3">
              ¹
            </span>
          </>
        )}
      </p>
      <p className="mt-3 font-mono text-label text-fg-3">
        <a
          href={`/rounds/${hero.roundId}`}
          data-link="hero"
          className="-my-3 inline-flex min-h-11 items-center rounded-control text-fg-2 underline decoration-line-strong underline-offset-4 hover:text-fg-1 hover:decoration-fg-2"
        >
          round {hero.roundId}
        </a>{" "}
        · {hero.nPlants} planted faults · {hero.nControls} known-clean controls
      </p>
      {pooled && pooled.rounds > 1 && (
        <p className="mt-2 text-meta text-fg-2">
          Pooled: <span className="font-mono tabular-nums text-fg-1">{pct(pooled.caughtPct)}</span> caught at{" "}
          <span className="font-mono tabular-nums text-fg-1">{pct(pooled.falseAccusationPct)}</span> false accusations,
          over {pooled.rounds} rounds.
        </p>
      )}
      {cost && (
        <p className="mt-2 text-meta text-fg-3">
          <span aria-hidden>¹ </span>
          <span>
            {usd(cost.usd)} audit cost ÷ {cost.verdicts} real-provider verdicts
          </span>{" "}
          in round {hero.roundId}: a verdict is one real endpoint checked.
        </p>
      )}
      {fallbackFrom !== null && (
        <p className="mt-3 inline-flex rounded-control border border-line bg-surface-1 px-3 py-1.5 text-meta text-fg-2">
          Round {fallbackFrom} opened no valid verdicts; these figures are from round {hero.roundId}.
        </p>
      )}
    </div>
  );
}
