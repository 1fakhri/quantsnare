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
    { label: "Miners queried", value: String(cost.queried), note: "sent the probes" },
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
