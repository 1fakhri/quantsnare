import type { RailValues } from "@/lib/board";
import { cn } from "@/lib/cn";
import { shortHash } from "@/lib/format";

type Step = { title: string; line: string; value: string | null; title2?: string };

function steps(v: RailValues | null): Step[] {
  return [
    {
      title: "Commit plan",
      line: "The validator hashes the round plan, planted faults included, and commits the hash on-chain before any probe.",
      value: v?.planHash ? `${shortHash(v.planHash)}${v.commitBlock != null ? ` · block ${v.commitBlock}` : ""}` : null,
      title2: v?.planHash ?? undefined,
    },
    {
      title: "Probe",
      line: "20 anonymized endpoints get the same probes: 5 real targets, 5 known-clean controls, 10 secretly mutated plants.",
      value: v?.answered ? `${v.answered.n} of ${v.answered.of} answered` : null,
    },
    {
      title: "Seal verdicts",
      line: "Miners return P(degraded) per endpoint, timelock-sealed to a future drand round, so nobody can copy.",
      value: v?.sealedMiners != null ? `${v.sealedMiners} miners sealed` : null,
    },
    {
      title: "Reveal & score",
      line: "drand opens the seals and the plan is published; plants and controls score every miner.",
      value: v?.revealDrandRound != null ? `drand round ${v.revealDrandRound}` : null,
    },
    {
      title: "Weights",
      line: "Scores become on-chain weights, so incentive follows detection accuracy.",
      value: v ? { set: "weights set", none: "no weights (no scoring miners)", pending: "after the reveal" }[v.weights] : null,
    },
  ];
}

/** Five steps in a horizontal rail (zig-zag on mobile), each with its live value from the round. */
export function HowItWorks({ values }: { values: RailValues | null }) {
  return (
    <ol className="relative grid gap-4 md:grid-cols-5 md:gap-6">
      {/* the rail */}
      <span aria-hidden className="absolute top-[15px] right-0 left-0 hidden h-px bg-line md:block" />
      {steps(values).map((s, i) => (
        <li
          key={s.title}
          className={cn(
            "relative flex flex-col gap-2 max-md:w-[88%] max-md:rounded-panel max-md:border max-md:border-line max-md:bg-surface-1 max-md:p-4",
            i % 2 === 1 && "max-md:ml-auto",
          )}
        >
          <span className="relative z-10 inline-flex size-8 items-center justify-center rounded-pill border border-line-strong bg-bg font-mono text-label text-fg-1 max-md:bg-surface-1">
            {String(i + 1).padStart(2, "0")}
          </span>
          <h3 className="mt-2 text-body font-medium text-fg-1">{s.title}</h3>
          <p className="text-pretty text-meta text-fg-2">{s.line}</p>
          {s.value && (
            <p className="mt-1 w-fit rounded-control bg-surface-2 px-2 py-1 font-mono text-label text-fg-1" title={s.title2}>
              {s.value}
            </p>
          )}
        </li>
      ))}
    </ol>
  );
}
