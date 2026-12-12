"use client";

import { ArrowClockwise, ArrowLeft } from "@phosphor-icons/react/dist/ssr";
import { useEffect } from "react";
import { ErrorBanner } from "@/components/ErrorBanner";
import { SiteHeader } from "@/components/SiteHeader";
import { controlClass } from "@/components/styles";

/**
 * The round store was unreachable on a first render (ISR keeps serving the last good page
 * otherwise). Never blanks the page: the banner, Retry and a way back stay, over an empty chart frame.
 */
export default function MinersError({ error, retry }: { error: unknown; retry: () => void }) {
  useEffect(() => {
    console.error(error);
  }, [error]);

  return (
    <div className="mx-auto max-w-[1240px] px-6 md:px-10">
      <SiteHeader />
      <main className="pt-6 pb-24">
        <ErrorBanner
          title="Couldn't reach the round feed."
          detail="The incentive series and miner results didn't load. Nothing on-chain is affected; try again in a moment."
          action={
            <div className="flex flex-col gap-2 sm:flex-row">
              <button type="button" onClick={() => retry()} className={controlClass("ghost")}>
                <ArrowClockwise aria-hidden weight="regular" className="size-4" />
                Retry
              </button>
              <a href="/" className={controlClass("ghost")}>
                <ArrowLeft aria-hidden weight="regular" className="size-4" />
                Scoreboard
              </a>
            </div>
          }
        />
        <h1 className="mt-12 text-h2 font-semibold tracking-tight text-fg-1 sm:text-h1">Incentive by miner kind</h1>
        <div aria-hidden className="mt-10 h-80 rounded-panel border border-line bg-surface-1 p-5">
          <div className="flex h-full flex-col justify-between">
            {Array.from({ length: 5 }, (_, i) => (
              <span key={i} className="block h-px bg-line" />
            ))}
          </div>
        </div>
      </main>
    </div>
  );
}
