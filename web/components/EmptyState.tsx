import type { ReactNode } from "react";
import { cn } from "@/lib/cn";

type EmptyStateProps = {
  title: string;
  body?: ReactNode;
  action?: ReactNode;
  className?: string;
};

/**
 * A composed empty panel: empty-token motif (dashed outlines, the strip before its first round; never
 * the sealed hatch, which means verdicts exist but are locked), copy, next step.
 */
export function EmptyState({ title, body, action, className }: EmptyStateProps) {
  return (
    <div
      className={cn(
        "flex flex-col items-start gap-5 rounded-panel border border-line bg-surface-1 px-6 py-8",
        className,
      )}
    >
      <div aria-hidden className="grid grid-cols-5 gap-1">
        {Array.from({ length: 10 }, (_, i) => (
          <span key={i} className="h-3 w-5 rounded-tile border border-dashed border-line-strong" />
        ))}
      </div>
      <div className="flex flex-col gap-1.5">
        <p className="text-lead font-medium text-fg-1">{title}</p>
        {body && <p className="max-w-[52ch] text-meta text-fg-2">{body}</p>}
      </div>
      {action}
    </div>
  );
}
