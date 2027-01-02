import type { Pooled } from "@/lib/board";
import { pct, usd, usdCompact } from "@/lib/format";
import { chainAdjective, roundRange, roundsPhrase } from "@/lib/scope";
import { CountUp } from "./CountUp";

type HeroNumberProps = {
  /** The latest revealed round with a valid headline; null before the first one. */
  hero: {
    roundId: number;
    /** Plants caught, of nPlants (the hero is a fraction: n is small). */
    caught: number;
    nPlants: number;
    falseAccusationPct: number;
    /** Controls scored (the headline's n_controls) and how many more were planned but unavailable. */
    nControls: number;
    controlsUnavailable: number;
  } | null;
  /** That round's API cost over its real-provider verdicts. */
  cost: { perVerdict: number; usd: number; verdicts: number; targetsUnavailable: number } | null;
  /** The current chain's rounds with a valid headline, weighted by plants / controls. */
  pooled: Pooled | null;
  /** The current chain in words, and the same figures for the local-chain rounds that don't count. */
  chain: string;
  history?: Pooled | null;
  /** Local-chain rounds left out of `history` because they opened no valid verdicts, ascending. */
  unscored?: number[];
  /** The rounds `history` does count, so a range of unscored ones never spans them. */
  scored?: ReadonlySet<number>;
  /** A newer revealed round without a headline (the hero fell back from it): it opened no valid verdicts… */
  fallbackFrom: number | null;
  /** …or, when true, none of its planted endpoints was available. */
  fallbackNoPlants?: boolean;
  /** What the signed buyer list holds (its round, the flagged slugs, real providers checked). */
  buyerList: { roundId: number; flagged: string[]; checked: number } | null;
  /** When the hero round revealed: the count-up plays only for a fresh reveal. */
  revealedAtMs?: number | null;
};

const unavailable = (n: number) => (n > 0 ? ` (${n} unavailable)` : "");

/**
 * The spec's one number, said plainly (UI gate 1, B1 + M3): "9/10 planted faults caught" in round N
 * (a fraction, not a percentage of a small n), the round's false accusations and $ per verdict, the
 * pooled figure on its own lead-size line, and what this round's buyer list actually contains, so the
 * test-harness number is never read as the buyer output.
 */
export function HeroNumber({ hero, cost, pooled, chain, history = null, unscored = [], scored = new Set<number>(), fallbackFrom, fallbackNoPlants = false, buyerList, revealedAtMs = null }: HeroNumberProps) {
  if (!hero) {
    return (
      <div>
        <p className="font-mono text-hero font-medium text-fg-3">
          <span aria-hidden>—</span>
          <span className="sr-only">No headline yet</span>
        </p>
        <p className="mt-4 text-lead text-fg-2">
          No {history ? `${chainAdjective(chain)} round` : "round"} has{" "}
          {fallbackFrom === null
            ? "produced valid verdicts yet."
            : fallbackNoPlants
              ? `a result yet: no planted endpoint was available in round ${fallbackFrom}.`
              : `produced valid verdicts yet: round ${fallbackFrom} opened none.`}
        </p>
        {history && <HistoryLine history={history} unscored={unscored} scored={scored} lead="Earlier," />}
      </div>
    );
  }

  return (
    <div>
      <p className="flex flex-wrap items-baseline gap-x-4 gap-y-1">
        <span data-testid="hero-fraction" className="font-mono text-hero font-medium tracking-tight tabular-nums text-fg-1">
          <CountUp value={hero.caught} kind="count" revealedAtMs={revealedAtMs} />
          <span className="text-fg-2">/{hero.nPlants}</span>
        </span>
        <span className="text-h3 font-medium text-fg-1">planted faults caught</span>
        <a
          href={`/rounds/${hero.roundId}`}
          data-link="hero"
          className="-my-3 inline-flex min-h-11 items-center rounded-control font-mono text-meta text-fg-2 underline decoration-line-strong underline-offset-4 hover:text-fg-1 hover:decoration-fg-2"
        >
          in round {hero.roundId}
        </a>
      </p>
      <p className="mt-4 text-pretty text-lead text-fg-2">
        at <span className="font-mono tabular-nums text-fg-1">{pct(hero.falseAccusationPct)}</span> false accusations
        {cost && (
          <>
            {" · "}
            <span className="font-mono tabular-nums text-fg-1">{usdCompact(cost.perVerdict)}</span> per verdict
            <span aria-hidden className="font-mono text-fg-3">
              ¹
            </span>
          </>
        )}
      </p>
      {pooled && (pooled.rounds > 1 || history) && (
        <p data-testid="hero-pooled" className="mt-1 text-pretty text-lead text-fg-2">
          Over {roundsPhrase(pooled.rounds, chain)}:{" "}
          <span className="font-mono tabular-nums text-fg-1">
            {pooled.caught}/{pooled.plants}
          </span>{" "}
          caught at <span className="font-mono tabular-nums text-fg-1">{pct(pooled.falseAccusationPct)}</span> false
          accusations.
        </p>
      )}
      {history && <HistoryLine history={history} unscored={unscored} scored={scored} lead={pooled ? "Plus" : "Earlier,"} />}
      <p className="mt-3 font-mono text-label text-fg-3">
        {hero.nPlants} planted faults · {hero.nControls} known-clean controls{unavailable(hero.controlsUnavailable)}
      </p>
      {buyerList && <BuyerListLine list={buyerList} />}
      {cost && (
        <p className="mt-3 text-meta text-fg-3">
          <span aria-hidden>¹ </span>
          <span>
            {usd(cost.usd)} audit cost ÷ {cost.verdicts} real-provider verdicts{unavailable(cost.targetsUnavailable)} ={" "}
            {usd(cost.perVerdict)}
          </span>{" "}
          in round {hero.roundId}: a verdict is one real endpoint checked.
        </p>
      )}
      {fallbackFrom !== null && (
        <p className="mt-3 inline-flex rounded-control border border-line bg-surface-1 px-3 py-1.5 text-meta text-fg-2">
          {fallbackNoPlants
            ? `No planted endpoint was available in round ${fallbackFrom}`
            : `Round ${fallbackFrom} opened no valid verdicts`}
          ; these figures are from round {hero.roundId}.
        </p>
      )}
    </div>
  );
}

/** The local-chain history, secondary to the current chain's figure and never pooled with it. */
function HistoryLine({ history, unscored, scored, lead }: { history: Pooled; unscored: number[]; scored: ReadonlySet<number>; lead: string }) {
  return (
    <p data-testid="hero-history" className="mt-1 text-pretty text-meta text-fg-3">
      {lead} {roundsPhrase(history.rounds, "local chain", "scored")}:{" "}
      <span className="font-mono tabular-nums">
        {history.caught}/{history.plants}
      </span>{" "}
      caught at <span className="font-mono tabular-nums">{pct(history.falseAccusationPct)}</span> false accusations
      {unscored.length > 0 && ` (${roundRange(unscored, scored).toLowerCase()} had no valid verdicts)`}.
    </p>
  );
}

function BuyerListLine({ list }: { list: { roundId: number; flagged: string[]; checked: number } }) {
  const n = list.flagged.length;
  const shown = n > 0 && n <= 3 ? list.flagged.join(", ") : `${n} endpoints`;
  return (
    <p data-testid="hero-buyer-list" className="mt-4 text-pretty text-meta text-fg-1">
      {n === 0
        ? `Buyer list, round ${list.roundId}: empty. No real provider flagged among the ${list.checked} checked.`
        : `Buyer list, round ${list.roundId}: ignore ${shown} (${n} of ${list.checked} real providers flagged).`}
    </p>
  );
}
