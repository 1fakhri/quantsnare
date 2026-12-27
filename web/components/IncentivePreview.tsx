import type { IncentiveShares } from "@/lib/board";
import { cn } from "@/lib/cn";
import { incentivePct } from "@/lib/miners";
import { kindBg } from "./KindDot";

/** Last recorded round's incentive share per miner kind, as a compact bar list (Task 14 charts it). */
export function IncentivePreview({ shares }: { shares: IncentiveShares | null }) {
  return (
    <div className="overflow-hidden rounded-panel border border-line bg-surface-1">
      <div className="flex min-h-12 flex-wrap items-center justify-between gap-x-4 gap-y-1 border-b border-line px-5 py-3">
        <h3 className="eyebrow">Incentive share{shares ? ` · round ${shares.roundId}` : ""}</h3>
        <a
          href="/miners"
          className="-my-2 inline-flex min-h-11 items-center whitespace-nowrap rounded-control text-meta text-fg-1 underline decoration-line-strong underline-offset-4 hover:decoration-fg-2"
        >
          Incentive by round →
        </a>
      </div>
      {shares?.rows.length ? (
        <>
          <ul className="flex flex-col gap-3 px-5 py-4">
            {shares.rows.map((r) => (
              <li
                key={r.kind}
                className="grid grid-cols-[9.5rem_1fr_3.5rem] items-center gap-3 max-sm:grid-cols-[1fr_3.25rem] max-sm:gap-y-1.5"
              >
                {/* below sm the label sits above its bar, never truncated */}
                <span className="truncate text-meta text-fg-1 max-sm:col-span-2 max-sm:whitespace-normal">{r.label}</span>
                <span aria-hidden className="h-2 rounded-pill bg-surface-2">
                  <span
                    className={cn("block h-full rounded-pill", kindBg(r.kind))}
                    style={{ width: `${Math.max(r.share * 100, r.share > 0 ? 1.5 : 0)}%` }}
                  />
                </span>
                <span data-testid="share" className="text-right font-mono text-meta tabular-nums text-fg-1">
                  {incentivePct(r.share)}
                </span>
              </li>
            ))}
          </ul>
          <p className="border-t border-line px-5 py-3 text-meta text-fg-3">
            Incentive is read at the start of the next round: round N&apos;s weights show up in incentive one round
            later. Round {shares.roundId} is the newest share there is.
          </p>
        </>
      ) : shares ? (
        <>
          <p data-testid="incentive-zero" className="px-5 py-6 text-meta text-fg-2">
            Recorded as of round {shares.roundId}: <span className="font-mono tabular-nums text-fg-1">{incentivePct(0)}</span>{" "}
            incentive for every miner kind.
          </p>
          <p className="border-t border-line px-5 py-3 text-meta text-fg-3">
            Incentive is read at the start of the next round: round N&apos;s weights show up in incentive one round later.
          </p>
        </>
      ) : (
        <p className="px-5 py-6 text-meta text-fg-2">
          No incentive recorded yet. Incentive is read at the start of the next round: round N&apos;s weights show up in incentive one round later.
        </p>
      )}
    </div>
  );
}
