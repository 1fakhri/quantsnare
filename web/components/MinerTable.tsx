import { cn } from "@/lib/cn";
import { pct, shortKey } from "@/lib/format";
import type { MinerStat, SeriesKind } from "@/lib/miners";
import { CopyInline } from "./CopyInline";
import { EmptyState } from "./EmptyState";
import { KindDot } from "./KindDot";

/** One hotkey's kind (the chart's Sybil series sums five of these). */
const KIND: Record<SeriesKind, string> = {
  reference: "Reference detector",
  always_clean: "Always-clean",
  copier: "Copier",
  sybil: "Sybil",
  lookup: "Fingerprint lookup",
  external: "External",
};

const TH = "eyebrow px-4 py-3 font-normal whitespace-nowrap md:first:pl-5 md:last:pr-5";
/* Below md every row is a stacked card: cells become label/value lines. */
const TD =
  "px-4 py-1.5 align-middle md:first:pl-5 md:last:pr-5 max-md:flex max-md:items-center max-md:justify-between max-md:gap-4 max-md:px-0 max-md:py-1";
const CellLabel = ({ children }: { children: React.ReactNode }) => <span className="eyebrow md:hidden">{children}</span>;

const num = (v: number | null) => (v === null ? "—" : v.toFixed(3));
const share = (v: number | null) => (v === null ? "—" : pct(v * 100));

/**
 * Each hotkey over the lookback (the newest revealed rounds). Plant accuracy and false accusations
 * use the subnet's flag threshold (P >= 0.6); a missing P is not flagged. EMA comes from
 * the hotkey's newest round; its weight from the newest round that set weights (a rate-limited round
 * publishes all zeros while the chain keeps the earlier weights). Both read "—" when unknown.
 */
export function MinerTable({ stats, rounds }: { stats: MinerStat[]; rounds: number }) {
  if (!stats.length) {
    return (
      <EmptyState
        title="No revealed rounds yet"
        body="Per-miner results publish with each reveal: every hotkey's answers, its round score, EMA and weight."
      />
    );
  }
  // the round most rows' weight comes from: named once, in the header
  const setRound = stats.reduce<number | null>((r, m) => (m.weightRound !== null && (r === null || m.weightRound > r) ? m.weightRound : r), null);
  return (
    <div className="overflow-hidden rounded-panel border border-line bg-surface-1">
      <table role="table" className="w-full border-collapse text-meta max-md:block">
        <caption className="border-b border-line px-5 py-3 text-left max-md:block">
          <span className="eyebrow">
            Per-miner results · over {rounds} round{rounds === 1 ? "" : "s"}
          </span>
        </caption>
        <thead role="rowgroup" className="border-b border-line max-md:sr-only">
          <tr role="row">
            <th scope="col" role="columnheader" className={cn(TH, "text-left")}>
              Hotkey
            </th>
            <th scope="col" role="columnheader" className={cn(TH, "text-right")}>
              UID
            </th>
            <th scope="col" role="columnheader" className={cn(TH, "text-left")}>
              Kind
            </th>
            <th scope="col" role="columnheader" className={cn(TH, "text-right")}>
              Mean score
            </th>
            <th scope="col" role="columnheader" className={cn(TH, "text-right")}>
              Last score
            </th>
            <th scope="col" role="columnheader" className={cn(TH, "text-right")}>
              EMA
            </th>
            <th scope="col" role="columnheader" className={cn(TH, "text-right")} title="From the newest round in the window that set weights">
              Last weight set
              {setRound !== null && <span className="block normal-case tracking-normal text-fg-3">round {setRound}</span>}
            </th>
            <th scope="col" role="columnheader" className={cn(TH, "text-right")} title="Share of available plants flagged (P ≥ 0.6)">
              Plant accuracy
            </th>
            <th scope="col" role="columnheader" className={cn(TH, "text-right")} title="Share of available known-clean controls flagged (P ≥ 0.6)">
              False accusations
            </th>
          </tr>
        </thead>
        <tbody role="rowgroup" className="max-md:block">
          {stats.map((m) => (
            <tr
              role="row"
              key={m.hotkey}
              className="border-b border-line transition-colors duration-150 last:border-0 hover:bg-surface-2 max-md:block max-md:px-5 max-md:py-3"
            >
              <th scope="row" role="rowheader" className={cn(TD, "text-left font-normal")}>
                <CellLabel>Hotkey</CellLabel>
                <CopyInline value={m.hotkey} display={shortKey(m.hotkey)} label="miner hotkey" />
              </th>
              <td role="cell" className={cn(TD, "text-right font-mono tabular-nums text-fg-2")}>
                <CellLabel>UID</CellLabel>
                {m.uid}
              </td>
              <td role="cell" className={cn(TD, "text-left")}>
                <CellLabel>Kind</CellLabel>
                <span className="inline-flex items-center gap-2 whitespace-nowrap text-fg-1">
                  <KindDot kind={m.kind} />
                  {KIND[m.kind]}
                </span>
              </td>
              <td role="cell" data-mean className={cn(TD, "text-right font-mono tabular-nums text-fg-1")}>
                <CellLabel>Mean score</CellLabel>
                <span>
                  {m.rounds < rounds && (
                    <span className="mr-2 text-fg-3" title={`Mean over ${m.rounds} of ${rounds} rounds`}>
                      {m.rounds}/{rounds}
                    </span>
                  )}
                  {num(m.meanScore)}
                </span>
              </td>
              <td role="cell" className={cn(TD, "text-right font-mono tabular-nums text-fg-2")}>
                <CellLabel>Last score</CellLabel>
                {num(m.lastScore)}
              </td>
              <td role="cell" className={cn(TD, "text-right font-mono tabular-nums text-fg-2")}>
                <CellLabel>EMA</CellLabel>
                {num(m.ema)}
              </td>
              <td
                role="cell"
                data-weight
                title={m.weightRound === null ? "Weights not set in these rounds" : `Weights set in round ${m.weightRound}`}
                className={cn(TD, "text-right font-mono tabular-nums text-fg-1")}
              >
                <CellLabel>Last weight set{setRound !== null && ` · round ${setRound}`}</CellLabel>
                <span>
                  {share(m.weight)}
                  {m.weightRound !== null && m.weightRound !== setRound && (
                    <span className="text-fg-3"> · round {m.weightRound}</span>
                  )}
                </span>
              </td>
              <td role="cell" className={cn(TD, "text-right font-mono tabular-nums text-fg-2")}>
                <CellLabel>Plant accuracy</CellLabel>
                {share(m.plantAccuracy)}
              </td>
              <td role="cell" className={cn(TD, "text-right font-mono tabular-nums text-fg-2")}>
                <CellLabel>False accusations</CellLabel>
                {share(m.falseAccusationRate)}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
