"use client";

import { CaretRight } from "@phosphor-icons/react/dist/ssr";
import { Fragment, useId, useState } from "react";
import type { MinerP, VerdictRow } from "@/lib/board";
import { cn } from "@/lib/cn";
import { formatP, shortKey } from "@/lib/format";
import { KIND_LABEL } from "@/lib/status";
import { Chip } from "./Chip";
import { EmptyState } from "./EmptyState";
import { KindDot } from "./KindDot";
import { RelTime } from "./RelTime";
import { controlClass } from "./styles";

type VerdictTableProps = {
  rows: VerdictRow[];
  /** The round the signed list was produced in. */
  roundId: number | null;
  validatorSs58: string | null;
  /** The signed list is from an older round than the latest revealed one: say so above the table. */
  fromNote?: string | null;
};

const TH = "eyebrow px-5 py-3 text-left font-normal";
/* Below md every row is a stacked card: cells become label/value lines. */
const TD = "px-5 py-3.5 align-middle max-md:flex max-md:items-center max-md:justify-between max-md:gap-4 max-md:px-0 max-md:py-1.5";
/** M2: the denominator is every miner queried, the same count the rail and the round page show. */
const AGREEMENT_TITLE =
  "Miners whose own P(degraded) lands in the same band (flagged / uncertain / clean) as this verdict, of every miner queried that round";
const CellLabel = ({ children }: { children: React.ReactNode }) => (
  <span className="eyebrow md:hidden">{children}</span>
);

/**
 * The signed buyer list (verdicts/latest.json). Statuses are the signed ones. Expanding a row
 * shows each miner's P for that target in the round (no probe excerpts: they aren't published).
 */
export function VerdictTable({ rows, roundId, validatorSs58, fromNote = null }: VerdictTableProps) {
  const uid = useId();
  const [open, setOpen] = useState<Set<string>>(new Set());
  const toggle = (slug: string) =>
    setOpen((prev) => {
      const next = new Set(prev);
      if (next.has(slug)) next.delete(slug);
      else next.add(slug);
      return next;
    });

  if (!rows.length) {
    return (
      <EmptyState
        title="No verdicts yet: the first reveal lands after round 1"
        body="Each reveal publishes a signed list of P(degraded) for every real provider endpoint in the round."
        action={
          <a href="/judge" className={controlClass("ghost")}>
            Verify it yourself →
          </a>
        }
      />
    );
  }

  return (
    <div>
      {fromNote && (
        <p data-testid="verdicts-from" className="mb-3 font-mono text-label text-fg-3">
          {fromNote}
        </p>
      )}
      <div className="overflow-hidden rounded-panel border border-line bg-surface-1">
        <table className="w-full border-collapse text-meta max-md:block">
          <caption className="sr-only">
            Real provider endpoint verdicts, round {roundId ?? "unknown"}, from the validator&apos;s signed list.
            Expand a row for each miner&apos;s P(degraded).
          </caption>
          <thead className="border-b border-line max-md:sr-only">
            <tr>
              <th scope="col" className={TH}>
                Provider endpoint
              </th>
              <th scope="col" className={TH}>
                Declared
              </th>
              <th scope="col" className={TH}>
                P(degraded)
              </th>
              <th scope="col" className={TH} title={AGREEMENT_TITLE}>
                Agreement
              </th>
              <th scope="col" className={cn(TH, "text-right")}>
                Last audited
              </th>
            </tr>
          </thead>
          <tbody className="max-md:block">
            {rows.map((r, i) => {
              const isOpen = open.has(r.slug);
              const detailId = `${uid}-miners-${i}`;
              return (
                <Fragment key={r.slug}>
                  <tr
                    className={cn(
                      "border-b border-line transition-colors duration-150 last:border-0 hover:bg-surface-2 max-md:block max-md:px-5 max-md:py-3",
                      isOpen && "bg-surface-2",
                    )}
                  >
                    <th scope="row" className={cn(TD, "text-left font-normal max-md:-mx-2")}>
                      <button
                        type="button"
                        aria-expanded={isOpen}
                        aria-label={`Miner verdicts for ${r.slug}`}
                        aria-controls={r.miners.length ? detailId : undefined}
                        onClick={() => toggle(r.slug)}
                        disabled={!r.miners.length}
                        className="-mx-2 inline-flex min-h-11 cursor-pointer items-center gap-2 rounded-control px-2 font-mono text-fg-1 hover:text-fg-1 disabled:cursor-default"
                      >
                        <CaretRight
                          aria-hidden
                          weight="regular"
                          className={cn(
                            "size-3.5 shrink-0 text-fg-3 transition-transform duration-150",
                            isOpen && "rotate-90",
                            !r.miners.length && "invisible",
                          )}
                        />
                        <span>{r.slug}</span>
                      </button>
                    </th>
                    <td className={cn(TD, "font-mono text-fg-2")}>
                      <CellLabel>Declared</CellLabel>
                      {r.declared ?? "—"}
                    </td>
                    <td className={TD}>
                      <CellLabel>P(degraded)</CellLabel>
                      <Chip status={r.status} p={r.p} />
                    </td>
                    <td className={cn(TD, "text-fg-2")}>
                      <CellLabel>Agreement</CellLabel>
                      {r.agreement ? (
                        <span className="whitespace-nowrap" title={AGREEMENT_TITLE}>
                          <span className="font-mono tabular-nums text-fg-1">{r.agreement.n}</span> of{" "}
                          <span className="font-mono tabular-nums">{r.agreement.of}</span> agree{" "}
                          <span className="text-fg-3">({r.status})</span>
                        </span>
                      ) : (
                        "—"
                      )}
                    </td>
                    <td className={cn(TD, "text-right text-fg-2")}>
                      <CellLabel>Last audited</CellLabel>
                      {r.auditedAt ? (
                        roundId !== null ? (
                          <a
                            href={`/rounds/${roundId}`}
                            data-link="audited"
                            title={`Round ${roundId}: the plan, every miner's verdict and the hash check`}
                            className="-mx-1 inline-flex min-h-11 items-center rounded-control px-1 text-fg-2 underline decoration-line-strong underline-offset-4 hover:text-fg-1 hover:decoration-fg-2"
                          >
                            <RelTime iso={r.auditedAt} />
                          </a>
                        ) : (
                          <RelTime iso={r.auditedAt} />
                        )
                      ) : (
                        "—"
                      )}
                    </td>
                  </tr>
                  {r.miners.length > 0 && (
                    <tr id={detailId} hidden={!isOpen} className="border-b border-line bg-surface-2 max-md:block">
                      <td colSpan={5} className="px-5 pt-1 pb-4 max-md:block">
                        <MinerTable slug={r.slug} miners={r.miners} />
                      </td>
                    </tr>
                  )}
                </Fragment>
              );
            })}
          </tbody>
        </table>
      </div>
      {validatorSs58 && (
        <p className="mt-3 text-meta text-fg-3">
          Signed by validator{" "}
          <span className="font-mono text-fg-2" title={validatorSs58}>
            {shortKey(validatorSs58)}
          </span>{" "}
          ·{" "}
          <a href="/judge" className="rounded-control text-fg-1 underline decoration-line-strong underline-offset-4 hover:decoration-fg-2">
            verify →
          </a>
        </p>
      )}
    </div>
  );
}

function MinerTable({ slug, miners }: { slug: string; miners: MinerP[] }) {
  return (
    <table className="w-full text-meta">
      <caption className="sr-only">Each miner&apos;s P(degraded) for {slug} this round</caption>
      <thead>
        <tr className="border-b border-line">
          <th scope="col" className="eyebrow py-2 pr-4 text-left font-normal">
            Miner
          </th>
          <th scope="col" className="eyebrow py-2 pr-4 text-left font-normal max-sm:hidden">
            Hotkey
          </th>
          <th scope="col" className="eyebrow py-2 pr-4 text-right font-normal">
            P
          </th>
          <th scope="col" className="eyebrow py-2 text-right font-normal">
            Round score
          </th>
        </tr>
      </thead>
      <tbody>
        {miners.map((m) => (
          <tr key={m.hotkey} className="border-b border-line/60 last:border-0">
            <td className="py-2 pr-4 text-fg-1">
              <span className="inline-flex items-center gap-2">
                <KindDot kind={m.kind} />
                {KIND_LABEL[m.kind] ?? m.kind}
              </span>
              <span className="block pl-[18px] font-mono text-label text-fg-3 sm:hidden">{shortKey(m.hotkey)}</span>
            </td>
            <td className="py-2 pr-4 font-mono text-fg-2 max-sm:hidden" title={m.hotkey}>
              {shortKey(m.hotkey)}
            </td>
            <td className="py-2 pr-4 text-right font-mono tabular-nums text-fg-1">{formatP(m.p)}</td>
            <td className={cn("py-2 text-right font-mono tabular-nums", m.score > 0 ? "text-fg-1" : "text-fg-3")}>
              {m.score.toFixed(3)}
            </td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}
