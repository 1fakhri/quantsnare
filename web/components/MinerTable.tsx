"use client";

import { CaretDown } from "@phosphor-icons/react/dist/ssr";
import { Fragment, useState, type ReactNode } from "react";
import { cn } from "@/lib/cn";
import { shortKey } from "@/lib/format";
import { incentivePct, lastWeightSetRound, minerRows, type MinerStat, type SybilSum } from "@/lib/miners";
import { chainAdjective, roundsPhrase } from "@/lib/scope";
import { KIND_LABEL } from "@/lib/status";
import { CopyInline } from "./CopyInline";
import { EmptyState } from "./EmptyState";
import { KindDot } from "./KindDot";

/** One hotkey's kind: the same names as the chart legend (a single Sybil hotkey is "Sybil"). */
const kindName = (kind: string) => (kind === "sybil" ? "Sybil" : (KIND_LABEL[kind] ?? KIND_LABEL.external));
const SYBIL_GROUP = "Sybil ×5";

const TH = "eyebrow px-4 py-3 font-normal whitespace-nowrap first:pl-5 last:pr-5";
const TD = "px-4 py-1.5 align-middle first:pl-5 last:pr-5";

const num = (v: number | null) => (v === null ? "—" : v.toFixed(3));
/** One precision for every percentage in the panel (UI gate 1, M10). */
const share = (v: number | null) => (v === null ? "—" : `${(v * 100).toFixed(1)}%`);
const weightText = (v: number | null) => (v === null ? "—" : incentivePct(v));
const NOT_PROBED = "(its probe set wasn't picked under the spend cap)";

/** "9/10" before a mean over fewer rounds than the window, with why in its title. */
function RoundsNote({ m, window }: { m: MinerStat; window: number }) {
  if (m.rounds >= window) return null;
  const why = m.unprobed ? ` (${m.unprobed} not probed)` : "";
  return (
    <span className="mr-2 text-fg-3" title={`Mean over ${m.rounds} of ${window} rounds${why}`}>
      {m.rounds}/{window}
    </span>
  );
}

const lastTitle = (m: MinerStat) => (m.lastScore === null ? `Not probed in round ${m.lastRound} ${NOT_PROBED}` : undefined);
const meanTitle = (m: MinerStat) => (m.meanScore === null ? `Not probed in these rounds ${NOT_PROBED}` : undefined);
const weightTitle = (m: Pick<MinerStat, "weightRound">) =>
  m.weightRound === null ? "Weights not set in these rounds" : `Weights set in round ${m.weightRound}`;

/**
 * Each hotkey over the lookback (the newest revealed rounds). Plant accuracy and false accusations
 * use the subnet's flag threshold (P >= 0.6); a missing P is not flagged; a round that didn't probe
 * the miner counts nowhere. EMA comes from the hotkey's newest round; its weight from the newest
 * round that set weights (a rate-limited round publishes all zeros while the chain keeps the earlier
 * weights). Both read "—" when unknown.
 *
 * Two or more Sybil hotkeys fold into one expandable row (UI gate 1, M6): five copies split one
 * answer's score, so the summed row is what that one answer earns. Below md the table gives way
 * to compact cards (M17): hotkey + kind, three metrics, a "More" disclosure, one Sybil card.
 */
export function MinerTable({ stats, rounds, chain }: { stats: MinerStat[]; rounds: number; chain: string }) {
  const [open, setOpen] = useState(false);
  if (!stats.length) {
    return (
      <EmptyState
        title={chain ? `No ${chainAdjective(chain)} rounds revealed yet` : "No revealed rounds yet"}
        body="Per-miner results publish with each reveal: every hotkey's answers, its round score, EMA and weight."
      />
    );
  }
  const rows = minerRows(stats);
  // the round most rows' weight comes from: named once, in the header
  const setRound = lastWeightSetRound(stats);
  const caption = `Per-miner results · over ${roundsPhrase(rounds, chain)}`;

  return (
    <div className="overflow-hidden rounded-panel border border-line bg-surface-1">
      <p aria-hidden className="eyebrow border-b border-line px-5 py-3 md:hidden">
        {caption}
      </p>

      {/* md and up: the table */}
      <table className="w-full border-collapse text-meta max-md:hidden">
        <caption className="border-b border-line px-5 py-3 text-left">
          <span className="eyebrow">{caption}</span>
        </caption>
        <thead className="border-b border-line">
          <tr>
            <th scope="col" className={cn(TH, "text-left")}>
              Hotkey
            </th>
            <th scope="col" className={cn(TH, "text-right")}>
              UID
            </th>
            <th scope="col" className={cn(TH, "text-left")}>
              Kind
            </th>
            <th scope="col" className={cn(TH, "text-right")}>
              Mean score
            </th>
            <th scope="col" className={cn(TH, "text-right")}>
              Last score
            </th>
            <th scope="col" className={cn(TH, "text-right")}>
              EMA
            </th>
            <th scope="col" className={cn(TH, "text-right")} title="From the newest round in the window that set weights">
              Last weight set
              {setRound !== null && <span className="block normal-case tracking-normal text-fg-3">round {setRound}</span>}
            </th>
            <th scope="col" className={cn(TH, "text-right")} title="Share of available plants flagged (P ≥ 0.6)">
              Plant accuracy
            </th>
            <th scope="col" className={cn(TH, "text-right")} title="Share of available known-clean controls flagged (P ≥ 0.6)">
              False accusations
            </th>
          </tr>
        </thead>
        <tbody>
          {rows.map((r) =>
            r.type === "miner" ? (
              <MinerRow key={r.stat.hotkey} m={r.stat} window={rounds} setRound={setRound} />
            ) : (
              <Fragment key="sybils">
                <tr className="border-b border-line transition-colors duration-150 hover:bg-surface-2">
                  <th scope="row" className={cn(TD, "text-left font-normal")}>
                    <button
                      type="button"
                      aria-expanded={open}
                      onClick={() => setOpen((o) => !o)}
                      className="-mx-2 inline-flex min-h-9 cursor-pointer items-center gap-2 rounded-control px-2 text-fg-1 hover:bg-surface-2"
                    >
                      <CaretDown aria-hidden weight="regular" className={cn("size-3.5 transition-transform duration-150", !open && "-rotate-90")} />
                      <span className="font-mono">{r.members.length} hotkeys</span>
                      <span className="sr-only">: {SYBIL_GROUP}, show each hotkey</span>
                    </button>
                  </th>
                  <td className={cn(TD, "text-right font-mono tabular-nums text-fg-3")}>
                    {r.members[0].uid}–{r.members[r.members.length - 1].uid}
                  </td>
                  <td className={cn(TD, "text-left")}>
                    <span className="inline-flex items-center gap-2 whitespace-nowrap text-fg-1">
                      <KindDot kind="sybil" />
                      {SYBIL_GROUP}
                      <span className="text-fg-3">summed</span>
                    </span>
                  </td>
                  <SumCells sum={r.sum} setRound={setRound} members={r.members} />
                </tr>
                {open && r.members.map((m) => <MinerRow key={m.hotkey} m={m} window={rounds} setRound={setRound} nested />)}
              </Fragment>
            ),
          )}
        </tbody>
      </table>

      {/* below md: compact cards */}
      <ul aria-label={caption} className="flex flex-col divide-y divide-line md:hidden">
        {rows.map((r) =>
          r.type === "miner" ? (
            <MinerCard key={r.stat.hotkey} m={r.stat} window={rounds} setRound={setRound} />
          ) : (
            <SybilCard key="sybils" members={r.members} sum={r.sum} window={rounds} setRound={setRound} />
          ),
        )}
      </ul>
    </div>
  );
}

function MinerRow({ m, window, setRound, nested = false }: { m: MinerStat; window: number; setRound: number | null; nested?: boolean }) {
  return (
    <tr className={cn("border-b border-line transition-colors duration-150 last:border-0 hover:bg-surface-2", nested && "bg-bg/40")}>
      <th scope="row" className={cn(TD, "text-left font-normal", nested && "pl-10!")}>
        <CopyInline value={m.hotkey} display={shortKey(m.hotkey)} label="miner hotkey" />
      </th>
      <td className={cn(TD, "text-right font-mono tabular-nums text-fg-2")}>{m.uid}</td>
      <td className={cn(TD, "text-left")}>
        <span className="inline-flex items-center gap-2 whitespace-nowrap text-fg-1">
          <KindDot kind={m.kind} />
          {kindName(m.kind)}
        </span>
      </td>
      <td data-mean className={cn(TD, "text-right font-mono tabular-nums text-fg-1")} title={meanTitle(m)}>
        <span>
          <RoundsNote m={m} window={window} />
          {num(m.meanScore)}
        </span>
      </td>
      <td data-last className={cn(TD, "text-right font-mono tabular-nums text-fg-2")} title={lastTitle(m)}>
        {num(m.lastScore)}
      </td>
      <td className={cn(TD, "text-right font-mono tabular-nums text-fg-2")}>{num(m.ema)}</td>
      <td data-weight title={weightTitle(m)} className={cn(TD, "text-right font-mono tabular-nums text-fg-1")}>
        {weightText(m.weight)}
        {m.weightRound !== null && m.weightRound !== setRound && <span className="text-fg-3"> · round {m.weightRound}</span>}
      </td>
      <td className={cn(TD, "text-right font-mono tabular-nums text-fg-2")}>{share(m.plantAccuracy)}</td>
      <td className={cn(TD, "text-right font-mono tabular-nums text-fg-2")}>{share(m.falseAccusationRate)}</td>
    </tr>
  );
}

function SumCells({ sum, setRound, members }: { sum: SybilSum; setRound: number | null; members: MinerStat[] }) {
  const weightRound = members[0].weightRound;
  return (
    <>
      <td data-mean className={cn(TD, "text-right font-mono tabular-nums text-fg-1")} title="Sum of the hotkeys' mean scores: one answer's score">
        {num(sum.meanScore)}
      </td>
      <td data-last className={cn(TD, "text-right font-mono tabular-nums text-fg-2")}>
        {num(sum.lastScore)}
      </td>
      <td className={cn(TD, "text-right font-mono tabular-nums text-fg-2")}>{num(sum.ema)}</td>
      <td data-weight title={weightTitle({ weightRound })} className={cn(TD, "text-right font-mono tabular-nums text-fg-1")}>
        {weightText(sum.weight)}
        {weightRound !== null && weightRound !== setRound && <span className="text-fg-3"> · round {weightRound}</span>}
      </td>
      <td className={cn(TD, "text-right font-mono tabular-nums text-fg-2")}>{share(sum.plantAccuracy)}</td>
      <td className={cn(TD, "text-right font-mono tabular-nums text-fg-2")}>{share(sum.falseAccusationRate)}</td>
    </>
  );
}

/* ------------------------------------------------------------------ cards (below md) */

function Metric({ id, label, children, title }: { id: string; label: string; children: ReactNode; title?: string }) {
  return (
    <div data-metric={id} className="flex min-w-0 flex-col gap-0.5" title={title}>
      <dt className="eyebrow">{label}</dt>
      <dd className="font-mono text-body tabular-nums text-fg-1">{children}</dd>
    </div>
  );
}

function MoreLine({ label, children, title }: { label: string; children: ReactNode; title?: string }) {
  return (
    <div className="flex items-center justify-between gap-4 py-1" title={title}>
      <dt className="eyebrow">{label}</dt>
      <dd className="font-mono tabular-nums text-fg-2">{children}</dd>
    </div>
  );
}

function More({ children }: { children: ReactNode }) {
  return (
    <details className="group mt-2">
      <summary className="-mx-2 inline-flex min-h-11 cursor-pointer list-none items-center gap-1.5 rounded-control px-2 text-meta text-fg-2 hover:bg-surface-2 hover:text-fg-1 [&::-webkit-details-marker]:hidden">
        <CaretDown aria-hidden weight="regular" className="size-3.5 -rotate-90 transition-transform duration-150 group-open:rotate-0" />
        More
      </summary>
      <dl className="mt-1 border-t border-line pt-1">{children}</dl>
    </details>
  );
}

function MinerCard({ m, window, setRound }: { m: MinerStat; window: number; setRound: number | null }) {
  return (
    <li className="px-5 py-4">
      <div className="flex items-center justify-between gap-3">
        <CopyInline value={m.hotkey} display={shortKey(m.hotkey)} label="miner hotkey" />
        <span className="inline-flex items-center gap-2 text-meta text-fg-1">
          <KindDot kind={m.kind} />
          {kindName(m.kind)}
        </span>
      </div>
      <dl className="mt-3 grid grid-cols-3 gap-3">
        <Metric id="mean" label="Mean score" title={meanTitle(m)}>
          <RoundsNote m={m} window={window} />
          {num(m.meanScore)}
        </Metric>
        <Metric id="plants" label="Plants">
          {share(m.plantAccuracy)}
        </Metric>
        <Metric id="false" label="False acc.">
          {share(m.falseAccusationRate)}
        </Metric>
      </dl>
      <More>
        <MoreLine label="UID">{m.uid}</MoreLine>
        <MoreLine label="Last score" title={lastTitle(m)}>
          {num(m.lastScore)}
          {m.lastScore === null && <span className="text-fg-3"> not probed</span>}
        </MoreLine>
        <MoreLine label="EMA">{num(m.ema)}</MoreLine>
        <MoreLine label={`Last weight set${setRound !== null ? ` · round ${setRound}` : ""}`} title={weightTitle(m)}>
          {weightText(m.weight)}
          {m.weightRound !== null && m.weightRound !== setRound && <span className="text-fg-3"> · round {m.weightRound}</span>}
        </MoreLine>
      </More>
    </li>
  );
}

function SybilCard({ members, sum, window, setRound }: { members: MinerStat[]; sum: SybilSum; window: number; setRound: number | null }) {
  return (
    <li className="px-5 py-4">
      <div className="flex items-center justify-between gap-3">
        <span className="font-mono text-meta text-fg-2">{members.length} hotkeys</span>
        <span className="inline-flex items-center gap-2 text-meta text-fg-1">
          <KindDot kind="sybil" />
          {SYBIL_GROUP} <span className="text-fg-3">summed</span>
        </span>
      </div>
      <dl className="mt-3 grid grid-cols-3 gap-3">
        <Metric id="mean" label="Mean score" title="Sum of the hotkeys' mean scores: one answer's score">
          {num(sum.meanScore)}
        </Metric>
        <Metric id="plants" label="Plants">
          {share(sum.plantAccuracy)}
        </Metric>
        <Metric id="false" label="False acc.">
          {share(sum.falseAccusationRate)}
        </Metric>
      </dl>
      <More>
        <MoreLine label="Last score">{num(sum.lastScore)}</MoreLine>
        <MoreLine label="EMA">{num(sum.ema)}</MoreLine>
        <MoreLine label={`Last weight set${setRound !== null ? ` · round ${setRound}` : ""}`}>{weightText(sum.weight)}</MoreLine>
        {members.map((m) => (
          <MoreLine key={m.hotkey} label={`uid ${m.uid}`}>
            <span title={m.hotkey}>{shortKey(m.hotkey)}</span> · {num(m.meanScore)}
            {m.rounds < window && <span className="text-fg-3"> ({m.rounds}/{window})</span>}
          </MoreLine>
        ))}
      </More>
    </li>
  );
}
