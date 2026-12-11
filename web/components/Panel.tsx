import type { ReactNode } from "react";
import { cn } from "@/lib/cn";

type PanelProps = {
  /** Mono uppercase label in the panel header; also the region's accessible name. */
  title?: string;
  /** Right side of the header: meta text or a control. */
  aside?: ReactNode;
  /** Drop the body padding (tables run edge to edge). */
  flush?: boolean;
  className?: string;
  children: ReactNode;
};

/** Surface-1 panel: 1 px border, 14 px radius, no shadow (borders and space carry hierarchy). */
export function Panel({ title, aside, flush = false, className, children }: PanelProps) {
  return (
    <section
      aria-label={title}
      className={cn("overflow-hidden rounded-panel border border-line bg-surface-1", className)}
    >
      {(title || aside) && (
        <header className="flex min-h-12 items-center justify-between gap-4 border-b border-line px-5 py-3">
          {title && <h2 className="eyebrow">{title}</h2>}
          {aside && <div className="text-meta text-fg-3">{aside}</div>}
        </header>
      )}
      <div className={flush ? undefined : "p-5"}>{children}</div>
    </section>
  );
}
