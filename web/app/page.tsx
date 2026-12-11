import { Chip } from "@/components/Chip";
import { CopyField } from "@/components/CopyField";
import { EmptyState } from "@/components/EmptyState";
import { ErrorBanner } from "@/components/ErrorBanner";
import { LiveDot } from "@/components/LiveDot";
import { Panel } from "@/components/Panel";
import { LocalChainBadge, SiteHeader } from "@/components/SiteHeader";
import { getScoreboard } from "@/lib/data";
import type { IndexEntry, Scoreboard, SealedEntry } from "@/lib/schema";
import { ignoreListSnippet } from "@/lib/status";

/*
 * Foundation page (Task 11): the tokens, primitives and data layer rendering the live Blob
 * documents. Task 12 replaces it with the full scoreboard (endpoint strip, rail, chart).
 */

const pct = (n: number) => `${Number.isInteger(n) ? n.toFixed(0) : n.toFixed(1)}%`;
const usd = (n: number) => `$${n < 0.01 ? n.toFixed(4) : n.toFixed(2)}`;
const utc = (iso: string) => `${iso.slice(0, 10)} ${iso.slice(11, 16)} UTC`;
const shortKey = (ss58: string) => `${ss58.slice(0, 6)}…${ss58.slice(-4)}`;

const ENTRY_LABEL: Record<IndexEntry["status"], string> = {
  sealed: "Verdicts sealed",
  revealed: "Revealed",
  paused_credit: "Paused",
  failed: "Round failed",
};

export default async function Home() {
  const sb = await getScoreboard();
  return (
    <div className="mx-auto max-w-[1240px] px-6 md:px-10">
      <SiteHeader
        badge={sb?.localChain ? <LocalChainBadge /> : undefined}
        meta={sb ? `netuid ${sb.index.netuid}` : undefined}
      />
      <main>{sb ? <Board sb={sb} /> : <NoRoundsYet />}</main>
    </div>
  );
}

function Headline() {
  return (
    <h1 className="mt-4 max-w-[20ch] text-h1 font-semibold tracking-tight text-balance text-fg-1">
      Which endpoints are really serving Qwen3.8-27B?
    </h1>
  );
}

function NoRoundsYet() {
  return (
    <section className="grid gap-12 py-16 md:py-24 lg:grid-cols-12 lg:gap-10">
      <div className="lg:col-span-7">
        <p className="eyebrow">qwen/qwen3.8-27b · 20 endpoints per round</p>
        <Headline />
      </div>
      <EmptyState
        className="lg:col-span-5"
        title="No verdicts yet"
        body="The first reveal lands after round 1. Each round plants known faults among 20 anonymized endpoints, seals every miner's verdicts, then reveals the plan so anyone can check the score."
      />
    </section>
  );
}

function Board({ sb }: { sb: Scoreboard }) {
  const { index, latestRevealed, headline, verdicts } = sb;
  const model = latestRevealed?.plan.model ?? verdicts?.payload.model ?? "qwen/qwen3.8-27b";
  const nEndpoints = sb.inProgress?.labels?.length ?? latestRevealed?.labels.length ?? 20;
  const rounds = [...index.rounds].sort((a, b) => b.id - a.id);
  const newest = rounds[0];
  const headlineRound = rounds.find((r) => r.status === "revealed" && r.headline)?.id;
  const rows = [...(verdicts?.payload.verdicts ?? [])].sort((a, b) => b.p - a.p);
  // the signed status is authoritative (p is rounded after classification)
  const flagged = rows.filter((v) => v.status === "flagged").length;
  const running = sb.status !== "paused_credit";

  return (
    <>
      {sb.status === "paused_credit" && (
        <ErrorBanner
          tone="notice"
          className="mt-6"
          title="Rounds are paused: the audit credit ran out."
          detail={`The verdicts below are from round ${latestRevealed?.id ?? "—"} and stay valid. New rounds start once credit is topped up.`}
        />
      )}

      <section className="grid gap-12 py-16 md:py-24 lg:grid-cols-12 lg:gap-10">
        <div className="flex flex-col lg:col-span-7">
          <p className="eyebrow">
            {model} · {nEndpoints} endpoints · {sb.localChain ? "local chain" : index.network} · netuid{" "}
            {index.netuid}
          </p>
          <Headline />

          <div className="mt-10">
            {headline ? (
              <>
                <p className="flex items-baseline gap-3 font-mono text-hero font-medium tracking-tight tabular-nums text-fg-1">
                  {pct(headline.caught_pct)}
                  <span className="font-sans text-h3 font-medium tracking-normal text-fg-2">caught</span>
                </p>
                <p className="mt-4 max-w-[56ch] text-pretty text-lead text-fg-2">
                  of {headline.n_plants} planted faults, at{" "}
                  <span className="font-mono tabular-nums text-fg-1">{pct(headline.false_accusation_pct)}</span>{" "}
                  false accusations on {headline.n_controls} honest controls
                  {latestRevealed && (
                    <>
                      {" "}
                      · <span className="font-mono tabular-nums">{usd(latestRevealed.cost_usd)}</span> audit cost
                    </>
                  )}
                </p>
              </>
            ) : (
              <>
                <p className="font-mono text-hero font-medium text-fg-3">
                  <span aria-hidden>—</span>
                  <span className="sr-only">No headline yet</span>
                </p>
                <p className="mt-4 text-lead text-fg-2">No round has produced valid verdicts yet.</p>
              </>
            )}
            {sb.noValidVerdicts && latestRevealed && (
              <p className="mt-3 text-meta text-fg-3">
                Round {latestRevealed.id} opened no verdicts
                {headline && headlineRound !== undefined ? `; this headline is from round ${headlineRound}.` : "."}
              </p>
            )}
          </div>

          <div className="mt-10 max-w-xl">
            <CopyField
              primary
              label="OpenRouter request · provider"
              buttonLabel="Copy OpenRouter ignore list"
              value={ignoreListSnippet(sb)}
            />
            <p className="mt-3 text-meta text-fg-3">
              {flagged === 0
                ? "Nothing is flagged in the latest signed list, so the ignore list is empty. Uncertain verdicts (0.3–0.6) are never added."
                : `Skips the ${flagged} flagged endpoint${flagged === 1 ? "" : "s"} (P(degraded) ≥ 0.6). Uncertain verdicts are never added.`}
            </p>
          </div>
        </div>

        <div className="flex flex-col gap-6 lg:col-span-5">
          {newest && (
            <p
              aria-live="polite"
              className="inline-flex h-8 w-fit items-center gap-2 rounded-pill border border-line bg-surface-1 px-3 font-mono text-label text-fg-2"
            >
              <LiveDot live={running && newest.status === "sealed"} />
              Round {newest.id} · {ENTRY_LABEL[newest.status].toLowerCase()}
              {!running && " · paused"}
            </p>
          )}

          {sb.inProgress && <InProgress round={sb.inProgress} />}

          <Panel title="Real-provider verdicts" aside={verdicts ? `round ${verdicts.payload.round_id} · signed` : undefined} flush>
            {rows.length ? (
              <table className="w-full text-meta">
                <caption className="sr-only">
                  P(degraded) per real provider endpoint from the validator&apos;s signed list
                </caption>
                <thead>
                  <tr className="border-b border-line">
                    <th scope="col" className="eyebrow px-5 py-2.5 text-left font-normal">
                      Provider endpoint
                    </th>
                    <th scope="col" className="eyebrow px-5 py-2.5 text-right font-normal">
                      P(degraded)
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {rows.map((v) => (
                    <tr key={v.provider_slug} className="border-b border-line last:border-0 hover:bg-surface-2">
                      <td className="px-5 py-3 font-mono text-fg-1">{v.provider_slug}</td>
                      <td className="px-5 py-3 text-right">
                        <Chip status={v.status} p={v.p} />
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            ) : (
              <p className="p-5 text-meta text-fg-2">
                {verdicts ? "The latest signed list has no real-provider verdicts." : "No signed verdict list is published yet."}
              </p>
            )}
          </Panel>

          <Panel title="Recent rounds" flush>
            <ol>
              {rounds.slice(0, 6).map((r) => (
                <li key={r.id} className="flex items-center justify-between gap-4 border-b border-line px-5 py-3 last:border-0">
                  <span className="flex items-center gap-3">
                    <span className="font-mono text-meta tabular-nums text-fg-1">Round {r.id}</span>
                    {r.status === "sealed" ? <Chip status="sealed" /> : <span className="text-meta text-fg-2">{ENTRY_LABEL[r.status]}</span>}
                  </span>
                  <span className="font-mono text-meta tabular-nums text-fg-2">
                    {r.status !== "revealed"
                      ? utc(r.started_at)
                      : r.headline
                        ? `${pct(r.headline.caught_pct)} caught`
                        : "no valid verdicts"}
                  </span>
                </li>
              ))}
            </ol>
          </Panel>
        </div>
      </section>

      <footer className="flex flex-wrap gap-x-8 gap-y-2 border-t border-line py-8 font-mono text-label text-fg-3">
        <span>netuid {index.netuid}</span>
        {(latestRevealed?.validator_ss58 ?? verdicts?.validatorSs58) && (
          <span title={latestRevealed?.validator_ss58 ?? verdicts?.validatorSs58}>
            validator {shortKey(latestRevealed?.validator_ss58 ?? verdicts!.validatorSs58)}
          </span>
        )}
        <span>data updated {utc(index.updated_at)}</span>
        <span>built with Claude Code</span>
      </footer>
    </>
  );
}

/** Minimal in-progress state from the round's sealed index entry. Task 12 designs it properly. */
function InProgress({ round }: { round: SealedEntry }) {
  const block = round.plan_commit_block;
  const drand = round.reveal_drand_round;
  const sealedCount = Object.keys(round.sealed_sha256 ?? {}).length;
  return (
    <Panel title="Round in progress" aside={<Chip status="sealed" />}>
      <p className="text-body text-fg-1">
        Round <span className="font-mono tabular-nums">{round.id}</span> sealed: plan hash committed
        {block != null ? (
          <>
            {" "}at block <span className="font-mono tabular-nums">{block}</span>
          </>
        ) : null}
        {drand != null ? (
          <>
            , reveals at drand round <span className="font-mono tabular-nums">{drand}</span>
          </>
        ) : null}
        .
      </p>
      {round.plan_hash && (
        <p className="mt-3 truncate font-mono text-label text-fg-3" title={round.plan_hash}>
          plan sha256 {round.plan_hash}
        </p>
      )}
      <p className="mt-1 text-meta text-fg-2">
        {sealedCount} miner verdict set{sealedCount === 1 ? "" : "s"} sealed · providers and roles stay hidden until
        the reveal
      </p>
    </Panel>
  );
}
