"use client";

import { Warning } from "@phosphor-icons/react/dist/ssr";
import { isStaleAt, STALE_AFTER_HOURS } from "@/lib/board";
import { useNow } from "@/lib/useNow";
import { RelTime } from "./RelTime";

/**
 * The one stale treatment (UI gate 1 minor): a slim banner directly under the header on every
 * screen while index.json is over 12 h old. Re-derived from updated_at on the visitor's clock (ISR
 * can serve an old render); the server render time is the no-JS fallback. No fetch.
 */
export function StaleBanner({ updatedAt, renderedAtMs }: { updatedAt: string; renderedAtMs: number }) {
  const now = useNow();
  if (!isStaleAt(updatedAt, now ?? renderedAtMs)) return null;
  return (
    <div
      role="status"
      data-testid="stale-banner"
      className="mt-3 flex items-start gap-2 rounded-control border border-line-strong bg-surface-2 px-4 py-2 text-meta text-fg-1 sm:items-center"
    >
      <Warning aria-hidden weight="regular" className="mt-0.5 size-4 shrink-0 text-flagged sm:mt-0" />
      <p>
        Data may be stale: the validator hasn&apos;t published in over {STALE_AFTER_HOURS} h (index updated <RelTime iso={updatedAt} />).{" "}
        <span className="text-fg-2">Everything below is what was last published.</span>
      </p>
    </div>
  );
}
