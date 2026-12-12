"use client";

import { ArrowClockwise, ArrowLeft, ArrowRight, ArrowUpRight, WarningOctagon } from "@phosphor-icons/react/dist/ssr";
import { useEffect } from "react";
import { ErrorBanner } from "@/components/ErrorBanner";
import { MinerRules } from "@/components/MinerRules";
import { SiteHeader } from "@/components/SiteHeader";
import { controlClass } from "@/components/styles";
import { REPO_PUBLIC, RUN_A_MINER_URL } from "@/lib/repo";

/**
 * The round store was unreachable on a first render (ISR keeps serving the last good page
 * otherwise). Never blanks the page, and keeps everything that doesn't depend on the feed (UI gate
 * 1 minor): the rules panel and "Run a miner" (the one primary) stay; the ghost chart carries the
 * notice, so it never reads as a broken load.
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
        <section className="grid grid-cols-1 gap-10 pt-8 pb-14 md:pb-20 xl:grid-cols-12 xl:gap-10">
          <div className="flex min-w-0 flex-col xl:col-span-7">
            <h1 className="text-h2 font-semibold tracking-tight text-balance text-fg-1 sm:text-h1">Incentive by miner kind</h1>
            <p className="mt-5 max-w-[60ch] text-pretty text-lead text-fg-2">
              Who earns on the subnet, round by round. The figures are back once the round feed answers.
            </p>
            <div className="mt-8 flex flex-col gap-3 sm:flex-row sm:items-center">
              <a href={RUN_A_MINER_URL} className={controlClass("primary", "w-full sm:w-auto")}>
                Run a miner
                {/* off-site (the README) only once the repo is public; until then /judge step 5 */}
                {REPO_PUBLIC ? (
                  <ArrowUpRight aria-hidden weight="regular" className="size-4" />
                ) : (
                  <ArrowRight aria-hidden weight="regular" className="size-4" />
                )}
              </a>
            </div>
          </div>
          <MinerRules sybil={null} className="min-w-0 rounded-panel border border-line bg-surface-1 xl:col-span-5" />
        </section>
        <div data-testid="chart-error" className="relative h-64 rounded-panel border border-line bg-surface-1 p-5">
          <div aria-hidden className="flex h-full flex-col justify-between">
            {Array.from({ length: 5 }, (_, i) => (
              <span key={i} className="block h-px bg-line" />
            ))}
          </div>
          <div className="absolute inset-0 flex items-center justify-center p-6">
            <p className="flex max-w-md items-start gap-3 rounded-control border border-line-strong bg-surface-1 px-4 py-3 text-meta text-fg-1">
              <WarningOctagon aria-hidden weight="regular" className="mt-0.5 size-4 shrink-0 text-flagged" />
              <span>
                Incentive didn&apos;t load: the round feed is unreachable. <span className="text-fg-2">Retry above, or check back in a moment.</span>
              </span>
            </p>
          </div>
        </div>
      </main>
    </div>
  );
}
