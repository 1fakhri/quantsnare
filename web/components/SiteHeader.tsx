import type { ReactNode } from "react";

/** Wordmark row. `badge` carries honest run-state disclosures (e.g. LOCAL CHAIN) and is never hidden. */
export function SiteHeader({ badge, meta }: { badge?: ReactNode; meta?: ReactNode }) {
  return (
    <header className="flex min-h-16 flex-wrap items-center justify-between gap-x-6 gap-y-2 border-b border-line py-3">
      <a href="/" className="flex items-center gap-2.5 rounded-control text-body font-semibold tracking-tight text-fg-1">
        <svg aria-hidden viewBox="0 0 32 32" className="size-6">
          <rect x="1" y="1" width="30" height="30" rx="8" fill="var(--surface-1)" stroke="var(--border-strong)" />
          <circle cx="16" cy="16" r="7.5" fill="none" stroke="var(--accent)" strokeWidth="2" />
          <circle cx="16" cy="16" r="2.5" fill="var(--accent)" />
        </svg>
        quantsnare
      </a>
      <div className="flex flex-wrap items-center gap-3">
        {badge}
        {meta && <span className="eyebrow">{meta}</span>}
      </div>
    </header>
  );
}

export function LocalChainBadge() {
  return (
    <span className="inline-flex h-7 items-center rounded-pill border border-line-strong bg-surface-2 px-3 font-mono text-label tracking-[0.08em] text-fg-1">
      LOCAL CHAIN · testnet pending
    </span>
  );
}
