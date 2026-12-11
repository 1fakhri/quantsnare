import { CheckCircle, LockSimple, Question, WarningOctagon } from "@phosphor-icons/react/dist/ssr";
import type { VerdictStatus } from "@/lib/schema";
import { STATUS_LABEL } from "@/lib/status";
import { cn } from "@/lib/cn";
import { formatP } from "@/lib/format";

/** Icon and surfaces per status; reused by the endpoint strip tiles. */
export const STATUS_LOOK = {
  flagged: { Icon: WarningOctagon, surface: "bg-flagged-tint", mark: "text-flagged" },
  clean: { Icon: CheckCircle, surface: "bg-clean-tint", mark: "text-clean" },
  uncertain: { Icon: Question, surface: "bg-uncertain-tint", mark: "text-uncertain" },
  sealed: { Icon: LockSimple, surface: "hatch", mark: "text-fg-2" },
} as const;

type ChipProps = {
  status: VerdictStatus | "sealed";
  /** P(degraded); shown in mono beside the label. Omitted for sealed. */
  p?: number;
  className?: string;
};

/** Verdict chip: tint + icon + label + number. Colour is never the only cue. */
export function Chip({ status, p, className }: ChipProps) {
  const { Icon, surface, mark } = STATUS_LOOK[status];
  return (
    <span
      className={cn(
        "inline-flex h-6 items-center gap-1.5 whitespace-nowrap rounded-control pl-1.5 pr-2 text-label font-medium text-fg-1",
        surface,
        className,
      )}
      title={p === undefined || status === "sealed" ? undefined : `P(degraded) = ${p.toFixed(4)}`}
    >
      <Icon aria-hidden weight="regular" className={cn("size-3.5 shrink-0", mark)} />
      <span>{status === "sealed" ? "sealed" : STATUS_LABEL[status]}</span>
      {p !== undefined && status !== "sealed" && (
        <span className="font-mono tabular-nums text-fg-1">
          <span className="sr-only">P(degraded) </span>
          {formatP(p, status)}
        </span>
      )}
    </span>
  );
}
