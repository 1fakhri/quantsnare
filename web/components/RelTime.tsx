"use client";

import { relTime, utc } from "@/lib/format";
import { useNow } from "@/lib/useNow";

/**
 * A relative time that is never frozen into cached HTML: the server renders the absolute UTC time
 * (also the title), and the client swaps in "3 h ago" from the visitor's clock, refreshed every 30 s.
 */
export function RelTime({ iso, className }: { iso: string; className?: string }) {
  const now = useNow();
  return (
    <time dateTime={iso} title={utc(iso)} className={className}>
      {now === null ? utc(iso) : relTime(iso, now)}
    </time>
  );
}
