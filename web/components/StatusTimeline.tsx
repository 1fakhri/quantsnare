import { ArrowSquareOut, Check, Minus, X } from "@phosphor-icons/react/dist/ssr";
import { cn } from "@/lib/cn";
import { utc } from "@/lib/format";
import { explorerBlockUrl, type StepState, type TimelineStep } from "@/lib/round";
import { LiveDot } from "./LiveDot";

const STATE_TEXT: Record<StepState, string> = {
  done: "done",
  inferred: "computed, not read from the chain",
  current: "in progress",
  pending: "pending",
  failed: "didn't happen",
  skipped: "skipped",
};

/**
 * Committed → Probing → Sealed → Revealed → Weights, as a vertical stepper. Block numbers link
 * to the explorer on testnet only. An inferred step ("Weights computed", from round scores) gets a
 * hollow dashed node, never the solid ✓ of a step that happened (UI gate 1, M1 + C2); the ✓ "Weights
 * set (validator-reported)" needs the round document's miner weights to sum above 0.
 */
export function StatusTimeline({ steps, network }: { steps: TimelineStep[]; network: string }) {
  return (
    <ol aria-label="Round timeline" className="flex flex-col">
      {steps.map((s, i) => {
        const href = explorerBlockUrl(network, s.block);
        const last = i === steps.length - 1;
        return (
          <li key={s.key} className="relative flex gap-4 pb-6 last:pb-0">
            {!last && (
              <span
                aria-hidden
                className={cn(
                  "absolute top-8 bottom-1 left-[15px] w-px",
                  s.state === "done" ? "bg-fg-3" : "bg-line [background-image:repeating-linear-gradient(to_bottom,var(--border-strong)_0_3px,transparent_3px_7px)]",
                )}
              />
            )}
            <Node state={s.state} />
            <div className="min-w-0 pt-1">
              <p className="flex flex-wrap items-baseline gap-x-2 text-body font-medium text-fg-1">
                {s.title}
                <span className="sr-only">: {STATE_TEXT[s.state]}</span>
                {s.inferred && (
                  <span
                    className="rounded-[4px] border border-line-strong px-1.5 text-label font-normal text-fg-2"
                    title="Not read from the chain: weights follow from miners with a round score above 0"
                  >
                    inferred
                  </span>
                )}
              </p>
              {s.detail && (
                <p className={cn("mt-0.5 font-mono text-label", s.state === "failed" ? "text-fg-1" : "text-fg-2")}>
                  {href ? (
                    <a
                      href={href}
                      target="_blank"
                      rel="noreferrer"
                      className="-mx-1 inline-flex min-h-8 items-center gap-1 rounded-control px-1 text-fg-1 underline decoration-line-strong underline-offset-4 hover:decoration-fg-2"
                    >
                      {s.detail} on taostats
                      <ArrowSquareOut aria-hidden weight="regular" className="size-3.5" />
                    </a>
                  ) : (
                    s.detail
                  )}
                </p>
              )}
              {s.atMs != null && (
                <p className="mt-0.5 font-mono text-label text-fg-3">
                  {s.state === "pending" ? "due " : ""}
                  <time dateTime={new Date(s.atMs).toISOString()}>{utc(new Date(s.atMs).toISOString())}</time>
                </p>
              )}
            </div>
          </li>
        );
      })}
    </ol>
  );
}

function Node({ state }: { state: StepState }) {
  const base = "relative z-10 inline-flex size-8 shrink-0 items-center justify-center rounded-pill border";
  switch (state) {
    case "done":
      return (
        <span aria-hidden data-node="done" className={cn(base, "border-fg-3 bg-surface-2 text-fg-1")}>
          <Check weight="bold" className="size-3.5" />
        </span>
      );
    case "inferred":
      return <span aria-hidden data-node="inferred" className={cn(base, "border-dashed border-fg-3 bg-surface-1")} />;
    case "current":
      return (
        <span aria-hidden data-node="current" className={cn(base, "border-accent bg-surface-1")}>
          <LiveDot />
        </span>
      );
    case "failed":
      return (
        <span aria-hidden data-node="failed" className={cn(base, "border-flagged/60 bg-flagged-tint text-flagged")}>
          <X weight="bold" className="size-3.5" />
        </span>
      );
    case "skipped":
      return (
        <span aria-hidden data-node="skipped" className={cn(base, "border-line-strong bg-surface-1 text-fg-3")}>
          <Minus weight="bold" className="size-3.5" />
        </span>
      );
    default:
      return <span aria-hidden data-node="pending" className={cn(base, "hatch border-line-strong")} />;
  }
}
