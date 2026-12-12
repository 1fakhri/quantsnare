"use client";

import { isStaleAt } from "@/lib/board";
import { useNow } from "@/lib/useNow";
import { ErrorBanner } from "./ErrorBanner";

/**
 * The honest 4 h staleness notice, re-derived from updated_at on the visitor's clock (ISR can
 * serve an old render); the server render time is the no-JS fallback.
 */
export function StaleNotice({ updatedAt, renderedAtMs, className }: { updatedAt: string; renderedAtMs: number; className?: string }) {
  const now = useNow();
  if (!isStaleAt(updatedAt, now ?? renderedAtMs)) return null;
  return (
    <ErrorBanner
      tone="stale"
      className={className}
      title="The data may be stale."
      detail="No new round from the validator in over 4 h. The chart and the table show what was last published."
    />
  );
}
