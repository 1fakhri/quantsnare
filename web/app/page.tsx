import { Check, LockSimple, X } from "@phosphor-icons/react/dist/ssr";
import { STATUS_LOOK } from "@/components/Chip";
import { CopyField } from "@/components/CopyField";
import { EmptyState } from "@/components/EmptyState";
import { EndpointStrip } from "@/components/EndpointStrip";
import { ErrorBanner } from "@/components/ErrorBanner";
import { FirstRunHint } from "@/components/FirstRunHint";
import { HeroNumber } from "@/components/HeroNumber";
import { HowItWorks } from "@/components/HowItWorks";
import { IncentivePreview } from "@/components/IncentivePreview";
import { KnownTruth } from "@/components/KnownTruth";
import { RoundClock } from "@/components/RoundClock";
import { SiteFooter } from "@/components/SiteFooter";
import { LocalChainBadge, SiteHeader } from "@/components/SiteHeader";
import { VerdictTable } from "@/components/VerdictTable";
import { controlClass } from "@/components/styles";
import {
  costPerVerdict,
  DEFAULT_LABELS,
  heroFigures,
  incentiveShares,
  indexIsStale,
  pooledHeadline,
  railValues,
  roundClock,
  stripModel,
  verdictRows,
  type Clock,
  type StripModel,
} from "@/lib/board";
import { blobFeed, type Feed } from "@/lib/data";
import { fixtureFeed, fixturesEnabled } from "@/lib/devFixtures";
import { modelDisplayName, relTime } from "@/lib/format";
import type { Scoreboard } from "@/lib/schema";
import { ignoreListSnippet, STATUS_LABEL } from "@/lib/status";

/*
 * Re-render at most every 5 min so relative times, staleness and the reveal clock stay current.
 * The Blob fetches keep their own revalidate (lib/data.ts), so a re-render reads the data cache,
 * not the store: this costs no Blob operations.
 */
export const revalidate = 300;

const DEFAULT_MODEL = "qwen/qwen3.8-27b";
const CONTAINER = "mx-auto max-w-[1240px] px-6 md:px-10";

/** Dev-only `?fixture=`; in production searchParams is never read, so the route stays static. */
async function pickFeed(searchParams: PageProps<"/">["searchParams"]): Promise<Feed> {
  if (!fixturesEnabled()) return blobFeed;
  const { fixture } = await searchParams;
  return (typeof fixture === "string" && (await fixtureFeed(fixture))) || blobFeed;
}

export default async function Home({ searchParams }: PageProps<"/">) {
  const feed = await pickFeed(searchParams);
  const sb = await feed.getScoreboard();
  const nowMs = Date.now();
  if (!sb) return <NoRoundsYet nowMs={nowMs} />;

  const hero = heroFigures(sb.index);
  const heroRound = hero
    ? hero.entry.id === sb.latestRevealed?.id
      ? sb.latestRevealed
      : await feed.getRevealedRound(hero.entry.id, sb.index)
    : null;
  const knownTruth = await feed.findKnownTruth(sb);
  const perVerdict = heroRound ? costPerVerdict(heroRound) : null;

  return (
    <Board
      sb={sb}
      nowMs={nowMs}
      hero={
        hero && {
          roundId: hero.entry.id,
          caughtPct: hero.entry.headline.caught_pct,
          falseAccusationPct: hero.entry.headline.false_accusation_pct,
          nPlants: hero.entry.headline.n_plants,
          nControls: hero.entry.headline.n_controls,
        }
      }
      fallbackFrom={hero?.fallbackFrom ?? (sb.noValidVerdicts ? sb.latestRevealed?.id ?? null : null)}
      cost={
        heroRound && perVerdict !== null
          ? { perVerdict, usd: heroRound.cost_usd, verdicts: Object.keys(heroRound.real_target_verdicts).length }
          : null
      }
      knownTruth={knownTruth}
    />
  );
}

/* ------------------------------------------------------------------ shared pieces */

function Headline({ model }: { model: string }) {
  return (
    <h1 className="mt-4 max-w-[18ch] text-h2 font-semibold sm:text-h1 tracking-tight text-balance text-fg-1">
      Which endpoints are really serving {modelDisplayName(model)}?
    </h1>
  );
}

function Section({ id, title, lede, children }: { id: string; title: string; lede: React.ReactNode; children: React.ReactNode }) {
  return (
    <section aria-labelledby={id} className="grid grid-cols-1 gap-6 border-t border-line py-16 md:py-24 lg:grid-cols-12 lg:gap-10">
      <div className="lg:col-span-4">
        <h2 id={id} className="text-h3 font-medium tracking-tight text-fg-1">
          {title}
        </h2>
        <p className="mt-3 max-w-[42ch] text-pretty text-meta text-fg-2">{lede}</p>
      </div>
      <div className="min-w-0 lg:col-span-8">{children}</div>
    </section>
  );
}

function StripLegend() {
  const item = "inline-flex items-center gap-1.5";
  return (
    <ul aria-label="Legend" className="mt-4 flex flex-wrap gap-x-4 gap-y-2 text-label text-fg-3">
      {(["flagged", "uncertain", "clean"] as const).map((s) => {
        const { Icon, mark } = STATUS_LOOK[s];
        return (
          <li key={s} className={item}>
            <Icon aria-hidden weight="regular" className={`size-3.5 ${mark}`} />
            {STATUS_LABEL[s]}
            <span className="font-mono">{s === "flagged" ? "≥ 0.6" : s === "clean" ? "≤ 0.3" : "0.3–0.6"}</span>
          </li>
        );
      })}
      <li className={item}>
        <Check aria-hidden weight="bold" className="size-3 text-fg-1" />
        <X aria-hidden weight="bold" className="size-3 text-fg-1" />
        vs planted truth
      </li>
      <li className={item}>
        <LockSimple aria-hidden weight="regular" className="size-3.5" />
        sealed
      </li>
    </ul>
  );
}

const RAIL_LEDE = "Every round is committed before it runs and opened after, so anyone can re-check the score.";

/* ------------------------------------------------------------------ empty (no index.json yet) */

function NoRoundsYet({ nowMs }: { nowMs: number }) {
  const strip: StripModel = { mode: "empty", roundId: null, tiles: DEFAULT_LABELS.map((label) => ({ label, state: "sealed" })) };
  return (
    <div className={CONTAINER}>
      <SiteHeader />
      <main>
        <section className="grid grid-cols-1 gap-12 pt-12 pb-16 md:pt-16 md:pb-24 xl:grid-cols-12 xl:gap-10">
          <div className="xl:col-span-7">
            <p className="eyebrow">{DEFAULT_MODEL} · 20 endpoints per round</p>
            <Headline model={DEFAULT_MODEL} />
            <EmptyState
              className="mt-10 max-w-xl"
              title="No verdicts yet"
              body="The first reveal lands after round 1. Each round plants known faults among 20 anonymized endpoints, seals every miner's verdicts, then reveals the plan so anyone can check the score."
              action={
                <a href="/judge" className={controlClass("ghost")}>
                  Verify it yourself →
                </a>
              }
            />
          </div>
          <div className="flex flex-col gap-4 xl:col-span-5">
            <RoundClock clock={{ kind: "none" }} stale={false} paused={false} />
            <EndpointStrip strip={strip} />
          </div>
        </section>
        <section aria-labelledby="how" className="border-t border-line py-16 md:py-24">
          <h2 id="how" className="text-h3 font-medium tracking-tight text-fg-1">
            How it works
          </h2>
          <p className="mt-3 mb-10 max-w-[60ch] text-meta text-fg-2">{RAIL_LEDE}</p>
          <HowItWorks values={null} />
        </section>
      </main>
      <SiteFooter nowMs={nowMs} />
    </div>
  );
}

/* ------------------------------------------------------------------ the scoreboard */

type BoardProps = {
  sb: Scoreboard;
  nowMs: number;
  hero: React.ComponentProps<typeof HeroNumber>["hero"];
  fallbackFrom: number | null;
  cost: React.ComponentProps<typeof HeroNumber>["cost"];
  knownTruth: React.ComponentProps<typeof KnownTruth>["kt"];
};

function clockNote(clock: Clock, shownRound: number | null): string | null {
  const showing = shownRound !== null ? ` Showing round ${shownRound}.` : "";
  if (clock.kind === "no_reveal") return `Round ${clock.roundId} didn't reveal: the validator may be offline.${showing}`;
  if (clock.kind === "did_not_complete") return `Round ${clock.roundId} did not complete.${showing}`;
  return null;
}

function Board({ sb, nowMs, hero, fallbackFrom, cost, knownTruth }: BoardProps) {
  const { index, latestRevealed, verdicts } = sb;
  const model = latestRevealed?.plan.model ?? verdicts?.payload.model ?? DEFAULT_MODEL;
  const clock = roundClock(sb, nowMs);
  const strip = stripModel(sb, clock);
  const stale = indexIsStale(index, nowMs);
  const paused = sb.status === "paused_credit";
  const nEndpoints = (clock.kind === "sealed" ? sb.inProgress?.labels?.length : latestRevealed?.labels.length) || 20;
  const rows = verdictRows(sb);
  const flagged = rows.filter((v) => v.status === "flagged").length;
  const note = clockNote(clock, strip.mode === "revealed" ? strip.roundId : null);
  const newest = [...index.rounds].sort((a, b) => b.id - a.id)[0];
  const roles = latestRevealed && strip.mode === "revealed" ? countRoles(latestRevealed.plan.endpoints) : null;
  const validator = verdicts?.validatorSs58 ?? latestRevealed?.validator_ss58 ?? null;

  return (
    <div className={CONTAINER}>
      <SiteHeader badge={sb.localChain ? <LocalChainBadge /> : undefined} meta={`netuid ${index.netuid}`} />
      <main>
        {paused && (
          <ErrorBanner
            tone="notice"
            className="mt-6"
            title="Rounds are paused: the audit credit ran out."
            detail={`The verdicts below are from round ${latestRevealed?.id ?? "—"} and stay valid. New rounds start once credit is topped up.`}
          />
        )}

        <section className="grid grid-cols-1 gap-12 pt-12 pb-16 md:pt-16 md:pb-24 xl:grid-cols-12 xl:gap-10">
          <div className="flex min-w-0 flex-col xl:col-span-7">
            <p className="eyebrow">
              {model} · {nEndpoints} endpoints per round · {sb.localChain ? "local chain" : "testnet"} netuid {index.netuid}
            </p>
            <Headline model={model} />
            <div className="mt-10">
              <HeroNumber hero={hero} cost={cost} pooled={pooledHeadline(index)} fallbackFrom={fallbackFrom} />
            </div>
            <div className="mt-10 max-w-xl">
              <CopyField
                primary
                label="OpenRouter request · provider"
                buttonLabel="Copy OpenRouter ignore list"
                value={ignoreListSnippet(sb)}
                secondary={
                  <a href="/judge" className={controlClass("ghost", "w-full sm:w-auto")}>
                    Verify it yourself →
                  </a>
                }
              />
              <p className="mt-3 text-meta text-fg-3">
                {flagged === 0
                  ? "Nothing is flagged in the latest signed list, so the ignore list is empty. Uncertain verdicts (0.3–0.6) are never added."
                  : `Skips the ${flagged} flagged endpoint${flagged === 1 ? "" : "s"} (P(degraded) ≥ 0.6). Uncertain verdicts are never added.`}
              </p>
              <FirstRunHint />
            </div>
          </div>

          <div className="flex min-w-0 flex-col xl:col-span-5">
            <div className="flex flex-wrap items-center justify-between gap-x-4 gap-y-2">
              <RoundClock
                clock={clock}
                startedAgo={newest ? relTime(newest.started_at, nowMs) : undefined}
                stale={stale}
                paused={paused}
              />
              {roles && (
                <p className="font-mono text-label text-fg-3">
                  {roles.target} targets · {roles.control} controls · {roles.plant} plants
                </p>
              )}
            </div>
            {note && (
              <p className="mt-3 rounded-control border border-line-strong bg-surface-2 px-3 py-2 text-meta text-fg-1">{note}</p>
            )}
            <EndpointStrip strip={strip} className="mt-4" />
            {strip.mode !== "empty" && <StripLegend />}
          </div>
        </section>

        <Section
          id="verdicts"
          title="Real-provider verdicts"
          lede={
            <>
              P(degraded) for each real OpenRouter endpoint in round {verdicts?.payload.round_id ?? "—"}, from the
              validator&apos;s signed list. Expand a row for each miner&apos;s answer.
            </>
          }
        >
          <VerdictTable
            rows={rows}
            roundId={verdicts?.payload.round_id ?? null}
            validatorSs58={verdicts?.validatorSs58 ?? null}
            nowMs={nowMs}
          />
        </Section>

        <Section
          id="known-truth"
          title="Known-truth check"
          lede="An endpoint that honestly declares fp4 isn't serving the BF16 weights the model is listed with, so the network should flag it. Real rows only."
        >
          <KnownTruth kt={knownTruth} latestRoundId={latestRevealed?.id ?? null} />
        </Section>

        <section aria-labelledby="how" className="border-t border-line py-16 md:py-24">
          <h2 id="how" className="text-h3 font-medium tracking-tight text-fg-1">
            How it works
          </h2>
          <p className="mt-3 mb-10 max-w-[60ch] text-meta text-fg-2">{RAIL_LEDE}</p>
          <HowItWorks values={railValues(sb, clock)} />
        </section>

        <Section
          id="incentive"
          title="Incentive"
          lede="Who earns: each miner kind's share of the subnet's incentive. Honest detection should take the most; copying and always-clean should take nothing."
        >
          <IncentivePreview shares={incentiveShares(index)} />
        </Section>
      </main>
      <SiteFooter netuid={index.netuid} validatorSs58={validator} updatedAt={index.updated_at} nowMs={nowMs} stale={stale} />
    </div>
  );
}

function countRoles(endpoints: { role: "target" | "control" | "plant" }[]) {
  const c = { target: 0, control: 0, plant: 0 };
  for (const e of endpoints) c[e.role] += 1;
  return c;
}
