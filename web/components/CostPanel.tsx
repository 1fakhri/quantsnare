import { usd, usdCompact } from "@/lib/format";
import type { CostFigures } from "@/lib/round";
import { Panel } from "./Panel";

/** API $ this round, verdicts produced, $ per verdict (the scoreboard's formula), miners queried and scored. */
export function CostPanel({ cost, roundId }: { cost: CostFigures; roundId: number }) {
  const items: { label: string; value: string; note: string; mark?: string }[] = [
    { label: "API cost", value: usd(cost.usd), note: "OpenRouter, every probe this round" },
    {
      label: "Verdicts produced",
      value: String(cost.verdicts),
      note: `real-provider endpoints checked${cost.targetsUnavailable ? ` (${cost.targetsUnavailable} unavailable)` : ""}`,
    },
    { label: "Per verdict", value: cost.perVerdict === null ? "—" : usdCompact(cost.perVerdict), note: "cost ÷ verdicts", mark: "¹" },
    { label: "Miners queried", value: String(cost.queried), note: cost.unprobed ? `${cost.unprobed} not probed` : "sent the probes" },
    { label: "Miners scored", value: String(cost.scored), note: "round score above 0" },
  ];
  return (
    <Panel title="Round cost" aside={<span className="font-mono">round {roundId}</span>}>
      <dl className="grid grid-cols-2 gap-x-6 gap-y-6 sm:grid-cols-3 lg:grid-cols-5">
        {items.map((it) => (
          <div key={it.label} className="flex min-w-0 flex-col gap-1">
            <dt className="eyebrow">{it.label}</dt>
            <dd className="font-mono text-h3 font-medium tabular-nums tracking-tight text-fg-1">
              {it.value}
              {it.mark && (
                <span aria-hidden className="align-super text-label text-fg-3">
                  {it.mark}
                </span>
              )}
            </dd>
            <dd className="text-label text-fg-3">{it.note}</dd>
          </div>
        ))}
      </dl>
      {cost.spend && (
        <p data-testid="spend-summary" className="mt-6 border-t border-line pt-4 font-mono text-label leading-relaxed text-fg-2">
          {spendSummary(cost.spend, cost.unprobed)}
        </p>
      )}
      <p className="mt-6 border-t border-line pt-4 text-meta text-fg-3">
        <span aria-hidden>¹ </span>
        {usd(cost.usd)} audit cost ÷ {cost.verdicts} real-provider verdict{cost.verdicts === 1 ? "" : "s"}
        {cost.perVerdict !== null && <> = {usd(cost.perVerdict)}</>}: a verdict is one real endpoint checked, the same figure
        the scoreboard shows. Plants and controls are the overhead that makes each
        verdict checkable.
      </p>
    </Panel>
  );
}

/**
 * The validator's spend cap, from the round document (security review L-1): sets probed of the
 * total, the per-set and per-round caps, and the sets whose calls hit their cap. Honest and compact.
 */
function spendSummary(s: NonNullable<CostFigures["spend"]>, unprobed: number): string {
  const parts = [
    `Spend cap: ${s.sets_probed} of ${s.sets_total} probe set${s.sets_total === 1 ? "" : "s"} probed`,
    `${usd(s.per_set_cap)} per set`,
    `${usd(s.round_cap)} per round`,
    s.sets_refused_calls ? `${s.sets_refused_calls} set${s.sets_refused_calls === 1 ? "" : "s"} had calls refused at ${s.sets_refused_calls === 1 ? "its" : "their"} cap` : "no call refused",
  ];
  if (unprobed) parts.push(`${unprobed} miner${unprobed === 1 ? "" : "s"} not probed (not scored)`);
  return parts.join(" · ");
}
