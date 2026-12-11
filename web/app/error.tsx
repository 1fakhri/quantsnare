"use client";

import { ArrowClockwise } from "@phosphor-icons/react/dist/ssr";
import { useEffect } from "react";
import { ErrorBanner } from "@/components/ErrorBanner";
import { SiteHeader } from "@/components/SiteHeader";
import { controlClass } from "@/components/styles";

/**
 * Only reached when there is no earlier good render to fall back on: during ISR, a failed
 * revalidation keeps serving the last good page instead. Never blanks the page: the header, the
 * question and a sealed strip stay, with the banner above them.
 */
export default function FeedError({ error, retry }: { error: unknown; retry: () => void }) {
  useEffect(() => {
    console.error(error);
  }, [error]);

  return (
    <div className="mx-auto max-w-[1240px] px-6 md:px-10">
      <SiteHeader />
      <main className="pt-6 pb-24">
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
        <section className="grid grid-cols-1 gap-12 pt-12 xl:grid-cols-12 xl:gap-10">
          <div className="xl:col-span-7">
            <p className="eyebrow">qwen/qwen3.8-27b · 20 endpoints per round</p>
            <h1 className="mt-4 max-w-[18ch] text-h2 font-semibold sm:text-h1 tracking-tight text-balance text-fg-1">
              Which endpoints are really serving Qwen3.8-27B?
            </h1>
            <p className="mt-10 font-mono text-hero font-medium text-fg-3">
              <span aria-hidden>—</span>
              <span className="sr-only">No figures while the feed is unreachable</span>
            </p>
          </div>
          <ol aria-hidden className="grid grid-cols-4 gap-2 xl:col-span-5">
            {Array.from({ length: 20 }, (_, i) => (
              <li key={i} className="hatch aspect-[1/1.05] rounded-control border border-line opacity-60" />
            ))}
          </ol>
        </section>
      </main>
    </div>
  );
}
