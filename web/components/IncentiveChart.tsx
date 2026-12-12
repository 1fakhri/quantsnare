"use client";

import { ChartLine, Table } from "@phosphor-icons/react/dist/ssr";
import { useEffect, useMemo, useState, type Dispatch, type KeyboardEvent, type PointerEvent, type SetStateAction } from "react";
import { cn } from "@/lib/cn";
import { niceTicks, seriesColor, seriesLabel, slotOf } from "@/lib/miners";
import type { Series } from "@/lib/schema";
import { EmptyState } from "./EmptyState";

/*
 * Hand-built SVG line chart (dataviz mark specs): 2 px lines, >= 8 px end markers with a 2 px
 * surface ring, recessive hairline grid, a crosshair + tooltip listing every series at the round
 * (pointer and keyboard), a legend that toggles series, direct end labels when <= 4 series sit
 * apart, and a table view one toggle away. Colour follows the miner kind (its fixed palette slot),
 * never the rank, so hiding a series never repaints the others. Text wears text tokens only.
 */

const M = { top: 16, bottom: 32, left: 52, right: 20 };
const END_LABEL_W = 150;
/** End labels closer than this (px) collide: they drop and the legend carries identity. */
const LABEL_GAP = 16;
/** Below this chart width end labels drop (the 390 px layout). */
const END_LABEL_MIN_W = 640;
const fmt = (v: number) => v.toFixed(4);
/** Markers closer than one radius (px) at the same round coincide: one neutral marker stands for them. */
const COINCIDE_PX = 4;

type Mark = { kind: string; value: number; cx: number; cy: number };

/**
 * Groups markers that sit on top of each other (same x, y within COINCIDE_PX). A coincident group
 * must never show as the colour of whichever series happens to be painted last.
 */
export function coincidentGroups(marks: Mark[]): Mark[][] {
  const sorted = [...marks].sort((a, b) => a.cx - b.cx || a.cy - b.cy || slotOf(a.kind) - slotOf(b.kind));
  const groups: Mark[][] = [];
  for (const m of sorted) {
    const g = groups[groups.length - 1];
    const prev = g?.[g.length - 1];
    if (prev && Math.abs(prev.cx - m.cx) < 0.5 && m.cy - prev.cy < COINCIDE_PX) g.push(m);
    else groups.push([m]);
  }
  return groups;
}

/** "5 kinds · 0.0000" ("≈" when the values differ below the marker's size). */
function groupLabel(g: Mark[]): string {
  const same = g.every((m) => fmt(m.value) === fmt(g[0].value));
  return `${g.length} kinds · ${same ? "" : "≈"}${fmt(g[0].value)}`;
}

/** The container's content width; a viewBox keeps the SVG fitted before the first measure. */
function useWidth(initial: number) {
  const [el, setEl] = useState<HTMLDivElement | null>(null);
  const [width, setWidth] = useState(initial);
  useEffect(() => {
    if (!el || typeof ResizeObserver === "undefined") return;
    const ro = new ResizeObserver(([entry]) => {
      const w = Math.round(entry.contentRect.width);
      if (w > 0) setWidth(w);
    });
    ro.observe(el);
    return () => ro.disconnect();
  }, [el]);
  return [width, setEl] as const;
}

export function IncentiveChart({ series }: { series: Series[] }) {
  const ordered = useMemo(() => [...series].sort((a, b) => slotOf(a.kind) - slotOf(b.kind)), [series]);
  const rounds = useMemo(
    () => [...new Set(ordered.flatMap((s) => s.points.map((p) => p.round_id)))].sort((a, b) => a - b),
    [ordered],
  );
  const [hidden, setHidden] = useState<ReadonlySet<string>>(new Set());
  const [table, setTable] = useState(false);
  const [active, setActive] = useState<number | null>(null);
  const [focused, setFocused] = useState(false);
  /** The sr-only readout speaks for keyboard and focus moves only, never for every pointer move. */
  const [announce, setAnnounce] = useState(false);
  const [width, measureRef] = useWidth(720);

  if (!ordered.length || !rounds.length) {
    return (
      <EmptyState
        title="No incentive recorded yet"
        body="A round's weights show up as on-chain incentive at the start of the next round. The chart starts with the first one recorded."
      />
    );
  }

  const visible = ordered.filter((s) => !hidden.has(s.kind));
  const single = rounds.length === 1;
  const allZero = ordered.every((s) => s.points.every((p) => p.value === 0));
  const toggle = (kind: string) =>
    setHidden((prev) => {
      const next = new Set(prev);
      if (next.has(kind)) next.delete(kind);
      else next.add(kind);
      return next;
    });

  return (
    <figure className="m-0 overflow-hidden rounded-panel border border-line bg-surface-1 motion-safe:animate-fade-in">
      <div className="flex flex-wrap items-center justify-between gap-x-6 gap-y-3 border-b border-line px-5 py-3">
        {ordered.length >= 2 ? (
          <div role="group" aria-label="Legend: show or hide a series" className="-mx-2 flex flex-wrap gap-x-1 gap-y-0">
            {ordered.map((s) => {
              const on = !hidden.has(s.kind);
              return (
                <button
                  key={s.kind}
                  type="button"
                  aria-pressed={on}
                  onClick={() => toggle(s.kind)}
                  className={cn(
                    "inline-flex min-h-11 cursor-pointer items-center gap-2 rounded-control px-2 text-meta transition-colors duration-150 hover:bg-surface-2",
                    on ? "text-fg-1" : "text-fg-3",
                  )}
                >
                  <span
                    aria-hidden
                    className={cn("h-0.5 w-4 shrink-0 rounded-pill", !on && "opacity-35")}
                    style={{ background: seriesColor(s.kind) }}
                  />
                  {seriesLabel(s.kind)}
                </button>
              );
            })}
          </div>
        ) : (
          <p className="flex items-center gap-2 text-meta text-fg-1">
            <span aria-hidden className="h-0.5 w-4 rounded-pill" style={{ background: seriesColor(ordered[0].kind) }} />
            {seriesLabel(ordered[0].kind)}
          </p>
        )}
        <button
          type="button"
          aria-pressed={table}
          onClick={() => setTable((t) => !t)}
          className={cn(
            "inline-flex h-11 shrink-0 cursor-pointer items-center gap-2 rounded-control border px-3 text-meta font-medium transition-[transform,background-color,border-color] duration-150 active:scale-[0.98]",
            table ? "border-fg-3 bg-surface-2 text-fg-1" : "border-line-strong text-fg-1 hover:border-fg-3 hover:bg-surface-2",
          )}
        >
          {table ? <ChartLine aria-hidden weight="regular" className="size-4" /> : <Table aria-hidden weight="regular" className="size-4" />}
          Table view
        </button>
      </div>

      {table ? (
        <SeriesTable series={ordered} rounds={rounds} />
      ) : (
        <div ref={measureRef} className="px-2 pt-4 pb-2 sm:px-4">
          <Plot
            width={width}
            ordered={ordered}
            visible={visible}
            rounds={rounds}
            active={active}
            setActive={setActive}
            focused={focused}
            setFocused={setFocused}
            announce={announce}
            setAnnounce={setAnnounce}
          />
        </div>
      )}

      <figcaption className="flex flex-col gap-1 border-t border-line px-5 py-3 text-meta text-fg-3">
        <span>
          Incentive read at the start of the next round: round N&apos;s weights show up on-chain one round later. Sybil is
          five hotkeys summed into one series.
        </span>
        {single && <span>One round recorded so far: dots now, lines from the second round.</span>}
        {allZero && <span className="text-fg-2">Incentive 0: validator weights not yet applied.</span>}
      </figcaption>
    </figure>
  );
}

/* ------------------------------------------------------------------ the plot */

type PlotProps = {
  width: number;
  ordered: Series[];
  visible: Series[];
  rounds: number[];
  active: number | null;
  setActive: Dispatch<SetStateAction<number | null>>;
  focused: boolean;
  setFocused: (f: boolean) => void;
  announce: boolean;
  setAnnounce: (a: boolean) => void;
};

function Plot({ width, ordered, visible, rounds, active, setActive, focused, setFocused, announce, setAnnounce }: PlotProps) {
  const W = Math.max(280, width);
  const H = W < 480 ? 240 : 320;
  const single = rounds.length === 1;
  const plotH = H - M.top - M.bottom;
  const max = Math.max(0, ...(visible.length ? visible : ordered).flatMap((s) => s.points.map((p) => p.value)));
  const ticks = niceTicks(max);
  const yMax = ticks[ticks.length - 1];
  const y = (v: number) => M.top + plotH - (Math.max(0, v) / yMax) * plotH;

  // end labels: <= 4 lines whose ends sit apart, on a wide chart
  const ends = visible
    .map((s) => ({ kind: s.kind, y: y(s.points[s.points.length - 1].value) }))
    .sort((a, b) => a.y - b.y);
  const labelled =
    !single &&
    W >= END_LABEL_MIN_W &&
    ends.length > 0 &&
    ends.length <= 4 &&
    ends.every((e, i) => i === 0 || e.y - ends[i - 1].y >= LABEL_GAP);

  const right = labelled ? END_LABEL_W : M.right;
  const plotW = W - M.left - right;
  const first = rounds[0];
  const last = rounds[rounds.length - 1];
  const x = (id: number) => (single ? M.left + plotW / 2 : M.left + ((id - first) / (last - first)) * plotW);

  // x ticks anchored at the newest round, about one per 48 px
  const every = Math.max(1, Math.ceil(rounds.length / Math.max(1, Math.floor(plotW / 48))));
  const xTicks = rounds.filter((_, i) => (rounds.length - 1 - i) % every === 0);

  const nearest = (px: number) => {
    let best = 0;
    for (let i = 1; i < rounds.length; i++) if (Math.abs(x(rounds[i]) - px) < Math.abs(x(rounds[best]) - px)) best = i;
    return best;
  };

  /** Pointer move (mouse, pen) and pointer down (a touch tap fires no move) pick the nearest round. */
  function onPointerMove(e: PointerEvent<SVGRectElement>) {
    setAnnounce(false);
    const svg = e.currentTarget.closest("svg")!;
    const rect = svg.getBoundingClientRect();
    if (!rect.width) return;
    setActive(nearest(((e.clientX - rect.left) * W) / rect.width));
  }

  function onKeyDown(e: KeyboardEvent<HTMLDivElement>) {
    const at = active ?? rounds.length - 1;
    const to =
      e.key === "ArrowLeft" ? Math.max(0, at - 1)
      : e.key === "ArrowRight" ? Math.min(rounds.length - 1, at + 1)
      : e.key === "Home" ? 0
      : e.key === "End" ? rounds.length - 1
      : undefined;
    if (to !== undefined) {
      e.preventDefault();
      setAnnounce(true);
      setActive(to);
    } else if (e.key === "Escape") {
      setActive(null);
    }
  }

  const activeId = active === null ? null : rounds[active];
  // under 480 px a floating tooltip would cover the plot: the readout sits below it instead and
  // shows the newest round until a round is picked (so its height never jumps)
  const compact = W < 480;
  const shownId = activeId ?? (compact ? last : null);
  const readout =
    shownId === null
      ? []
      : visible
          .flatMap((s) => {
            const p = s.points.find((q) => q.round_id === shownId);
            return p ? [{ kind: s.kind, value: p.value }] : [];
          })
          .sort((a, b) => b.value - a.value || slotOf(a.kind) - slotOf(b.kind));
  const ax = activeId === null ? 0 : x(activeId);

  // end markers (the dots of a single round) and crosshair markers, with coincident ones grouped
  const endMark = (s: Series): Mark => {
    const p = s.points[s.points.length - 1];
    return { kind: s.kind, value: p.value, cx: x(p.round_id), cy: y(p.value) };
  };
  const endGroups = coincidentGroups(visible.map(endMark));
  const soloEnds = new Set(endGroups.filter((g) => g.length === 1).map((g) => g[0].kind));
  const activeMarks: Mark[] =
    activeId === null
      ? []
      : visible.flatMap((s) => {
          const p = s.points.find((q) => q.round_id === activeId);
          return p ? [{ kind: s.kind, value: p.value, cx: ax, cy: y(p.value) }] : [];
        });
  const activeGroups = coincidentGroups(activeMarks);
  const soloActive = new Set(activeGroups.filter((g) => g.length === 1).map((g) => g[0].kind));

  return (
    <div
      role="group"
      aria-roledescription="chart"
      aria-label={`Incentive by round chart, rounds ${first} to ${last}. Arrow keys move between rounds; the table view lists every value.`}
      tabIndex={0}
      onFocus={() => {
        setFocused(true);
        setAnnounce(true);
        // functional: a pointer move just before this focus (a tap) may not have rendered yet
        setActive((a) => a ?? rounds.length - 1);
      }}
      onBlur={() => {
        setFocused(false);
        setActive(null);
      }}
      onKeyDown={onKeyDown}
      className="relative rounded-control outline-offset-4"
    >
      <svg viewBox={`0 0 ${W} ${H}`} width="100%" height={H} className="block overflow-visible" aria-hidden>
        {/* grid + y axis: hairlines one step off the surface */}
        {ticks.map((t) => (
          <g key={t}>
            <line
              x1={M.left}
              x2={M.left + plotW}
              y1={y(t)}
              y2={y(t)}
              stroke={t === 0 ? "var(--border-strong)" : "var(--border)"}
              strokeWidth={1}
              shapeRendering="crispEdges"
            />
            <text x={M.left - 10} y={y(t)} dy="0.32em" textAnchor="end" fill="var(--text-3)" className="font-mono text-[11px] tabular-nums">
              {t}
            </text>
          </g>
        ))}
        {xTicks.map((id) => (
          <text key={id} x={x(id)} y={H - 10} textAnchor="middle" fill="var(--text-3)" className="font-mono text-[11px] tabular-nums">
            {id}
          </text>
        ))}
        <text x={M.left - 10} y={H - 10} textAnchor="end" fill="var(--text-3)" className="font-mono text-[11px]">
          round
        </text>

        {/* crosshair under the lines */}
        {activeId !== null && (
          <line
            data-testid="crosshair"
            data-round={activeId}
            x1={ax}
            x2={ax}
            y1={M.top}
            y2={M.top + plotH}
            stroke="var(--text-3)"
            strokeWidth={1}
            shapeRendering="crispEdges"
          />
        )}

        {visible.map((s) => {
          const color = seriesColor(s.kind);
          const pts = s.points;
          return (
            <g key={s.kind} data-series={s.kind}>
              {single ? (
                soloEnds.has(s.kind) && (
                  <circle data-dot cx={x(pts[0].round_id)} cy={y(pts[0].value)} r={4} fill={color} stroke="var(--surface-1)" strokeWidth={2} />
                )
              ) : (
                <>
                  <path
                    data-line
                    d={pts.map((p, i) => `${i ? "L" : "M"}${x(p.round_id).toFixed(1)},${y(p.value).toFixed(1)}`).join("")}
                    fill="none"
                    stroke={color}
                    strokeWidth={2}
                    strokeLinejoin="round"
                    strokeLinecap="round"
                  />
                  {soloEnds.has(s.kind) && (
                    <circle data-last cx={endMark(s).cx} cy={endMark(s).cy} r={4} fill={color} stroke="var(--surface-1)" strokeWidth={2} />
                  )}
                </>
              )}
              {soloActive.has(s.kind) && (
                <circle cx={ax} cy={y(activeMarks.find((m) => m.kind === s.kind)!.value)} r={5} fill={color} stroke="var(--surface-1)" strokeWidth={2} />
              )}
            </g>
          );
        })}

        {/* coincident markers: one neutral mark with a text count, never one series' colour */}
        {endGroups
          .filter((g) => g.length > 1)
          .map((g) => {
            const { cx, cy } = g[0];
            const left = cx > M.left + plotW * 0.6;
            return (
              <g key={`end-${cx}-${cy}`} data-coincident={g.map((m) => m.kind).join(" ")}>
                <circle cx={cx} cy={cy} r={4} fill="var(--text-2)" stroke="var(--surface-1)" strokeWidth={2} />
                <text
                  data-coincident-label
                  x={left ? cx - 10 : cx + 10}
                  y={cy - 10}
                  textAnchor={left ? "end" : "start"}
                  fill="var(--text-2)"
                  className="font-mono text-[11px] tabular-nums"
                >
                  {groupLabel(g)}
                </text>
              </g>
            );
          })}
        {activeGroups
          .filter((g) => g.length > 1)
          .map((g) => (
            <circle key={`at-${g[0].cy}`} data-coincident-active cx={g[0].cx} cy={g[0].cy} r={5} fill="var(--text-2)" stroke="var(--surface-1)" strokeWidth={2} />
          ))}

        {labelled &&
          ends.map((e) => (
            <text key={e.kind} data-end-label x={M.left + plotW + 12} y={e.y} dy="0.32em" fill="var(--text-2)" className="text-[12px]">
              {seriesLabel(e.kind)}
            </text>
          ))}

        {!visible.length && (
          <text x={M.left + plotW / 2} y={M.top + plotH / 2} textAnchor="middle" fill="var(--text-2)" className="text-[13px]">
            Every series is hidden: pick one in the legend.
          </text>
        )}

        {/* the hit layer: the whole plot, so the pointer only has to be near a round */}
        <rect
          x={M.left - 8}
          y={M.top}
          width={plotW + 16}
          height={plotH}
          fill="transparent"
          onPointerMove={onPointerMove}
          onPointerDown={onPointerMove}
          onPointerLeave={(e) => {
            // a touch pointer "leaves" right after the tap: the picked round stays
            if (e.pointerType === "mouse" && !focused) setActive(null);
          }}
        />
      </svg>

      {shownId !== null && readout.length > 0 && (
        <div
          data-testid="chart-tooltip"
          className={cn(
            "pointer-events-none",
            compact
              ? "mx-2 mt-1 mb-2 border-t border-line pt-3"
              : "absolute top-2 z-10 min-w-44 rounded-control border border-line-strong bg-surface-1 px-3 py-2.5 shadow-popover",
          )}
          style={
            compact ? undefined
            : ax > W * 0.55 ? { right: `calc(${(100 * (W - ax)) / W}% + 12px)` }
            : { left: `calc(${(100 * ax) / W}% + 12px)` }
          }
        >
          <p className="eyebrow mb-1.5">
            Round {shownId}
            {activeId === null && " · latest (tap a round)"}
          </p>
          <ul className="flex flex-col gap-1">
            {readout.map((r) => (
              <li key={r.kind} data-kind={r.kind} className="flex items-center gap-2.5 text-meta">
                <span aria-hidden className="h-0.5 w-3 shrink-0 rounded-pill" style={{ background: seriesColor(r.kind) }} />
                <span className="font-mono font-medium tabular-nums text-fg-1">{fmt(r.value)}</span>
                <span className="text-fg-2">{seriesLabel(r.kind)}</span>
              </li>
            ))}
          </ul>
        </div>
      )}
      <p role="status" className="sr-only">
        {activeId === null || !announce ? "" : `Round ${activeId}: ${readout.map((r) => `${seriesLabel(r.kind)} ${fmt(r.value)}`).join(", ")}`}
      </p>
    </div>
  );
}

/* ------------------------------------------------------------------ table view */

function SeriesTable({ series, rounds }: { series: Series[]; rounds: number[] }) {
  return (
    <div className="overflow-x-auto">
      <table className="w-full border-collapse text-meta">
        <caption className="sr-only">
          Incentive per miner kind by round, read at the start of the next round (Sybil is five hotkeys summed).
        </caption>
        <thead className="border-b border-line">
          <tr>
            <th scope="col" className="eyebrow px-5 py-3 text-left font-normal">
              Round
            </th>
            {series.map((s) => (
              <th key={s.kind} scope="col" className="px-4 py-3 text-right text-label font-normal whitespace-nowrap text-fg-2">
                <span className="inline-flex items-center gap-2">
                  <span aria-hidden className="h-0.5 w-3 shrink-0 rounded-pill" style={{ background: seriesColor(s.kind) }} />
                  {seriesLabel(s.kind)}
                </span>
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {[...rounds].reverse().map((id) => (
            <tr key={id} className="border-b border-line last:border-0 hover:bg-surface-2">
              <th scope="row" className="px-5 py-2.5 text-left font-mono font-normal tabular-nums text-fg-2">
                {id}
              </th>
              {series.map((s) => {
                const p = s.points.find((q) => q.round_id === id);
                return (
                  <td key={s.kind} className="px-4 py-2.5 text-right font-mono tabular-nums text-fg-1">
                    {p ? fmt(p.value) : "—"}
                  </td>
                );
              })}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
