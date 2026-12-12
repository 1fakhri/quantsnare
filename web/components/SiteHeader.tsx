import type { ReactNode } from "react";
import { StaleBanner } from "./StaleBanner";

/**
 * Wordmark row plus the judge entry point (/judge). `badge` carries honest run-state disclosures
 * (e.g. LOCAL CHAIN) and is never hidden. `current` marks the page the visitor is on. `stale` (the
 * index's updated_at) puts the one stale treatment, a slim banner, directly under the header.
 */
export function SiteHeader({
  badge,
  meta,
  current,
  stale,
}: {
  badge?: ReactNode;
  meta?: ReactNode;
  current?: "judge";
  stale?: { updatedAt: string; renderedAtMs: number };
}) {
  return (
    <>
    <header className="flex min-h-16 flex-wrap items-center justify-between gap-x-6 gap-y-2 border-b border-line py-3">
      <a href="/" className="flex items-center gap-2.5 rounded-control text-body font-semibold tracking-tight text-fg-1">
        <svg aria-hidden viewBox="0 0 32 32" className="size-6">
          <rect x="1" y="1" width="30" height="30" rx="8" fill="var(--surface-1)" stroke="var(--border-strong)" />
          <circle cx="16" cy="16" r="7.5" fill="none" stroke="var(--accent)" strokeWidth="2" />
          <circle cx="16" cy="16" r="2.5" fill="var(--accent)" />
        </svg>
        quantsnare
      </a>
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
        {badge}
        {meta && <span className="eyebrow">{meta}</span>}
        <nav aria-label="Site">
          <a
            href="/judge"
            aria-current={current === "judge" ? "page" : undefined}
            className="-mx-1 inline-flex min-h-11 items-center rounded-control px-2 text-meta text-fg-2 underline-offset-[6px] hover:bg-surface-2 hover:text-fg-1 aria-[current=page]:text-fg-1 aria-[current=page]:underline aria-[current=page]:decoration-accent aria-[current=page]:decoration-2"
          >
            Verify in 60 s
          </a>
        </nav>
      </div>
    </header>
    {stale && <StaleBanner updatedAt={stale.updatedAt} renderedAtMs={stale.renderedAtMs} />}
    </>
  );
}

/** Every dev fixture render carries this, so a capture never passes synthetic numbers off as real. */
export function FixtureBadge() {
  return (
    <span className="inline-flex h-7 items-center rounded-pill border border-dashed border-fg-3 px-3 font-mono text-label tracking-[0.08em] text-fg-2">
      FIXTURE · synthetic data
    </span>
  );
}

export function LocalChainBadge() {
  return (
    <span className="inline-flex h-7 items-center rounded-pill border border-line-strong bg-surface-2 px-3 font-mono text-label tracking-[0.08em] text-fg-1">
      {/* below sm the pill drops "CHAIN" so the nav link fits on the second header row (UI gate 1 minor) */}
      <span className="max-sm:sr-only">LOCAL CHAIN · testnet pending</span>
      <span aria-hidden className="sm:hidden">LOCAL · testnet pending</span>
    </span>
  );
}
