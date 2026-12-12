"use client";

import { RelTime } from "./RelTime";

/**
 * "index updated …", plain. Staleness has one treatment, the banner under the header
 * (StaleBanner); the footer never warns on its own.
 */
export function Freshness({ updatedAt }: { updatedAt: string; renderedAtMs?: number }) {
  return (
    <span>
      index updated <RelTime iso={updatedAt} />
    </span>
  );
}
