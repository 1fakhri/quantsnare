import type { RailValues } from "@/lib/board";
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
      // "set" only when the validator reported a weight set; scores alone make it "computed" (UI gate 1, M1)
      value: v
        ? {
            set: "weights set",
            computed: "weights computed",
            none: "no weights (no scoring miners)",
            pending: "after the reveal",
          }[v.weights]
        : null,
      title2:
        v?.weights === "computed"
          ? "Computed from round scores above 0; not read from the chain, and the round document reports no weight set"
          : undefined,
    },
  ];
}

/**
 * Five steps, each with its live value from the round: a horizontal rail at md and up, a single
 * left-rail vertical stepper below (unboxed like desktop, one indent; UI gate 1 minor).
 */
export function HowItWorks({ values }: { values: RailValues | null }) {
  return (
    <ol className="relative grid gap-8 md:grid-cols-5 md:gap-6">
      {/* the rail: horizontal at md+, vertical along the badges below */}
      <span aria-hidden className="absolute top-[15px] right-0 left-0 hidden h-px bg-line md:block" />
      <span aria-hidden className="absolute top-4 bottom-4 left-[15px] w-px bg-line md:hidden" />
      {steps(values).map((s, i) => (
        <li key={s.title} className="relative flex flex-col gap-2 max-md:pl-12">
          <span className="relative z-10 inline-flex size-8 items-center justify-center rounded-pill border border-line-strong bg-bg font-mono text-label text-fg-1 max-md:absolute max-md:top-0 max-md:left-0">
            {String(i + 1).padStart(2, "0")}
          </span>
          <h3 className="text-body font-medium text-fg-1 md:mt-2 max-md:pt-1">{s.title}</h3>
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
