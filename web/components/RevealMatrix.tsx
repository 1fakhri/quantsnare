"use client";

import { Check, LockSimple, Question, X } from "@phosphor-icons/react/dist/ssr";
import { memo, useMemo, useRef, useState, type KeyboardEvent } from "react";
import type { Role } from "@/lib/board";
import { cn } from "@/lib/cn";
import { formatP, shortKey } from "@/lib/format";
import type { MatrixCell, MatrixColumn, MatrixRow, RevealedMatrix, SealedMatrix, Truth } from "@/lib/round";
import { KIND_LABEL, STATUS_LABEL } from "@/lib/status";
import { KindDot } from "./KindDot";

type RevealMatrixProps = { revealed: RevealedMatrix; sealed?: never } | { sealed: SealedMatrix; revealed?: never };

type Filter = "all" | Role;
const FILTERS: { key: Filter; label: string }[] = [
  { key: "all", label: "All" },
  { key: "plant", label: "Plants" },
  { key: "control", label: "Controls" },
  { key: "target", label: "Targets" },
];

const TINT = { flagged: "bg-flagged-tint", clean: "bg-clean-tint", uncertain: "bg-uncertain-tint" } as const;
const TRUTH = {
  correct: { Icon: Check, text: "correct" },
  wrong: { Icon: X, text: "wrong" },
  hedged: { Icon: Question, text: "uncertain, counted wrong" },
} as const;

/* the sticky endpoint column: opaque, above the scrolled cells, with a hairline edge */
const STICKY = "sticky left-0 z-10 bg-surface-1 shadow-[inset_-1px_0_0_var(--border)]";
const HEAD = "border-b border-line px-3 py-2 text-left align-bottom font-normal";

/**
 * Endpoints x miners. Before the reveal only labels and sealed hotkeys exist, so the cells are
 * hatched and nothing about a provider, role, family or verdict is rendered. After the reveal each
 * cell is the miner's P(degraded) on its status tint, with a truth mark for plants and controls.
 *
 * A real <table>: caption, colgroup/col/row headers with scope. The first column is sticky and only
 * the matrix scrolls sideways. Keyboard: one tab stop; arrow keys, Home and End move between cells,
 * and the readout under the table spells out the focused (or hovered) cell.
 */
export function RevealMatrix(props: RevealMatrixProps) {
  return props.revealed ? <Revealed m={props.revealed} /> : <Sealed m={props.sealed!} />;
}

/* ------------------------------------------------------------------ sealed */

function Sealed({ m }: { m: SealedMatrix }) {
  return (
    <div className="flex flex-col gap-3">
      <p className="text-meta text-fg-2">
        Everything but the labels stays sealed until the drand reveal: the plan is published together with the verdicts.
      </p>
      <Frame>
        <table className="w-full border-separate border-spacing-0 text-meta">
          <caption className="sr-only">
            Endpoint labels and the miners that sealed a verdict vector. Verdicts and the plan stay sealed until the reveal.
          </caption>
          <thead>
            <tr>
              <th scope="col" className={cn(HEAD, STICKY, "eyebrow w-36 sm:w-48")}>
                Endpoint
              </th>
              {m.hotkeys.map((hk) => (
                <th key={hk} scope="col" className={cn(HEAD, "min-w-24")}>
                  <span className="block font-mono text-label text-fg-2" title={hk}>
                    {shortKey(hk)}
                  </span>
                  <span className="mt-0.5 inline-flex items-center gap-1 text-label text-fg-3">
                    <LockSimple aria-hidden weight="regular" className="size-3" />
                    sealed
                  </span>
                </th>
              ))}
              <th scope="col" className={cn(HEAD, "eyebrow min-w-24")}>
                Network
              </th>
            </tr>
          </thead>
          <tbody>
            {m.labels.map((label) => (
              <tr key={label}>
                <th scope="row" className={cn(STICKY, "border-b border-line px-3 py-2 text-left font-mono font-normal text-fg-1")}>
                  {label}
                </th>
                {[...m.hotkeys, "network"].map((hk) => (
                  <td key={hk} className="border-b border-line p-1">
                    <span className="hatch flex h-8 items-center justify-center rounded-[6px] text-fg-3">
                      <LockSimple aria-hidden weight="regular" className="size-3.5" />
                      <span className="sr-only">sealed</span>
                    </span>
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </Frame>
    </div>
  );
}

/* ------------------------------------------------------------------ revealed */

type Active = { r: number; c: number };

/** The cell an event came from (delegated: one listener on the table, none per cell). */
function cellOf(target: EventTarget | null): (Active & { el: HTMLElement }) | null {
  const el = (target as HTMLElement | null)?.closest?.<HTMLElement>("[data-cell]");
  return el ? { r: Number(el.dataset.row), c: Number(el.dataset.col), el } : null;
}

function Revealed({ m }: { m: RevealedMatrix }) {
  const [filter, setFilter] = useState<Filter>("all");
  const [active, setActive] = useState<Active>({ r: 0, c: 0 });
  const [shown, setShown] = useState<Active | null>(null);
  const tableRef = useRef<HTMLTableElement>(null);
  const columns = useMemo(() => m.groups.flatMap((g) => g.columns), [m]);
  const rows = useMemo(() => (filter === "all" ? m.rows : m.rows.filter((r) => r.role === filter)), [m, filter]);
  const counts = useMemo(() => {
    const c: Record<Filter, number> = { all: m.rows.length, plant: 0, control: 0, target: 0 };
    for (const r of m.rows) c[r.role] += 1;
    return c;
  }, [m]);
  const lastCol = columns.length + 1; // 0 = endpoint, 1..n = miners, n+1 = network
  const at = { r: Math.min(active.r, Math.max(0, rows.length - 1)), c: active.c };

  function onKeyDown(e: KeyboardEvent<HTMLTableElement>) {
    const from = cellOf(e.target);
    if (!from) return;
    const { r, c } = from;
    const moves: Record<string, Active> = {
      ArrowRight: { r, c: Math.min(lastCol, c + 1) },
      ArrowLeft: { r, c: Math.max(0, c - 1) },
      ArrowDown: { r: Math.min(rows.length - 1, r + 1), c },
      ArrowUp: { r: Math.max(0, r - 1), c },
      Home: { r, c: 0 },
      End: { r, c: lastCol },
    };
    const next = moves[e.key];
    if (!next) return;
    e.preventDefault();
    const el = tableRef.current?.querySelector<HTMLElement>(`[data-row="${next.r}"][data-col="${next.c}"]`);
    el?.focus();
    el?.scrollIntoView?.({ block: "nearest", inline: "nearest" });
  }

  return (
    <div className="flex flex-col gap-4">
      <div className="flex flex-col gap-3">
        <div role="group" aria-label="Filter rows" className="flex flex-wrap gap-2">
          {FILTERS.map((f) => (
            <button
              key={f.key}
              type="button"
              aria-pressed={filter === f.key}
              onClick={() => {
                setFilter(f.key);
                setActive({ r: 0, c: active.c });
                setShown(null);
              }}
              className={cn(
                "inline-flex h-11 cursor-pointer items-center gap-2 rounded-control border px-3.5 text-meta transition-[transform,background-color,border-color] duration-150 active:scale-[0.98]",
                filter === f.key
                  ? "border-fg-3 bg-surface-2 font-medium text-fg-1"
                  : "border-line bg-transparent text-fg-2 hover:border-line-strong hover:text-fg-1",
              )}
            >
              {f.label}
              <span className={cn("font-mono text-label tabular-nums", filter === f.key ? "text-fg-1" : "text-fg-3")}>
                {counts[f.key]}
              </span>
            </button>
          ))}
        </div>
        <Legend />
      </div>

      <Frame onMouseLeave={() => setShown(null)}>
        <table
          ref={tableRef}
          onKeyDown={onKeyDown}
          onFocus={(e) => {
            const cell = cellOf(e.target);
            if (!cell) return;
            setActive({ r: cell.r, c: cell.c });
            setShown({ r: cell.r, c: cell.c });
          }}
          onMouseOver={(e) => {
            const cell = cellOf(e.target);
            if (cell && (cell.r !== shown?.r || cell.c !== shown?.c)) setShown({ r: cell.r, c: cell.c });
          }}
          className="w-full border-separate border-spacing-0 text-meta"
        >
          <caption className="sr-only">
            Round {m.roundId} reveal matrix: each miner&apos;s P(degraded) per endpoint, with the network verdict.
            Plants should be flagged and controls clean; targets are real providers with no planted truth.
          </caption>
          <thead>
            <tr>
              <th scope="col" rowSpan={2} className={cn(HEAD, STICKY, "eyebrow w-36 sm:w-48")}>
                Endpoint
              </th>
              {m.groups.map((g) => (
                <th key={g.kind} scope="colgroup" colSpan={g.columns.length} className="border-b border-line px-2 pt-3 pb-1 text-left font-normal">
                  {/* one-column groups wrap their label instead of widening the column */}
                  <span className={cn("inline-flex items-baseline gap-2 text-label text-fg-2", g.columns.length > 1 && "whitespace-nowrap")}>
                    <KindDot kind={g.kind} className="translate-y-px" />
                    {g.kind === "sybil" ? "Sybil" : g.label}
                    {g.kind === "sybil" && g.columns.length > 1 && (
                      <span className="font-mono text-fg-3">· {g.columns.length} copies</span>
                    )}
                  </span>
                </th>
              ))}
              <th scope="col" rowSpan={2} className={cn(HEAD, "w-24 border-l border-line-strong bg-surface-2/50 px-2")}>
                <span className="eyebrow block">Network</span>
                <span className="mt-1 block text-label text-fg-3">score-weighted</span>
              </th>
            </tr>
            <tr>
              {columns.map((col) => (
                <MinerHeader key={col.hotkey} col={col} />
              ))}
            </tr>
          </thead>
          <tbody>
            {rows.map((row, r) => (
              <Row key={row.label} row={row} r={r} columns={columns} tabCol={r === at.r ? at.c : -1} />
            ))}
          </tbody>
        </table>
      </Frame>

      <p
        data-testid="matrix-readout"
        className="min-h-11 rounded-control border border-line bg-surface-1 px-3 py-2.5 font-mono text-label leading-relaxed text-fg-2"
      >
        {shown && rows[shown.r] ? readout(rows[shown.r], shown.c, columns) : "Hover or focus a cell for its full reading · arrow keys move between cells"}
      </p>
    </div>
  );
}

/** One endpoint row; memoized so hovering (the readout) never re-renders the 200 cells. */
const Row = memo(function Row({
  row,
  r,
  columns,
  tabCol,
}: {
  row: MatrixRow;
  r: number;
  columns: MatrixColumn[];
  /** The roving tab stop's column in this row, or -1. */
  tabCol: number;
}) {
  const nav = (c: number): CellNav => ({ "data-cell": "", "data-row": r, "data-col": c, tabIndex: c === tabCol ? 0 : -1 });
  return (
    <tr>
      <EndpointHeader row={row} {...nav(0)} />
      {row.cells.map((cell, i) => (
        <Cell key={columns[i].hotkey} cell={cell} row={row} who={minerName(columns[i])} {...nav(i + 1)} />
      ))}
      <Cell cell={row.network} row={row} who="the network" network {...nav(columns.length + 1)} />
    </tr>
  );
});

const minerName = (c: MatrixColumn) => `${KIND_LABEL[c.kind] ?? c.kind} ${shortKey(c.hotkey)} (uid ${c.uid})`;

function Frame({ children, onMouseLeave }: { children: React.ReactNode; onMouseLeave?: () => void }) {
  return (
    <div className="min-w-0 overflow-hidden rounded-panel border border-line bg-surface-1" onMouseLeave={onMouseLeave}>
      {/* relative: the sr-only text in far-right cells is absolutely positioned and must not escape the scroller */}
      <div className="relative overflow-x-auto overscroll-x-contain">{children}</div>
    </div>
  );
}

function MinerHeader({ col }: { col: MatrixColumn }) {
  return (
    <th scope="col" className={cn(HEAD, "min-w-[5.25rem] px-2 pt-1")}>
      <span className="block whitespace-nowrap font-mono text-label text-fg-1" title={col.hotkey}>
        {shortKey(col.hotkey)}
      </span>
      <span className="mt-0.5 block whitespace-nowrap font-mono text-label text-fg-3">uid {col.uid}</span>
      <span className={cn("block whitespace-nowrap font-mono text-label", col.score > 0 ? "text-fg-1" : "text-fg-3")}>
        <span className="sr-only">round score </span>
        {col.score.toFixed(3)}
      </span>
    </th>
  );
}

/** Roving-tabindex wiring shared by the row headers and the cells (events are delegated to the table). */
type CellNav = { "data-cell": string; "data-row": number; "data-col": number; tabIndex: number };

function EndpointHeader({ row, ...nav }: { row: MatrixRow } & CellNav) {
  return (
    <th
      scope="row"
      {...nav}
      className={cn(
        STICKY,
        "w-36 max-w-36 border-b border-line px-3 py-2 text-left align-top font-normal outline-offset-[-2px] sm:w-48 sm:max-w-48",
        row.unavailable && "bg-surface-1",
      )}
    >
      <span className="flex flex-wrap items-center gap-x-2 gap-y-1">
        <span className="font-mono text-fg-1">{row.label}</span>
        <span className="rounded-[4px] border border-line-strong px-1.5 text-label text-fg-2">{row.role}</span>
      </span>
      <span className="mt-1 block truncate font-mono text-label text-fg-2">{row.provider}</span>
      {row.family && (
        <span className="mt-0.5 block truncate font-mono text-label text-fg-3">
          {row.family}
          {row.params && <span> · {row.params}</span>}
        </span>
      )}
      {(row.withheld || row.unavailable) && (
        <span className="mt-1.5 flex flex-wrap gap-1">
          {row.withheld && (
            <span className="rounded-[4px] bg-accent-soft px-1.5 text-label font-medium text-fg-1">withheld family</span>
          )}
          {row.unavailable && (
            <span className="rounded-[4px] border border-dashed border-line-strong px-1.5 text-label text-fg-2">unavailable</span>
          )}
        </span>
      )}
    </th>
  );
}

function Cell({
  cell,
  row,
  who,
  network = false,
  ...nav
}: { cell: MatrixCell; row: MatrixRow; who: string; network?: boolean } & CellNav) {
  const td = cn(
    "border-b border-line p-1 align-middle outline-offset-[-2px]",
    network && "border-l border-line-strong",
    row.unavailable && "opacity-60",
  );
  if (cell.p === null) {
    const why = missing(row, network);
    return (
      <td {...nav} className={td}>
        <span className="flex h-9 items-center justify-center rounded-[6px] text-fg-3" title={why.title}>
          <span aria-hidden>—</span>
          <span className="sr-only">{why.sr(who)}</span>
        </span>
      </td>
    );
  }
  return (
    <td {...nav} className={td}>
      <span
        className={cn(
          "flex h-9 items-center justify-center gap-1.5 rounded-[6px] px-2 font-mono tabular-nums text-fg-1",
          cell.status && TINT[cell.status],
          network && "font-medium",
        )}
      >
        <span className="sr-only">{STATUS_LABEL[cell.status!]} </span>
        {formatP(cell.p, cell.status!)}
        <TruthMark truth={cell.truth} />
      </span>
    </td>
  );
}

/** What a "—" means depends on where it is: only a miner's missing answer on a scored row is 0.5. */
function missing(row: MatrixRow, network: boolean): { title: string; sr: (who: string) => string; readout: string } {
  if (row.unavailable) {
    const t = "unavailable this round, not scored";
    return { title: "Unavailable this round: not scored", sr: () => t, readout: t };
  }
  if (network) {
    const t = "no network verdict: no scoring miner answered";
    return { title: "No network verdict: no scoring miner answered", sr: () => t, readout: t };
  }
  return {
    title: "No answer: the scorer counts it as P = 0.5",
    sr: (who) => `no answer from ${who}, scored as 0.5`,
    readout: "no answer (the scorer counts it as P = 0.5)",
  };
}

function TruthMark({ truth }: { truth: Truth }) {
  if (!truth) return null;
  const { Icon, text } = TRUTH[truth];
  return (
    <span data-truth={truth} className="inline-flex">
      <Icon aria-hidden weight="bold" className="size-3 text-fg-1" />
      <span className="sr-only">, {text}</span>
    </span>
  );
}

function readout(row: MatrixRow, c: number, columns: MatrixColumn[]): string {
  const ep = [
    `${row.label} · ${row.provider} (declares ${row.declared}) · ${row.role}`,
    row.family ? ` · ${row.family}${row.params ? ` ${row.params}` : ""}${row.withheld ? " (withheld family)" : ""}` : "",
    row.unavailable ? " · unavailable this round, not scored" : "",
  ].join("");
  if (c === 0) return ep;
  const isNetwork = c === columns.length + 1;
  const cell = isNetwork ? row.network : row.cells[c - 1];
  const who = isNetwork ? `Network (score-weighted, ${row.network.agreement} scoring miners)` : `${minerName(columns[c - 1])}, round score ${columns[c - 1].score.toFixed(3)}`;
  const reading =
    cell.p === null
      ? missing(row, isNetwork).readout
      : `P ${formatP(cell.p, cell.status!)} · ${STATUS_LABEL[cell.status!]}${cell.truth ? ` → ${TRUTH[cell.truth].text}` : row.role === "target" ? " (no planted truth)" : ""}`;
  return `${ep} — ${who}: ${reading}`;
}

function Legend() {
  const swatch = "inline-block size-3 rounded-[3px] border border-line-strong";
  return (
    <ul aria-label="Legend" className="flex flex-wrap gap-x-4 gap-y-2 text-label text-fg-3">
      <li className="inline-flex items-center gap-1.5">
        <span aria-hidden className={cn(swatch, "bg-flagged-tint")} />
        Flagged <span className="font-mono">≥ 0.6</span>
      </li>
      <li className="inline-flex items-center gap-1.5">
        <span aria-hidden className={cn(swatch, "bg-uncertain-tint")} />
        Uncertain
      </li>
      <li className="inline-flex items-center gap-1.5">
        <span aria-hidden className={cn(swatch, "bg-clean-tint")} />
        Clean <span className="font-mono">≤ 0.3</span>
      </li>
      <li className="inline-flex items-center gap-1.5">
        <Check aria-hidden weight="bold" className="size-3 text-fg-1" /> correct
      </li>
      <li className="inline-flex items-center gap-1.5">
        <X aria-hidden weight="bold" className="size-3 text-fg-1" /> wrong
      </li>
      <li className="inline-flex items-center gap-1.5">
        <Question aria-hidden weight="bold" className="size-3 text-fg-1" /> uncertain (counted wrong)
      </li>
      <li className="inline-flex items-center gap-1.5">
        <span aria-hidden className="font-mono text-fg-2">—</span> no answer (scored 0.5)
      </li>
    </ul>
  );
}
