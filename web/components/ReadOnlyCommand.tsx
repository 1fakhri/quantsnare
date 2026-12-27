import type { Icon } from "@phosphor-icons/react";
import { LinkBreak } from "@phosphor-icons/react/dist/ssr";
import { cn } from "@/lib/cn";

export const LOCAL_ROUND_NOTE = "This round ran on a local chain, so it can't be checked against a public chain.";

/**
 * A command a visitor can't run as shown (UI gate 1, M12 + C5): read-only, dimmed, no Copy button,
 * with a mark (icon + mono label in a dashed --text-3 border, never a verdict colour) and a caption
 * saying why. A judge never copies a command that can't run. By default: a local-chain round.
 */
export function ReadOnlyCommand({
  label,
  value,
  mark = "LOCAL CHAIN",
  MarkIcon = LinkBreak,
  caption = LOCAL_ROUND_NOTE,
  className,
}: {
  label: string;
  value: string;
  mark?: string;
  MarkIcon?: Icon;
  caption?: string;
  className?: string;
}) {
  return (
    <div
      data-readonly-command=""
      className={cn("rounded-panel border border-dashed border-fg-3/60 bg-surface-1/60", className)}
    >
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-dashed border-line-strong px-4 py-2">
        <span className="eyebrow">{label}</span>
        <span className="inline-flex h-6 shrink-0 items-center gap-1.5 rounded-control border border-dashed border-fg-3 pr-2 pl-1.5 font-mono text-label tracking-[0.08em] text-fg-2">
          <MarkIcon aria-hidden weight="regular" className="size-3.5" />
          {mark}
        </span>
      </div>
      <pre
        aria-label={`${label} (read-only)`}
        className="whitespace-pre-wrap px-4 py-3 font-mono text-meta leading-relaxed text-fg-3 [overflow-wrap:anywhere] select-text"
      >
        {value}
      </pre>
      <p className="border-t border-dashed border-line-strong px-4 py-2 text-label text-fg-3">{caption}</p>
    </div>
  );
}

/** Shown in place of a command when a document's values aren't safe to put in a shell. */
export function NoCommandNotice() {
  return (
    <p className="rounded-panel border border-dashed border-line-strong px-4 py-3 text-meta text-fg-2">
      No CLI command is shown: the validator key or network in this data isn&apos;t a recognised value.
    </p>
  );
}
