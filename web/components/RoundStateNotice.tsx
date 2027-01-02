import { Archive, ArrowLeft, ArrowRight, FileX, FolderDashed, MagnifyingGlass, PauseCircle, XCircle } from "@phosphor-icons/react/dist/ssr";
import type { RoundMiss } from "@/lib/data";
import { ReadOnlyCommand } from "./ReadOnlyCommand";
import { controlClass } from "./styles";

export type MissKind = Exclude<RoundMiss, "sealed">;

type Props = {
  kind: MissKind;
  roundId: number;
  /** Newest round in the index, if any. */
  newestId: number | null;
  /** Latest revealed round to offer instead (never this round). */
  latestRevealedId: number | null;
  /** The round's start, when the index lists it. */
  startedAt: string | null;
  /** A failed round's `reason` from the index. Only known values change the text; it is never shown as is. */
  failedReason?: string;
};

const COPY: Record<MissKind, { Icon: typeof XCircle; status: string; title: (n: number) => string; body: (p: Props) => string }> = {
  failed: {
    Icon: XCircle,
    status: "failed",
    title: (n) => `Round ${n} failed`,
    body: (p) =>
      p.failedReason === "beacon_unreachable"
        ? "The drand beacon, which unlocks the sealed verdicts, couldn't be reached, so nobody was scored."
        : "It aborted after its plan was committed (a provider, miner-set or chain error), so it was never revealed or scored. No verdict from it counts toward weights or the buyer list.",
  },
  paused_credit: {
    Icon: PauseCircle,
    status: "paused · audit credit",
    title: (n) => `Round ${n} was paused`,
    body: () =>
      "The audit credit ran out mid-round, so it stopped before the reveal and was never scored. Rounds resume once the credit is topped up.",
  },
  not_found: {
    Icon: MagnifyingGlass,
    status: "not in the index",
    title: (n) => `No round ${n}`,
    body: (p) =>
      p.newestId === null
        ? "No round has been published yet. The first one appears here once its plan is committed."
        : `The index has no round ${p.roundId}. The newest round is ${p.newestId}; rounds run about every 6 hours.`,
  },
  older_than_window: {
    Icon: Archive,
    status: "outside the index window",
    title: (n) => `Round ${n} is older than the 50-round window`,
    body: (p) =>
      `The public index keeps the last 50 rounds, and this site only serves rounds it lists. The CLI reads documents through this site too, so it can't fetch round ${p.roundId} either; it says so and takes --base-url pointing at a mirror of the validator's documents.`,
  },
  unreadable: {
    Icon: FileX,
    status: "unreadable",
    title: (n) => `Round ${n} can't be read right now`,
    body: () =>
      "The index lists it as revealed, but its document didn't load or failed validation. Nothing is shown rather than something unchecked; try again later.",
  },
};

/**
 * A designed state for a round with nothing to show, with a way back and a way forward. One primary
 * (UI gate 1): the latest revealed round when there is one, else the scoreboard.
 */
export function RoundStateNotice(props: Props) {
  const { kind, roundId, latestRevealedId, startedAt } = props;
  const c = COPY[kind];
  const forward = latestRevealedId !== null && latestRevealedId !== roundId ? latestRevealedId : null;
  return (
    <section className="grid grid-cols-1 gap-10 pt-12 pb-20 md:pt-16 lg:grid-cols-12">
      <div className="flex flex-col gap-6 lg:col-span-7">
        <p className="eyebrow">
          round {roundId} · {c.status}
          {startedAt ? ` · started ${startedAt.slice(0, 16).replace("T", " ")} UTC` : ""}
        </p>
        <div className="flex items-start gap-4">
          <span className="mt-1 inline-flex size-11 shrink-0 items-center justify-center rounded-panel border border-line-strong bg-surface-1 text-fg-2">
            <c.Icon aria-hidden weight="regular" className="size-5" />
          </span>
          <h1 className="text-h2 font-semibold tracking-tight text-balance text-fg-1 sm:text-h1">{c.title(roundId)}</h1>
        </div>
        <p className="max-w-[58ch] text-pretty text-lead text-fg-2">{c.body(props)}</p>
        {kind === "older_than_window" && (
          <ReadOnlyCommand
            label="Chain check · CLI, with a mirror"
            mark="NEEDS A MIRROR"
            MarkIcon={FolderDashed}
            caption="Needs a mirror of the validator's documents; none is published"
            value={`quantsnare verify --round ${roundId} --base-url <mirror of the validator's documents>`}
          />
        )}
        <div className="flex flex-col gap-3 sm:flex-row">
          {forward !== null && (
            <a href={`/rounds/${forward}`} className={controlClass("primary", "w-full sm:w-auto")}>
              Latest revealed round {forward}
              <ArrowRight aria-hidden weight="regular" className="size-4" />
            </a>
          )}
          <a href="/" className={controlClass(forward === null ? "primary" : "ghost", "w-full sm:w-auto")}>
            <ArrowLeft aria-hidden weight="regular" className="size-4" />
            Scoreboard
          </a>
        </div>
      </div>
      {/* the strip motif (4 × 5, like the strip): 20 endpoints that were never revealed here */}
      <div aria-hidden data-testid="notice-motif" className="hidden grid-cols-4 content-start gap-2 lg:col-span-5 lg:grid">
        {Array.from({ length: 20 }, (_, i) => (
          <span key={i} className="hatch aspect-[1/1.05] rounded-control border border-line opacity-50" />
        ))}
      </div>
    </section>
  );
}
