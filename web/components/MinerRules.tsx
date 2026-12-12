import type { sybilRule } from "@/lib/miners";

type Rule = ReturnType<typeof sybilRule>;

/**
 * "How a miner earns": why copying, always-clean and Sybils don't pay (subnet scoring). Static apart
 * from the Sybil line, which shows the split as numbers from the newest round when there is one
 * (UI gate 1, M6), so it renders on the error page too.
 */
export function MinerRules({ sybil, className }: { sybil: Rule; className?: string }) {
  const rules: { term: string; body: React.ReactNode }[] = [
    {
      term: "Scored on known truth",
      body: "Only planted faults and known-clean controls count. Plants are new each round and stay secret until the reveal, so last round’s public verdicts are no answer key.",
    },
    { term: "False accusations cost 3×", body: "Flagging a clean control weighs three times a missed plant, so “flag everything” loses." },
    {
      term: "Beat the coin flip",
      body: "The score is Brier skill over P = 0.5 for every endpoint: always-clean and other zero-effort answers earn 0.",
    },
    {
      term: "Identical answers split one score",
      body: sybil ? (
        <span data-testid="sybil-rule">
          <span className="font-mono text-fg-1">
            {sybil.n} hotkeys × {sybil.each} = {sybil.total}
          </span>
          : the same as one hotkey sending that answer (round {sybil.roundId}). Splitting one answer across hotkeys
          gains nothing.
        </span>
      ) : (
        "Hotkeys sending the same sealed vector share a single score, so splitting one answer across hotkeys gains nothing."
      ),
    },
  ];
  return (
    <aside aria-labelledby="rules" className={className ?? "min-w-0 rounded-panel border border-line bg-surface-1"}>
      <h2 id="rules" className="eyebrow border-b border-line px-5 py-3">
        How a miner earns
      </h2>
      <dl className="flex flex-col divide-y divide-line">
        {rules.map((r) => (
          <div key={r.term} className="px-5 py-3.5">
            <dt className="text-meta font-medium text-fg-1">{r.term}</dt>
            <dd className="mt-1 text-meta text-fg-2">{r.body}</dd>
          </div>
        ))}
      </dl>
    </aside>
  );
}
