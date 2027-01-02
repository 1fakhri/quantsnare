import { ControlNotice } from "@/components/ControlNotice";
import { CopyField } from "@/components/CopyField";
import { EmptyState } from "@/components/EmptyState";
import { EndpointStrip } from "@/components/EndpointStrip";
import { ErrorBanner } from "@/components/ErrorBanner";
import { HeroNumber } from "@/components/HeroNumber";
import { HowItWorks } from "@/components/HowItWorks";
import { IncentivePreview } from "@/components/IncentivePreview";
import { KnownTruth } from "@/components/KnownTruth";
import { RememberHero } from "@/components/LastHero";
import { RoundClock } from "@/components/RoundClock";
import { StripPanel } from "@/components/StripPanel";
import { SiteFooter } from "@/components/SiteFooter";
import { FixtureBadge, LocalChainBadge, SiteHeader } from "@/components/SiteHeader";
import { VerdictTable } from "@/components/VerdictTable";
import { controlClass } from "@/components/styles";
import {
  caughtCount,
  closestCall,
  costPerVerdict,
  DEFAULT_LABELS,
  heroFigures,
  incentiveShares,
  offGradeControls,
  pooledHeadline,
  railValues,
  roleCounts,
  roundClock,
  stripModel,
  verdictRows,
  type StripModel,
} from "@/lib/board";
import { feedSourceFor } from "@/lib/devFixtures";
import { drandRoundTimeMs } from "@/lib/drand";
import type { ChainScope } from "@/lib/scope";
import { formatP, modelDisplayName } from "@/lib/format";
import type { PublicIndex, RevealedRound, Scoreboard } from "@/lib/schema";
import { FLAG_P, ignoreListSnippet, ignoreSlugs } from "@/lib/status";

/*
 * Re-render at most every 5 min. Relative times, staleness and "didn't reveal" are also re-derived
 * on the client from the embedded timestamps, since ISR can serve an old render.
 * The Blob reads keep their own revalidate (lib/data.ts), so a re-render reads the read cache,
 * not the store: this costs no Blob operations.
 */
export const revalidate = 300;

const DEFAULT_MODEL = "qwen/qwen3.8-27b";
const CONTAINER = "mx-auto max-w-[1240px] px-6 md:px-10";

export default async function Home({ searchParams }: PageProps<"/">) {
  // dev-only ?fixture=; in production searchParams is never read, so the route stays static
  const { feed, fixture } = await feedSourceFor(searchParams);
  const sb = await feed.getScoreboard();
  const nowMs = Date.now();
  if (!sb) return <NoRoundsYet nowMs={nowMs} fixture={fixture !== null} />;

  const { scope } = await feed.getHistory(sb.index);
  const hero = heroFigures(sb.index, scope.current);
  const heroRound = hero
    ? hero.entry.id === sb.latestRevealed?.id
      ? sb.latestRevealed
      : await feed.getRevealedRound(hero.entry.id, sb.index)
    : null;
  // the round the signed list was produced in, when it isn't the latest revealed one (rows keep their data)
  const signedId = sb.verdicts?.payload.round_id ?? null;
  const signedRound =
    signedId === null || signedId === sb.latestRevealed?.id
      ? null
      : signedId === heroRound?.id
        ? heroRound
        : await feed.getRevealedRound(signedId, sb.index);
  const knownTruth = await feed.findKnownTruth(sb);
  const perVerdict = heroRound ? costPerVerdict(heroRound) : null;
  const counts = heroRound ? roleCounts(heroRound) : null;
  const caught = hero ? caughtCount(hero.entry.headline) : null;
  const payload = sb.verdicts?.payload ?? null;
  const fallbackFrom = hero?.fallbackFrom ?? (sb.noHeadline ? (sb.latestRevealed?.id ?? null) : null);

  return (
    <Board
      sb={sb}
      scope={scope}
      nowMs={nowMs}
      fixture={fixture !== null}
      hero={
        hero &&
        caught && {
          roundId: hero.entry.id,
          caught: caught.caught,
          nPlants: caught.of,
          falseAccusationPct: hero.entry.headline.false_accusation_pct,
          nControls: hero.entry.headline.n_controls,
          controlsUnavailable: counts?.control.unavailable ?? 0,
        }
      }
      fallbackFrom={fallbackFrom}
      fallbackNoPlants={sb.index.rounds.some((r) => r.id === fallbackFrom && r.status === "revealed" && !r.no_valid_verdicts)}
      cost={
        heroRound && perVerdict !== null
          ? {
              perVerdict,
              usd: heroRound.cost_usd,
              verdicts: Object.keys(heroRound.real_target_verdicts).length,
              targetsUnavailable: counts?.target.unavailable ?? 0,
            }
          : null
      }
      buyerList={payload && { roundId: payload.round_id, flagged: ignoreSlugs(payload), checked: payload.verdicts.length }}
      signedRound={signedRound}
      offGrade={heroRound ? offGradeControls(heroRound) : null}
      knownTruth={knownTruth}
      heroRevealedAtMs={heroRound ? drandRoundTimeMs(heroRound.reveal_drand_round) : null}
    />
  );
}

/** The local-chain history's rounds that did (or didn't) open valid verdicts, ascending. */
function localRounds(index: PublicIndex, scope: ChainScope, scored: boolean): number[] {
  const ids = new Set(index.rounds.flatMap((r) => (r.status === "revealed" && !!r.headline === scored ? [r.id] : [])));
  return scope.local.filter((id) => ids.has(id));
}

/* ------------------------------------------------------------------ shared pieces */

function Headline({ model }: { model: string }) {
  return (
    <h1 className="mt-4 max-w-[18ch] text-h2 font-semibold sm:text-h1 tracking-tight text-balance text-fg-1">
      Which endpoints are really serving {modelDisplayName(model)}?
    </h1>
  );
}

/**
 * A calm 4/8 section. The left heading and lede stick beside a long right column (UI gate 1, C8), so
 * the column never becomes a dead gutter; `nav` adds a mini table of contents under the lede.
 */
function Section({ id, title, lede, nav, children }: { id: string; title: string; lede: React.ReactNode; nav?: React.ReactNode; children: React.ReactNode }) {
  return (
    <section aria-labelledby={id} className="grid grid-cols-1 gap-6 border-t border-line py-16 md:py-24 lg:grid-cols-12 lg:gap-10">
      <div data-sticky className="lg:sticky lg:top-6 lg:col-span-4 lg:self-start">
        <h2 id={id} className="text-h3 font-medium tracking-tight text-fg-1">
          {title}
        </h2>
        <p className="mt-3 max-w-[42ch] text-pretty text-meta text-fg-2">{lede}</p>
        {nav}
      </div>
      <div className="min-w-0 lg:col-span-8">{children}</div>
    </section>
  );
}

/** The real-provider section's mini table of contents for everything below the fold (C8). */
function PageToc() {
  const links: [string, string][] = [
    ["Verdicts", "verdicts"],
    ["Known truth", "known-truth"],
    ["How it works", "how"],
    ["Incentive", "incentive"],
  ];
  return (
    <nav aria-label="Below the fold" className="mt-6 max-lg:hidden">
      <ul className="flex flex-col">
        {links.map(([label, id]) => (
          <li key={id}>
            <a
              href={`#${id}`}
              className="-mx-2 inline-flex min-h-11 w-fit items-center rounded-control px-2 text-meta text-fg-2 underline decoration-line-strong underline-offset-4 hover:bg-surface-2 hover:text-fg-1 hover:decoration-fg-2"
            >
              {label}
            </a>
          </li>
        ))}
      </ul>
    </nav>
  );
}

const RAIL_LEDE = "Every round is committed before it runs and opened after, so anyone can re-check the score.";

/* ------------------------------------------------------------------ empty (no index.json yet) */

function NoRoundsYet({ nowMs, fixture }: { nowMs: number; fixture: boolean }) {
  const strip: StripModel = { mode: "empty", roundId: null, tiles: DEFAULT_LABELS.map((label) => ({ label, state: "sealed" })) };
  return (
    <div className={CONTAINER}>
      <SiteHeader badge={fixture ? <FixtureBadge /> : undefined} />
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
                // nothing to copy yet: the /judge walkthrough is this screen's one primary action
                <a href="/judge" className={controlClass("primary")}>
                  Verify it yourself →
                </a>
              }
            />
          </div>
          <div className="flex flex-col gap-4 xl:col-span-5">
            <RoundClock clock={{ kind: "none" }} paused={false} />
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

type HeroProps = React.ComponentProps<typeof HeroNumber>;
type BoardProps = {
  sb: Scoreboard;
  /** Which rounds count as the current chain's (lib/scope.ts). */
  scope: ChainScope;
  nowMs: number;
  /** Rendered from a dev fixture: the header says so. */
  fixture: boolean;
  hero: HeroProps["hero"];
  fallbackFrom: number | null;
  fallbackNoPlants: boolean;
  cost: HeroProps["cost"];
  buyerList: HeroProps["buyerList"];
  /** The signed list's round when it isn't the latest revealed one. */
  signedRound: RevealedRound | null;
  /** The hero round's controls that aren't reference grade (B2). */
  offGrade: ReturnType<typeof offGradeControls>;
  knownTruth: React.ComponentProps<typeof KnownTruth>["kt"];
  heroRevealedAtMs: number | null;
};

function Board({ sb, scope, nowMs, fixture, hero, fallbackFrom, fallbackNoPlants, cost, buyerList, signedRound, offGrade, knownTruth, heroRevealedAtMs }: BoardProps) {
  const { index, latestRevealed, verdicts } = sb;
  const model = latestRevealed?.plan.model ?? verdicts?.payload.model ?? DEFAULT_MODEL;
  const clock = roundClock(sb, nowMs);
  const strip = stripModel(sb, clock);
  const paused = sb.status === "paused_credit";
  const nEndpoints = (clock.kind === "sealed" ? sb.inProgress?.labels?.length : latestRevealed?.labels.length) || 20;
  const rows = verdictRows(sb, signedRound);
  const flagged = rows.filter((v) => v.status === "flagged").length;
  const signedId = verdicts?.payload.round_id ?? null;
  // B1: an empty signed list is said plainly, never offered as the screen's primary action
  const emptyList = flagged === 0;
  const closest = emptyList ? closestCall(rows) : null;
  // if a sealed round never reveals, the client swaps to the latest revealed round (StripPanel)
  const fallbackStrip = clock.kind === "sealed" ? stripModel(sb, { kind: "no_reveal", roundId: clock.roundId }) : null;
  const newest = [...index.rounds].sort((a, b) => b.id - a.id)[0];
  const validator = verdicts?.validatorSs58 ?? latestRevealed?.validator_ss58 ?? null;

  return (
    <div className={CONTAINER}>
      <SiteHeader
        badge={
          sb.localChain || fixture ? (
            <>
              {fixture && <FixtureBadge />}
              {sb.localChain && <LocalChainBadge />}
            </>
          ) : undefined
        }
        meta={`netuid ${index.netuid}`}
        stale={{ updatedAt: index.updated_at, renderedAtMs: nowMs }}
      />
      {hero && (
        <RememberHero
          hero={{ roundId: hero.roundId, caught: hero.caught, nPlants: hero.nPlants, falseAccusationPct: hero.falseAccusationPct, fixture }}
        />
      )}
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
              <HeroNumber
                hero={hero}
                cost={cost}
                pooled={pooledHeadline(index, scope.current)}
                chain={scope.chain}
                history={pooledHeadline(index, new Set(scope.local))}
                unscored={localRounds(index, scope, false)}
                scored={new Set(localRounds(index, scope, true))}
                fallbackFrom={fallbackFrom}
                fallbackNoPlants={fallbackNoPlants}
                buyerList={buyerList}
                revealedAtMs={heroRevealedAtMs}
              />
            </div>
            {offGrade && <ControlNotice off={offGrade} where="home" className="mt-6 max-w-xl" />}
            <div className="mt-10 max-w-xl">
              <CopyField
                primary={!emptyList}
                label={emptyList ? "OpenRouter request · provider (empty list)" : "OpenRouter request · provider"}
                buttonLabel={
                  !emptyList
                    ? "Copy OpenRouter ignore list"
                    : signedId !== null
                      ? `Ignore list is empty: no real provider flagged in round ${signedId}`
                      : "Ignore list is empty: no signed list yet"
                }
                value={ignoreListSnippet(sb)}
                secondary={
                  <a href="/judge" className={controlClass(emptyList ? "primary" : "ghost", "w-full sm:w-auto")}>
                    Verify it yourself →
                  </a>
                }
              />
              <p data-testid="list-note" className="mt-3 text-meta text-fg-3">
                {!emptyList ? (
                  `Skips the ${flagged} flagged endpoint${flagged === 1 ? "" : "s"} (P(degraded) ≥ 0.6). Uncertain verdicts are never added.`
                ) : closest ? (
                  <>
                    <span className="text-fg-2">Closest call:</span>{" "}
                    <span className="font-mono text-fg-1">
                      {closest.slug} P = {formatP(closest.p, closest.status)}
                    </span>{" "}
                    ({closest.status}; lists add ≥ {FLAG_P}). Uncertain verdicts (0.3–0.6) are never added.
                  </>
                ) : (
                  "Nothing is flagged in the latest signed list, so the ignore list is empty. Uncertain verdicts (0.3–0.6) are never added."
                )}
              </p>
            </div>
          </div>

          <div className="flex min-w-0 flex-col xl:col-span-5">
            <StripPanel
              clock={clock}
              strip={strip}
              fallbackStrip={fallbackStrip}
              renderedAtMs={nowMs}
              startedAt={newest?.started_at}
              updatedAt={index.updated_at}
              paused={paused}
            />
          </div>
        </section>

        <Section
          id="verdicts"
          title="Real-provider verdicts"
          nav={<PageToc />}
          lede={
            <>
              P(degraded) for each real OpenRouter endpoint in round {verdicts?.payload.round_id ?? "—"}, from the
              validator&apos;s signed list. Expand a row for each miner&apos;s answer.
            </>
          }
        >
          <VerdictTable
            rows={rows}
            roundId={signedId}
            validatorSs58={verdicts?.validatorSs58 ?? null}
            fromNote={
              signedRound && latestRevealed
                ? latestRevealed.no_valid_verdicts
                  ? `From round ${signedRound.id}: round ${latestRevealed.id} opened no valid verdicts, so the signed list is still round ${signedRound.id}'s.`
                  : `From round ${signedRound.id}: the signed list shown is still round ${signedRound.id}'s, not round ${latestRevealed.id}'s.`
                : null
            }
          />
        </Section>

        <Section
          id="known-truth"
          title="Known-truth check"
          lede="An endpoint that honestly declares fp4 isn't serving the BF16 weights the model is listed with, so the network should flag it. Real rows only."
        >
          <KnownTruth kt={knownTruth} latestRoundId={latestRevealed?.id ?? null} chain={scope.chain} />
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
          <IncentivePreview shares={incentiveShares(index, scope.current)} />
        </Section>
      </main>
      <SiteFooter netuid={index.netuid} validatorSs58={validator} updatedAt={index.updated_at} nowMs={nowMs} />
    </div>
  );
}
