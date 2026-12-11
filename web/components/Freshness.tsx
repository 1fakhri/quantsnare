"use client";

import { Warning } from "@phosphor-icons/react/dist/ssr";
import { isStaleAt } from "@/lib/board";
import { useNow } from "@/lib/useNow";
import { RelTime } from "./RelTime";

/** "index updated …" with the 4 h staleness warning, re-derived from updated_at on the client. */
export function Freshness({ updatedAt, renderedAtMs }: { updatedAt: string; renderedAtMs: number }) {
  const now = useNow();
  const stale = isStaleAt(updatedAt, now ?? renderedAtMs);
  return (
    <span className="flex items-center gap-1.5">
      {stale && <Warning aria-hidden weight="regular" className="size-4 text-flagged" />}
      <span className={stale ? "text-fg-1" : undefined}>
        index updated <RelTime iso={updatedAt} />
        {stale && " · data may be stale: the validator hasn't published for over 4 h"}
      </span>
    </span>
  );
}
