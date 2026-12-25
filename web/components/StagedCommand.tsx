import { Hourglass } from "@phosphor-icons/react/dist/ssr";
import { cn } from "@/lib/cn";

/**
 * A command that can't run yet (UI gate 1, M12 + C5): read-only, dimmed, no Copy button, with the
 * STAGED mark (Hourglass + mono label in a dashed --text-3 border, never a verdict colour) and the
 * caption saying what it waits for (by default the testnet deploy). A judge never copies a command that can't run.
 */
export function StagedCommand({
  label,
  value,
  caption = "Turns on with the testnet deploy",
  className,
}: {
  label: string;
  value: string;
  caption?: string;
  className?: string;
}) {
  return (
    <div
      data-staged=""
      className={cn("rounded-panel border border-dashed border-fg-3/60 bg-surface-1/60", className)}
    >
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-dashed border-line-strong px-4 py-2">
        <span className="eyebrow">{label}</span>
        <StagedMark />
      </div>
      <pre
        aria-label={`${label} (staged, not runnable yet)`}
        className="whitespace-pre-wrap px-4 py-3 font-mono text-meta leading-relaxed text-fg-3 [overflow-wrap:anywhere] select-text"
      >
        {value}
      </pre>
      <p className="border-t border-dashed border-line-strong px-4 py-2 text-label text-fg-3">{caption}</p>
    </div>
  );
}

/** The STAGED mark on its own (icon + label, never colour alone). */
export function StagedMark({ className }: { className?: string }) {
  return (
    <span
      className={cn(
        "inline-flex h-6 shrink-0 items-center gap-1.5 rounded-control border border-dashed border-fg-3 pr-2 pl-1.5 font-mono text-label tracking-[0.08em] text-fg-2",
        className,
      )}
    >
      <Hourglass aria-hidden weight="regular" className="size-3.5" />
      STAGED
    </span>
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
