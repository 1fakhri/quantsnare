import { ArrowLeft, ArrowUpRight } from "@phosphor-icons/react/dist/ssr";
import type { Metadata } from "next";
import { ErrorBanner } from "@/components/ErrorBanner";
import { IncentiveChart } from "@/components/IncentiveChart";
import { MinerTable } from "@/components/MinerTable";
import { SiteFooter } from "@/components/SiteFooter";
import { LocalChainBadge, SiteHeader } from "@/components/SiteHeader";
import { StaleNotice } from "@/components/StaleNotice";
import { controlClass } from "@/components/styles";
import { feedSourceFor } from "@/lib/devFixtures";
import { incentiveHeadline, minerStats } from "@/lib/miners";
import { networkLabel } from "@/lib/round";
import { isLocalNetwork } from "@/lib/status";

/*
 * ISR like `/`: re-render at most every 5 min from the data cache (no Blob read). The page reads the
 * cached index.json (the incentive series comes with it) and the newest 10 revealed round documents
 * (each cached 24 h); see lib/data.ts for the read budget.
 */
export const revalidate = 300;

export const metadata: Metadata = { title: "Incentive · Quantsnare" };

/** The quickstart anchor in the repo README (written with the README in Task 16). */
const RUN_A_MINER_URL = "https://github.com/1fakhri/quantsnare#run-a-miner";
const CONTAINER = "mx-auto max-w-[1240px] px-6 md:px-10";
const DEFAULT_MODEL = "qwen/qwen3.8-27b";

/** How a miner's score is made: why copying, always-clean and Sybils don't pay (subnet scoring). */
const RULES: { term: string; body: string }[] = [
  { term: "Scored on known truth", body: "Only planted faults and known-clean controls count. Plants are new each round and stay secret until the reveal, so last round’s public verdicts are no answer key." },
  { term: "False accusations cost 3×", body: "Flagging a clean control weighs three times a missed plant, so “flag everything” loses." },
  { term: "Beat the coin flip", body: "The score is Brier skill over P = 0.5 for every endpoint: always-clean and other zero-effort answers earn 0." },
  { term: "Identical answers split one score", body: "Five hotkeys sending the same sealed vector share a single score, so Sybils gain nothing." },
];

export default async function MinersPage({ searchParams }: PageProps<"/miners">) {
  // dev-only ?fixture=; in production searchParams is never read, so the route stays static
  const { feed, fixture } = await feedSourceFor(searchParams);
  const { index, series, rounds } = await feed.getMinersView();
  const nowMs = Date.now();
  const local = !!index && (index.status === "local_chain" || isLocalNetwork(index.network));
  const headline = incentiveHeadline(series);
  const stats = minerStats(rounds);
  const model = rounds[0]?.plan.model ?? DEFAULT_MODEL;
  const latestId = rounds[0]?.id ?? null;
  const validator = rounds[0]?.validator_ss58 ?? null;

  return (
    <div className={CONTAINER}>
      <SiteHeader
        badge={
          <>
            {fixture && (
              <span className="inline-flex h-7 items-center rounded-pill border border-dashed border-fg-3 px-3 font-mono text-label tracking-[0.08em] text-fg-2">
                FIXTURE · synthetic data
              </span>
            )}
            {local && <LocalChainBadge />}
          </>
        }
        meta={index ? `netuid ${index.netuid}` : undefined}
      />
      <nav aria-label="Breadcrumb" className="pt-6">
        <a
          href="/"
          className="-mx-2 inline-flex min-h-11 items-center gap-2 rounded-control px-2 text-meta text-fg-2 hover:bg-surface-2 hover:text-fg-1"
        >
          <ArrowLeft aria-hidden weight="regular" className="size-4" />
          Scoreboard
        </a>
      </nav>

      <main>
        {index?.status === "paused_credit" && (
          <ErrorBanner
            tone="notice"
            className="mt-6"
            title="Rounds are paused: the audit credit ran out."
            detail="Incentive and miner results below are from the last revealed rounds. New rounds start once credit is topped up."
          />
        )}
        {index && <StaleNotice className="mt-6" updatedAt={index.updated_at} renderedAtMs={nowMs} />}

        <section className="grid grid-cols-1 gap-10 pt-8 pb-14 md:pb-20 xl:grid-cols-12 xl:gap-10">
          <div className="flex min-w-0 flex-col xl:col-span-7">
            <p className="eyebrow">
              {model} · {index ? `${local ? "local chain" : networkLabel(index.network)} netuid ${index.netuid}` : "no rounds yet"}
            </p>
            <h1 className="mt-4 text-h2 font-semibold tracking-tight text-balance text-fg-1 sm:text-h1">Incentive by miner kind</h1>
            {headline ? (
              <p data-testid="incentive-headline" className="mt-5 max-w-[60ch] text-pretty text-lead text-fg-2">
                {headline.text}
              </p>
            ) : (
              <p className="mt-5 max-w-[60ch] text-pretty text-lead text-fg-2">
                Who earns on the subnet, round by round. The first figures appear once a round&apos;s weights reach the chain,
                one round after its reveal.
              </p>
            )}
            <div className="mt-8 flex flex-col gap-3 sm:flex-row sm:items-center">
              <a href={RUN_A_MINER_URL} className={controlClass("primary", "w-full sm:w-auto")}>
                Run a miner
                <ArrowUpRight aria-hidden weight="regular" className="size-4" />
              </a>
              {latestId !== null && (
                <a href={`/rounds/${latestId}`} className={controlClass("ghost", "w-full sm:w-auto")}>
                  Check round {latestId}&apos;s scores →
                </a>
              )}
            </div>
          </div>

          <aside aria-labelledby="rules" className="min-w-0 rounded-panel border border-line bg-surface-1 xl:col-span-5">
            <h2 id="rules" className="eyebrow border-b border-line px-5 py-3">
              How a miner earns
            </h2>
            <dl className="flex flex-col divide-y divide-line">
              {RULES.map((r) => (
                <div key={r.term} className="px-5 py-3.5">
                  <dt className="text-meta font-medium text-fg-1">{r.term}</dt>
                  <dd className="mt-1 text-meta text-fg-2">{r.body}</dd>
                </div>
              ))}
            </dl>
          </aside>
        </section>

        <Section
          id="chart"
          title="Incentive by round"
          lede="Each miner kind's on-chain incentive, set by the validator's weights. Hover or focus the chart for every kind at a round; click the legend to hide one."
        >
          <IncentiveChart series={series} />
        </Section>

        {index && (
          <Section
            id="miners"
            title="Miners"
            lede="Every hotkey over the newest revealed rounds. Plant accuracy is the share of planted faults it flagged (P ≥ 0.6); false accusations, the share of known-clean controls it flagged. A missing answer counts as not flagged."
          >
            <MinerTable stats={stats} rounds={rounds.length} />
          </Section>
        )}
      </main>
      <SiteFooter netuid={index?.netuid} validatorSs58={validator} updatedAt={index?.updated_at} nowMs={nowMs} />
    </div>
  );
}

function Section({ id, title, lede, children }: { id: string; title: string; lede: React.ReactNode; children: React.ReactNode }) {
  return (
    <section aria-labelledby={id} className="border-t border-line py-14 md:py-20">
      <div className="mb-8 grid grid-cols-1 gap-3 lg:grid-cols-12 lg:gap-10">
        <h2 id={id} className="text-h3 font-medium tracking-tight text-fg-1 lg:col-span-4">
          {title}
        </h2>
        <p className="max-w-[64ch] text-pretty text-meta text-fg-2 lg:col-span-8">{lede}</p>
      </div>
      {children}
    </section>
  );
}
