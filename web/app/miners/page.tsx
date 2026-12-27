import { ArrowLeft, ArrowRight, ArrowUpRight } from "@phosphor-icons/react/dist/ssr";
import type { Metadata } from "next";
import { ErrorBanner } from "@/components/ErrorBanner";
import { IncentiveChart, IncentiveNotice } from "@/components/IncentiveChart";
import { MinerRules } from "@/components/MinerRules";
import { MinerTable } from "@/components/MinerTable";
import { SiteFooter } from "@/components/SiteFooter";
import { LocalChainBadge, SiteHeader } from "@/components/SiteHeader";
import { controlClass } from "@/components/styles";
import { feedSourceFor } from "@/lib/devFixtures";
import { chartNotice, incentiveHeadline, lastWeightSetRound, minerStats, seriesOn, sybilRule } from "@/lib/miners";
import { chainAdjective, roundRange } from "@/lib/scope";
import { REPO_PUBLIC, RUN_A_MINER_URL } from "@/lib/repo";
import { networkLabel } from "@/lib/round";
import { isLocalNetwork } from "@/lib/status";

/*
 * ISR like `/`: re-render at most every 5 min from the data cache (no Blob read). The page reads the
 * cached index.json (the incentive series comes with it) and the newest 10 revealed round documents
 * (each cached 24 h); see lib/data.ts for the read budget.
 */
export const revalidate = 300;

export const metadata: Metadata = { title: "Incentive · Quantsnare" };

const CONTAINER = "mx-auto max-w-[1240px] px-6 md:px-10";
const DEFAULT_MODEL = "qwen/qwen3.8-27b";

export default async function MinersPage({ searchParams }: PageProps<"/miners">) {
  // dev-only ?fixture=; in production searchParams is never read, so the route stays static
  const { feed, fixture } = await feedSourceFor(searchParams);
  const { index, series, rounds, chains, scope } = await feed.getMinersView();
  const nowMs = Date.now();
  const local = !!index && (index.status === "local_chain" || isLocalNetwork(index.network));
  const stats = minerStats(rounds);
  // incentive is read one round late: name the table's "Last weight set" round when it is newer
  const weightRound = lastWeightSetRound(stats);
  // sentences speak for the current chain only; the chart keeps the history, marked
  const own = scope ? seriesOn(series, scope.current) : [];
  const chain = scope?.chain ?? "";
  const headline = incentiveHeadline(own, weightRound);
  // M7: with < 2 rounds or every value 0 a notice replaces the plot and the table leads
  const notice = chartNotice(series, weightRound) && {
    text: chartNotice(own, weightRound)?.text ?? `No incentive from ${chainAdjective(chain)} rounds is recorded yet.`,
  };
  const model = rounds[0]?.plan.model ?? DEFAULT_MODEL;
  const latestId = rounds[0]?.id ?? null;
  const validator = rounds[0]?.validator_ss58 ?? null;

  const minersSection = index && (
    <Section
      id="miners"
      title="Miners"
      lede={`Every hotkey over the newest revealed ${chainAdjective(chain)} rounds. Plant accuracy is the share of planted faults it flagged (P ≥ 0.6); false accusations, the share of known-clean controls it flagged. A missing answer counts as not flagged; a round that didn't probe a miner counts nowhere for it.`}
    >
      <MinerTable stats={stats} rounds={rounds.length} chain={chain} />
      {scope && scope.local.length > 0 && (
        <p data-testid="local-rounds-note" className="mt-3 text-meta text-fg-3">
          {roundRange(scope.local, scope.current)} ran on a local chain and {scope.local.length === 1 ? "is" : "are"} not
          counted here.
        </p>
      )}
    </Section>
  );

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
        stale={index ? { updatedAt: index.updated_at, renderedAtMs: nowMs } : undefined}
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
                {/* off-site (the README) only once the repo is public; until then /judge step 5 */}
                {REPO_PUBLIC ? (
                  <ArrowUpRight aria-hidden weight="regular" className="size-4" />
                ) : (
                  <ArrowRight aria-hidden weight="regular" className="size-4" />
                )}
              </a>
              {latestId !== null && (
                <a href={`/rounds/${latestId}`} className={controlClass("ghost", "w-full sm:w-auto")}>
                  Check round {latestId}&apos;s scores →
                </a>
              )}
            </div>
          </div>

          <MinerRules sybil={sybilRule(rounds)} className="min-w-0 rounded-panel border border-line bg-surface-1 xl:col-span-5" />
        </section>

        {notice ? (
          <>
            {minersSection}
            <Section id="chart" title="Incentive by round" lede="Each miner kind's on-chain incentive, set by the validator's weights. The chart starts once there is something to draw.">
              <IncentiveNotice text={notice.text} series={own} />
            </Section>
          </>
        ) : (
          <>
            <Section
              id="chart"
              title="Incentive by round"
              lede="Each miner kind's on-chain incentive, set by the validator's weights. Hover or focus the chart for every kind at a round; click the legend to hide one."
            >
              <IncentiveChart series={series} chains={chains} />
            </Section>
            {minersSection}
          </>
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
