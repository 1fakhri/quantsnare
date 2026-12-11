"use client";

import { ArrowClockwise } from "@phosphor-icons/react/dist/ssr";
import { useEffect } from "react";
import { ErrorBanner } from "@/components/ErrorBanner";
import { SiteHeader } from "@/components/SiteHeader";
import { controlClass } from "@/components/styles";

/**
 * Only reached when there is no earlier good render to fall back on: during ISR, a failed
 * revalidation keeps serving the last good page instead.
 */
export default function FeedError({ error, retry }: { error: unknown; retry: () => void }) {
  useEffect(() => {
    console.error(error);
  }, [error]);

  return (
    <div className="mx-auto max-w-[1240px] px-6 md:px-10">
      <SiteHeader />
      <main className="py-16 md:py-24">
        <ErrorBanner
          title="Couldn't reach the round feed."
          detail="The public round documents didn't load. Nothing on-chain is affected; try again in a moment."
          action={
            <button type="button" onClick={() => retry()} className={controlClass("ghost")}>
              <ArrowClockwise aria-hidden weight="regular" className="size-4" />
              Retry
            </button>
          }
        />
      </main>
    </div>
  );
}
