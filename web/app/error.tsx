"use client";

import { ArrowClockwise } from "@phosphor-icons/react/dist/ssr";
import { useEffect, useState } from "react";
import { ErrorBanner } from "@/components/ErrorBanner";
import { HowItWorks } from "@/components/HowItWorks";
import { readLastHero, type LastHero } from "@/components/LastHero";
import { SiteFooter } from "@/components/SiteFooter";
import { SiteHeader } from "@/components/SiteHeader";
import { controlClass } from "@/components/styles";
import { pct, relTime } from "@/lib/format";

/**
 * Only reached when there is no earlier good render to fall back on: during ISR, a failed
 * revalidation keeps serving the last good page instead. Never blanks the page (UI gate 1, M15): the
 * header, the question, the how-it-works rail and the footer always render; the hero slot shows the
 * last figures this browser saw (labelled as a cached copy) or a composed panel, never a stray dash;
 * and "Verify it yourself" is the one primary action, with Retry as a ghost in the banner.
 */
export default function FeedError({ error, retry }: { error: unknown; retry: () => void }) {
  const [nowMs] = useState(() => Date.now());
  // read after mount: the server render has no localStorage, so both renders start from "none"
  const [last, setLast] = useState<LastHero | null>(null);
  useEffect(() => {
    console.error(error);
  }, [error]);
  useEffect(() => setLast(readLastHero()), []);

  return (
    <div className="mx-auto max-w-[1240px] px-6 md:px-10">
      <SiteHeader />
      <main className="pt-6">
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
        <section className="grid grid-cols-1 gap-12 pt-12 pb-16 md:pb-24 xl:grid-cols-12 xl:gap-10">
          <div className="flex min-w-0 flex-col xl:col-span-7">
            <p className="eyebrow">qwen/qwen3.8-27b · 20 endpoints per round</p>
            <h1 className="mt-4 max-w-[18ch] text-h2 font-semibold sm:text-h1 tracking-tight text-balance text-fg-1">
              Which endpoints are really serving Qwen3.8-27B?
            </h1>
            <div className="mt-10 max-w-xl">{last ? <CachedHero hero={last} nowMs={nowMs} /> : <NoCachedHero />}</div>
            <div className="mt-6">
              <a href="/judge" className={controlClass("primary", "w-full sm:w-auto")}>
                Verify it yourself →
              </a>
            </div>
          </div>
          {/* the strip motif as empty tokens: nothing loaded, nothing sealed */}
          <ol aria-hidden className="grid grid-cols-4 content-start gap-2 xl:col-span-5">
            {Array.from({ length: 20 }, (_, i) => (
              <li key={i} className="aspect-[1/1.05] rounded-control border border-dashed border-line-strong" />
            ))}
          </ol>
        </section>
        <section aria-labelledby="how" className="border-t border-line py-16 md:py-24">
          <h2 id="how" className="text-h3 font-medium tracking-tight text-fg-1">
            How it works
          </h2>
          <p className="mt-3 mb-10 max-w-[60ch] text-meta text-fg-2">
            Every round is committed before it runs and opened after, so anyone can re-check the score.
          </p>
          <HowItWorks values={null} />
        </section>
      </main>
      <SiteFooter nowMs={nowMs} />
    </div>
  );
}

function CachedHero({ hero, nowMs }: { hero: LastHero; nowMs: number }) {
  return (
    <div data-testid="cached-hero" className="rounded-panel border border-line bg-surface-1 p-5">
      <p className="eyebrow">
        Last loaded · cached in this browser {relTime(new Date(hero.savedAtMs).toISOString(), nowMs)}
        {hero.fixture && " · FIXTURE · synthetic data"}
      </p>
      <p className="mt-3 flex flex-wrap items-baseline gap-x-3 gap-y-1">
        <span className="font-mono text-h1 font-medium tracking-tight tabular-nums text-fg-1">
          {hero.caught}
          <span className="text-fg-2">/{hero.nPlants}</span>
        </span>
        <span className="text-body text-fg-1">
          planted faults caught{" "}
          <a
            href={`/rounds/${hero.roundId}`}
            className="rounded-control underline decoration-line-strong underline-offset-4 hover:decoration-fg-2"
          >
            in round {hero.roundId}
          </a>{" "}
          at <span className="font-mono">{pct(hero.falseAccusationPct)}</span> false accusations
        </span>
      </p>
      <p className="mt-3 text-meta text-fg-3">A copy from your last visit: newer rounds may have revealed since.</p>
    </div>
  );
}

function NoCachedHero() {
  return (
    <div data-testid="no-cached-hero" className="rounded-panel border border-dashed border-line-strong p-5">
      <p className="eyebrow">No cached round</p>
      <p className="mt-3 text-pretty text-body text-fg-2">
        This browser hasn&apos;t loaded a round yet, so there are no figures to show until the feed is back. Every figure
        here comes from public round documents, and the walkthrough shows how to check one yourself.
      </p>
    </div>
  );
}
