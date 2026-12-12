import { ArrowLeft, CheckCircle, LockSimple, XCircle } from "@phosphor-icons/react/dist/ssr";
import type { Metadata } from "next";
import { notFound } from "next/navigation";
import { CostPanel } from "@/components/CostPanel";
import { Panel } from "@/components/Panel";
import { RelTime } from "@/components/RelTime";
import { RevealMatrix } from "@/components/RevealMatrix";
import { RoundStateNotice } from "@/components/RoundStateNotice";
import { SealedClock } from "@/components/SealedClock";
import { SiteFooter } from "@/components/SiteFooter";
import { LocalChainBadge, SiteHeader } from "@/components/SiteHeader";
import { StatusTimeline } from "@/components/StatusTimeline";
import { VerifyHash } from "@/components/VerifyHash";
import { DEFAULT_LABELS, REVEAL_GRACE_MS, type Clock } from "@/lib/board";
import { cn } from "@/lib/cn";
import { blobFeed, toRoundId } from "@/lib/data";
import { feedFor, fixturesEnabled } from "@/lib/devFixtures";
import { drandRoundTimeMs } from "@/lib/drand";
import { pct, shortKey } from "@/lib/format";
import {
  costFigures,
  networkLabel,
  revealedMatrix,
  revealedTimeline,
  sealedMatrix,
  sealedTimeline,
} from "@/lib/round";
import type { PublicIndex, RevealedRound, SealedEntry } from "@/lib/schema";
import { isLocalNetwork, roundPhase } from "@/lib/status";

/*
 * ISR. Revealed rounds never change; the page re-renders at most every 5 min (relative times, a
 * sealed round's "didn't reveal") from the data cache, which costs no Blob read. A validator ping
 * expires "latest" (index.json), so a sealed or not-yet-listed round's page refreshes when it
 * changes. Unknown ids render on demand from the cached index.json only: lib/data.ts reads a round
 * document only for ids the index lists as revealed.
 */
export const revalidate = 300;
export const dynamicParams = true;

/** Build-time prerender of the newest revealed rounds: one round read each (cached 24 h). */
const PRERENDER_ROUNDS = 5;

async function staticParams(): Promise<{ id: string }[]> {
  try {
    const index = await blobFeed.getIndex();
    return (index?.rounds ?? [])
      .filter((r) => r.status === "revealed")
      .sort((a, b) => b.id - a.id)
      .slice(0, PRERENDER_ROUNDS)
      .map((r) => ({ id: String(r.id) }));
  } catch {
    return []; // the store is unreachable at build: every round renders on demand instead
  }
}

/*
 * Production (every Vercel build) exports generateStaticParams, so the route is ISR. A local build
 * with the dev-only fixtures on (QS_FIXTURES=1, the Playwright run) leaves it out: the route then
 * renders on demand, so ?fixture= (a request-time searchParam) can pick the documents. On an ISR
 * route searchParams can't be read at request time at all.
 */
export const generateStaticParams = fixturesEnabled() ? undefined : staticParams;

/** States that aren't a round page worth indexing (the index read is the page's own, deduped by the data cache). */
const NOINDEX = new Set(["not_found", "older_than_window", "unreadable"]);

export async function generateMetadata({ params, searchParams }: PageProps<"/rounds/[id]">): Promise<Metadata> {
  const { id } = await params;
  const n = toRoundId(id);
  if (n === null || String(n) !== id) return { title: "Not found · Quantsnare", robots: { index: false } };
  const title = `Round ${n} · Quantsnare`;
  const { lookup } = await (await feedFor(searchParams)).getRoundView(n);
  return lookup.reason && NOINDEX.has(lookup.reason) ? { title, robots: { index: false } } : { title };
}

const CONTAINER = "mx-auto max-w-[1240px] px-6 md:px-10";
const DEFAULT_MODEL = "qwen/qwen3.8-27b";

export default async function RoundPage({ params, searchParams }: PageProps<"/rounds/[id]">) {
  const { id } = await params;
  const n = toRoundId(id);
  // one URL per round: "01", "1.0" or "abc" are not round ids (and cost no read)
  if (n === null || String(n) !== id) notFound();

  const feed = await feedFor(searchParams);
  const { index, lookup } = await feed.getRoundView(n);
  const nowMs = Date.now();
  const local = !!index && (index.status === "local_chain" || isLocalNetwork(index.network));
  const latestRevealedId = newestRevealedId(index);

  let body: React.ReactNode;
  const showBreadcrumb = !!lookup.round || lookup.reason === "sealed";
  if (lookup.round) {
    body = <RevealedRoundView round={lookup.round} />;
  } else if (lookup.reason === "sealed") {
    const entry = index?.rounds.find((r): r is SealedEntry => r.id === n && r.status === "sealed") ?? null;
    body = <SealedRoundView id={n} entry={entry} index={index} nowMs={nowMs} />;
  } else {
    const entry = index?.rounds.find((r) => r.id === n);
    body = (
      <RoundStateNotice
        kind={lookup.reason}
        roundId={n}
        newestId={index?.rounds.length ? Math.max(...index.rounds.map((r) => r.id)) : null}
        latestRevealedId={latestRevealedId}
        startedAt={entry?.started_at ?? null}
      />
    );
  }

  const validator = lookup.round?.validator_ss58 ?? null;
  return (
    <div className={CONTAINER}>
      <SiteHeader badge={local ? <LocalChainBadge /> : undefined} meta={index ? `netuid ${index.netuid}` : undefined} />
      {/* the designed notices carry their own way back */}
      {showBreadcrumb && (
      <nav aria-label="Breadcrumb" className="pt-6">
        <a
          href="/"
          className="-mx-2 inline-flex min-h-11 items-center gap-2 rounded-control px-2 text-meta text-fg-2 hover:bg-surface-2 hover:text-fg-1"
        >
          <ArrowLeft aria-hidden weight="regular" className="size-4" />
          Scoreboard
        </a>
      </nav>
      )}
      <main>{body}</main>
      <SiteFooter netuid={index?.netuid} validatorSs58={validator} updatedAt={index?.updated_at} nowMs={nowMs} />
    </div>
  );
}

function newestRevealedId(index: PublicIndex | null): number | null {
  const ids = (index?.rounds ?? []).filter((r) => r.status === "revealed").map((r) => r.id);
  return ids.length ? Math.max(...ids) : null;
}

/* ------------------------------------------------------------------ shared pieces */

function RoundHeader({
  id,
  eyebrow,
  status,
  lede,
  meta,
}: {
  id: number;
  eyebrow: string;
  status: { label: string; tone: "revealed" | "sealed" | "missed" };
  lede: React.ReactNode;
  meta: React.ReactNode;
}) {
  const Icon = status.tone === "revealed" ? CheckCircle : status.tone === "sealed" ? LockSimple : XCircle;
  return (
    <header className="pt-6 pb-10 md:pb-12">
      <p className="eyebrow">{eyebrow}</p>
      <div className="mt-4 flex flex-wrap items-center gap-x-5 gap-y-3">
        <h1 className="text-h2 font-semibold tracking-tight text-fg-1 sm:text-h1">Round {id}</h1>
        <span
          className={cn(
            "inline-flex h-8 items-center gap-1.5 rounded-pill border px-3 text-meta",
            status.tone === "revealed" && "border-line-strong bg-surface-1 text-fg-1",
            status.tone === "sealed" && "hatch border-line-strong text-fg-1",
            status.tone === "missed" && "border-flagged/40 bg-flagged-tint text-fg-1",
          )}
        >
          <Icon aria-hidden weight="regular" className={cn("size-4", status.tone === "missed" ? "text-flagged" : "text-fg-2")} />
          {status.label}
        </span>
      </div>
      <p className="mt-4 max-w-[64ch] text-pretty text-lead text-fg-2">{lede}</p>
      <p className="mt-3 font-mono text-label text-fg-3">{meta}</p>
    </header>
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

/* ------------------------------------------------------------------ revealed */

function RevealedRoundView({ round }: { round: RevealedRound }) {
  const roles = { target: 0, control: 0, plant: 0 };
  for (const e of round.plan.endpoints) roles[e.role] += 1;
  const h = round.headline;
  return (
    <>
      <RoundHeader
        id={round.id}
        eyebrow={`${round.plan.model} · ${networkLabel(round.network)} netuid ${round.netuid}`}
        status={{ label: "Revealed", tone: "revealed" }}
        lede={
          <>
            {roles.target} real targets, {roles.control} known-clean controls and {roles.plant} planted faults, anonymized as{" "}
            {round.labels.length} endpoints.{" "}
            {h ? (
              <>
                The network caught <span className="font-mono text-fg-1">{pct(h.caught_pct)}</span> of the plants at{" "}
                <span className="font-mono text-fg-1">{pct(h.false_accusation_pct)}</span> false accusations.
              </>
            ) : (
              "No sealed verdict opened, so nothing was scored this round."
            )}
          </>
        }
        meta={
          <>
            started <RelTime iso={round.started_at} /> · validator <span title={round.validator_ss58}>{shortKey(round.validator_ss58)}</span>
          </>
        }
      />

      <section className="grid grid-cols-1 gap-8 pb-16 xl:grid-cols-12 xl:gap-10">
        <div className="min-w-0 xl:col-span-7">
          <VerifyHash
            roundId={round.id}
            committedHash={round.plan_hash}
            commitBlock={round.plan_commit_block}
            network={round.network}
            validatorSs58={round.validator_ss58}
            source={{ planCanonical: round.plan_canonical ?? null, plan: round.plan }}
          />
        </div>
        <div className="min-w-0 xl:col-span-5">
          <Panel title="Timeline">
            <StatusTimeline steps={revealedTimeline(round)} network={round.network} />
          </Panel>
        </div>
      </section>

      <Section
        id="matrix"
        title="Reveal matrix"
        lede="Every miner's P(degraded) for every endpoint, next to what was planted. Plants should be flagged and controls clean; targets are real providers, so they have no planted truth. Rounds score plants and controls only."
      >
        <RevealMatrix revealed={revealedMatrix(round)} />
      </Section>

      <Section
        id="cost"
        title="Cost"
        lede="What this round spent on OpenRouter probes, and what it produced for a buyer: one verdict per real provider endpoint."
      >
        <CostPanel cost={costFigures(round)} roundId={round.id} />
      </Section>
    </>
  );
}

/* ------------------------------------------------------------------ sealed */

function SealedRoundView({
  id,
  entry,
  index,
  nowMs,
}: {
  id: number;
  /** The index entry with the sealed details (null when only a lagging CDN copy says "sealed"). */
  entry: SealedEntry | null;
  index: PublicIndex | null;
  nowMs: number;
}) {
  const phase = roundPhase(id, null, index);
  const abandoned = phase === "did_not_complete";
  const e: SealedEntry = entry ?? { id, status: "sealed", started_at: "" };
  const revealAtMs = e.reveal_drand_round != null ? drandRoundTimeMs(e.reveal_drand_round) : null;
  const missed = abandoned || (revealAtMs !== null && nowMs > revealAtMs + REVEAL_GRACE_MS);
  const clock: Clock = abandoned ? { kind: "did_not_complete", roundId: id } : { kind: "sealed", roundId: id, revealAtMs };
  const network = index?.network ?? "";
  return (
    <>
      <RoundHeader
        id={id}
        eyebrow={`${DEFAULT_MODEL} · ${networkLabel(network)} netuid ${index?.netuid ?? "—"}`}
        status={missed ? { label: abandoned ? "Did not complete" : "Didn't reveal", tone: "missed" } : { label: "Verdicts sealed", tone: "sealed" }}
        lede={
          missed
            ? "The plan was committed and verdicts were sealed, but the round never revealed: the validator may have stopped. Without a reveal nothing is scored and the plan stays private."
            : "The plan is committed on chain and every miner's verdicts are timelock-sealed. The plan, the verdicts and the scores publish together at the reveal."
        }
        meta={
          e.started_at ? (
            <>
              started <RelTime iso={e.started_at} />
              {e.validator_ss58 && (
                <>
                  {" "}
                  · validator <span title={e.validator_ss58}>{shortKey(e.validator_ss58)}</span>
                </>
              )}
            </>
          ) : (
            "details publish with the reveal"
          )
        }
      />

      <section className="grid grid-cols-1 gap-8 pb-16 xl:grid-cols-12 xl:gap-10">
        <div className="min-w-0 xl:col-span-7">
          <VerifyHash
            roundId={id}
            committedHash={e.plan_hash ?? null}
            commitBlock={e.plan_commit_block ?? null}
            network={network}
            validatorSs58={e.validator_ss58 ?? null}
            source={null}
          />
        </div>
        <div className="flex min-w-0 flex-col gap-4 xl:col-span-5">
          <SealedClock clock={clock} renderedAtMs={nowMs} />
          <Panel title="Timeline">
            <StatusTimeline steps={sealedTimeline(e, abandoned ? Number.POSITIVE_INFINITY : nowMs)} network={network} />
          </Panel>
        </div>
      </section>

      <Section
        id="matrix"
        title="Reveal matrix"
        lede="Before the reveal there is nothing to show but the labels and the miners that sealed a verdict vector."
      >
        <RevealMatrix sealed={sealedMatrix(e.labels?.length ? e.labels : DEFAULT_LABELS, e.sealed_sha256)} />
      </Section>
    </>
  );
}
