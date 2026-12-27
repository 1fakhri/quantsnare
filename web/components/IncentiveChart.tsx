"use client";

import { ChartLine, Table } from "@phosphor-icons/react/dist/ssr";
import { useEffect, useMemo, useState, type Dispatch, type KeyboardEvent, type PointerEvent, type SetStateAction } from "react";
import { cn } from "@/lib/cn";
import { chainSwitch, incentivePct, niceTicks, seriesColor, seriesLabel, slotOf, type ChainSwitch } from "@/lib/miners";
import { networkLabel } from "@/lib/round";
import type { RoundChain, Series } from "@/lib/schema";
import { EmptyState } from "./EmptyState";

/*
 * Hand-built SVG line chart (dataviz mark specs): 2 px lines, >= 8 px end markers with a 2 px
 * surface ring, recessive hairline grid, a crosshair + tooltip listing every series at the round
 * (pointer and keyboard), a legend that toggles series, direct end labels when <= 4 series sit
 * apart, and a table view one toggle away. Colour follows the miner kind (its fixed palette slot),
 * never the rank, so hiding a series never repaints the others. Text wears text tokens only.
 * Where the rounds change chain, a recessive rule with both chains named marks it, and no line
 * crosses it: the two sides are different subnets.
 */

const M = { top: 16, bottom: 32, left: 52, right: 20 };
/** Extra headroom for the chain switch's two label rows. */
const SWITCH_BAND = 28;
/** Advance of one 11 px mono character, to keep the switch labels inside the frame. */
const MONO_CH = 6.6;
const END_LABEL_W = 150;
/** End labels closer than this (px) collide: they drop and the legend carries identity. */
const LABEL_GAP = 16;
/** Below this chart width end labels drop (the 390 px layout). */
const END_LABEL_MIN_W = 640;
/** Incentive reads as a percentage with 1 decimal everywhere (UI gate 1, M10). */
const fmt = incentivePct;
/** Distinct markers at one round sit at least this far apart (px): nudged, never merged (C4). */
const MIN_SEP = 8;
/** Labels on the plot sit at least this far apart (px). */
const LABEL_SEP = 14;
/** A halo in the surface colour keeps a label legible where it crosses a line (C4). */
const HALO = { stroke: "var(--surface-1)", strokeWidth: 4, paintOrder: "stroke", strokeLinejoin: "round" } as const;

type Mark = { kind: string; value: number; cx: number; cy: number };

/**
 * Groups markers that stand for the same shown value (same round, equal at display precision,
 * UI gate 1 C4). A coincident group must never show as the colour of whichever series is painted
 * last; values that merely sit close stay separate (and get nudged apart, see `placeGroups`).
 */
export function coincidentGroups(marks: Mark[]): Mark[][] {
  const sorted = [...marks].sort((a, b) => a.cx - b.cx || a.cy - b.cy || slotOf(a.kind) - slotOf(b.kind));
  const groups: Mark[][] = [];
  for (const m of sorted) {
    const g = groups[groups.length - 1];
    const prev = g?.[g.length - 1];
    if (prev && Math.abs(prev.cx - m.cx) < 0.5 && fmt(prev.value) === fmt(m.value)) g.push(m);
    else groups.push([m]);
  }
  return groups;
}

/**
 * Where each group's marker is drawn: at its value, except that markers at one round closer than
 * `sep` px are pushed apart upward from the lowest (the axis holds the crowd at 0), so every
 * colour stays visible. Returns one y per group, in the groups' order.
 */
function placeGroups(groups: Mark[][], sep: number): number[] {
  const ys = groups.map((g) => g[0].cy);
  const byX = new Map<number, number[]>();
  groups.forEach((g, i) => {
    const key = Math.round(g[0].cx * 2);
    byX.set(key, [...(byX.get(key) ?? []), i]);
  });
  for (const idx of byX.values()) {
    const order = [...idx].sort((a, b) => ys[b] - ys[a]); // lowest on screen first
    for (let k = 1; k < order.length; k++) {
      const below = ys[order[k - 1]];
      if (ys[order[k]] > below - sep) ys[order[k]] = below - sep;
    }
  }
  return ys;
}

/** "5 kinds · 0.0%": every member reads this value at display precision. */
function groupLabel(g: Mark[]): string {
  return `${g.length} kinds · ${fmt(g[0].value)}`;
}

type Point = { round_id: number; value: number };
/** A run of rounds where two or more kinds read the same at display precision (M8): drawn once. */
export type CoincidentRun = { kinds: string[]; points: Point[] };

/**
 * Segments (consecutive points of a series) that coincide with another visible series' segment,
 * equal at display precision at both ends, are taken out of each series' own path and drawn once
 * as a neutral dashed run: a shared line never shows the colour painted last (UI gate 1, M8).
 */
export function coincidentRuns(visible: Series[], breakAt: number | null = null): { own: Map<string, [Point, Point][]>; runs: CoincidentRun[] } {
  const own = new Map<string, [Point, Point][]>();
  const spans = new Map<string, { kinds: string[]; a: Point; b: Point }>();
  const keyOf = (a: Point, b: Point) => `${a.round_id}:${fmt(a.value)}>${b.round_id}:${fmt(b.value)}`;
  const count = new Map<string, number>();
  /** A segment from one chain's round to the other's is never drawn. */
  const crosses = (a: Point, b: Point) => breakAt !== null && a.round_id < breakAt && b.round_id >= breakAt;
  for (const s of visible) for (let i = 1; i < s.points.length; i++) {
    if (crosses(s.points[i - 1], s.points[i])) continue;
    const k = keyOf(s.points[i - 1], s.points[i]);
    count.set(k, (count.get(k) ?? 0) + 1);
  }
  for (const s of [...visible].sort((a, b) => slotOf(a.kind) - slotOf(b.kind))) {
    const segs: [Point, Point][] = [];
    for (let i = 1; i < s.points.length; i++) {
      const a = s.points[i - 1];
      const b = s.points[i];
      if (crosses(a, b)) continue;
      const k = keyOf(a, b);
      if ((count.get(k) ?? 0) > 1) {
        const span = spans.get(k) ?? { kinds: [], a, b };
        span.kinds.push(s.kind);
        spans.set(k, span);
      } else segs.push([a, b]);
    }
    own.set(s.kind, segs);
  }
  // chain spans with the same members over consecutive rounds into runs
  const runs: CoincidentRun[] = [];
  for (const sp of [...spans.values()].sort((x, y) => x.a.round_id - y.a.round_id)) {
    const id = sp.kinds.join(" ");
    const run = runs.find((r) => r.kinds.join(" ") === id && r.points[r.points.length - 1].round_id === sp.a.round_id && fmt(r.points[r.points.length - 1].value) === fmt(sp.a.value));
    if (run) run.points.push(sp.b);
    else runs.push({ kinds: sp.kinds, points: [sp.a, sp.b] });
  }
  return { own, runs };
}

/** "M x,y L x,y …": a new M wherever a segment doesn't start where the last one ended. */
function segmentsPath(segs: [Point, Point][], x: (id: number) => number, y: (v: number) => number): string {
  let d = "";
  let end: Point | null = null;
  const at = (p: Point) => `${x(p.round_id).toFixed(1)},${y(p.value).toFixed(1)}`;
  for (const [a, b] of segs) {
    d += end === a ? `L${at(b)}` : `M${at(a)}L${at(b)}`;
    end = b;
  }
  return d;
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

export function IncentiveChart({ series, chains = {} }: { series: Series[]; chains?: Record<number, RoundChain> }) {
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
        body="Incentive is read at the start of the next round: round N's weights show up in incentive one round later. The chart starts with the first one recorded."
      />
    );
  }

  const visible = ordered.filter((s) => !hidden.has(s.kind));
  const switched = chainSwitch(rounds, chains);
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
            // pressed (the table is showing): the accent-soft fill; the label names the way back
            table ? "border-fg-3 bg-accent-soft text-fg-1" : "border-line-strong text-fg-1 hover:border-fg-3 hover:bg-surface-2",
          )}
        >
          {table ? <ChartLine aria-hidden weight="regular" className="size-4" /> : <Table aria-hidden weight="regular" className="size-4" />}
          {table ? "Chart view" : "Table view"}
        </button>
      </div>

      {table ? (
        <SeriesTable series={ordered} rounds={rounds} chains={chains} switched={switched} />
      ) : (
        <div ref={measureRef} className="px-2 pt-4 pb-2 sm:px-4">
          <Plot
            width={width}
            ordered={ordered}
            visible={visible}
            rounds={rounds}
            chains={chains}
            switched={switched}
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
          Incentive read at the start of the next round: round N&apos;s weights show up in incentive one round later. Sybil is
          five hotkeys sending one answer, split five ways: summed into one series.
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
  chains: Record<number, RoundChain>;
  switched: ChainSwitch | null;
  active: number | null;
  setActive: Dispatch<SetStateAction<number | null>>;
  focused: boolean;
  setFocused: (f: boolean) => void;
  announce: boolean;
  setAnnounce: (a: boolean) => void;
};

function Plot({ width, ordered, visible, rounds, chains, switched, active, setActive, focused, setFocused, announce, setAnnounce }: PlotProps) {
  const W = Math.max(280, width);
  const top = M.top + (switched ? SWITCH_BAND : 0);
  const H = (W < 480 ? 240 : 320) + (top - M.top);
  const single = rounds.length === 1;
  const plotH = H - top - M.bottom;
  const max = Math.max(0, ...(visible.length ? visible : ordered).flatMap((s) => s.points.map((p) => p.value)));
  const ticks = niceTicks(max);
  const yMax = ticks[ticks.length - 1];
  const y = (v: number) => top + plotH - (Math.max(0, v) / yMax) * plotH;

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
  const chainName = (id: number) => (chains[id] ? networkLabel(chains[id].network) : null);
  // the switch: a rule at the new chain's first round, its label right of it where that fits
  const sx = switched ? x(switched.at) : 0;
  const toLabel = switched ? `${switched.to} (netuid ${switched.netuid}) →` : "";
  const toFits = sx + 6 + toLabel.length * MONO_CH <= W;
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

  // end markers (the dots of a single round) and crosshair markers: equal shown values merge into
  // one neutral marker; distinct ones keep their colour and are nudged apart (C4)
  const endMark = (s: Series): Mark => {
    const p = s.points[s.points.length - 1];
    return { kind: s.kind, value: p.value, cx: x(p.round_id), cy: y(p.value) };
  };
  const endGroups = coincidentGroups(visible.map(endMark));
  const endYs = placeGroups(endGroups, MIN_SEP);
  const endY = new Map(endGroups.map((g, i) => [g, endYs[i]]));
  const soloEndY = new Map(endGroups.filter((g) => g.length === 1).map((g) => [g[0].kind, endY.get(g)!]));
  const mergedEnds = endGroups.filter((g) => g.length > 1);
  // their labels: stacked at least LABEL_SEP apart above the markers
  const labelYs = placeGroups(
    mergedEnds.map((g) => [{ ...g[0], cy: endY.get(g)! - 10 }]),
    LABEL_SEP,
  );
  const activeMarks: Mark[] =
    activeId === null
      ? []
      : visible.flatMap((s) => {
          const p = s.points.find((q) => q.round_id === activeId);
          return p ? [{ kind: s.kind, value: p.value, cx: ax, cy: y(p.value) }] : [];
        });
  const activeGroups = coincidentGroups(activeMarks);
  const activeYs = placeGroups(activeGroups, MIN_SEP);
  const soloActiveY = new Map(activeGroups.flatMap((g, i) => (g.length === 1 ? [[g[0].kind, activeYs[i]] as const] : [])));

  // M8: spans where kinds read the same are drawn once, neutral and dashed, never in one kind's colour
  const { own, runs } = single ? { own: new Map<string, [Point, Point][]>(), runs: [] as CoincidentRun[] } : coincidentRuns(visible, switched?.at ?? null);
  const endKinds = new Set(mergedEnds.map((g) => g.map((m) => m.kind).join(" ")));
  /** A shared run's label that would print over an end marker's label is left out (narrow charts). */
  const hitsEndLabel = (lx: number, ly: number, text: string) =>
    mergedEnds.some((g, i) => {
      const { cx } = g[0];
      const w = groupLabel(g).length * MONO_CH;
      const from = cx > M.left + plotW * 0.6 ? cx - 10 - w : cx + 10;
      const half = (text.length * MONO_CH) / 2;
      return Math.abs(labelYs[i] - ly) < LABEL_SEP && lx + half > from && lx - half < from + w;
    });

  return (
    <div
      role="group"
      aria-roledescription="chart"
      aria-label={`Incentive by round chart, rounds ${first} to ${last}${switched ? ` (${switched.from} before round ${switched.at}, ${switched.to} from it)` : ""}. Arrow keys move between rounds; the table view lists every value.`}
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
            <text data-y-tick x={M.left - 10} y={y(t)} dy="0.32em" textAnchor="end" fill="var(--text-3)" className="font-mono text-[11px] tabular-nums">
              {fmt(t)}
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

        {/* chain switch: recessive annotation in text tokens, never a series colour */}
        {switched && (
          <g data-chain-switch data-round={switched.at}>
            <line x1={sx} x2={sx} y1={22} y2={top + plotH} stroke="var(--border-strong)" strokeWidth={1} shapeRendering="crispEdges" />
            <text x={toFits ? sx + 6 : W - 2} y={14} textAnchor={toFits ? "start" : "end"} fill="var(--text-2)" className="font-mono text-[11px]">
              {toLabel}
            </text>
            <text x={Math.max(sx - 6, 72)} y={32} textAnchor="end" fill="var(--text-3)" className="font-mono text-[11px]">
              {switched.from}
            </text>
          </g>
        )}

        {/* crosshair under the lines */}
        {activeId !== null && (
          <line
            data-testid="crosshair"
            data-round={activeId}
            x1={ax}
            x2={ax}
            y1={top}
            y2={top + plotH}
            stroke="var(--text-3)"
            strokeWidth={1}
            shapeRendering="crispEdges"
          />
        )}

        {/* shared spans first, so each kind's own colour paints over a junction */}
        {runs.map((r) => (
          <path
            key={`run-${r.kinds.join("-")}-${r.points[0].round_id}`}
            data-coincident-line
            data-kinds={r.kinds.join(" ")}
            d={r.points.map((p, i) => `${i ? "L" : "M"}${x(p.round_id).toFixed(1)},${y(p.value).toFixed(1)}`).join("")}
            fill="none"
            stroke="var(--text-2)"
            strokeWidth={2}
            strokeDasharray="4 4"
            strokeLinejoin="round"
          />
        ))}

        {visible.map((s) => {
          const color = seriesColor(s.kind);
          const pts = s.points;
          const solo = soloEndY.get(s.kind);
          const at = soloActiveY.get(s.kind);
          return (
            <g key={s.kind} data-series={s.kind}>
              {single ? (
                solo !== undefined && (
                  <circle data-dot cx={x(pts[0].round_id)} cy={solo} r={4} fill={color} stroke="var(--surface-1)" strokeWidth={2} />
                )
              ) : (
                <>
                  <path
                    data-line
                    d={segmentsPath(own.get(s.kind) ?? [], x, y)}
                    fill="none"
                    stroke={color}
                    strokeWidth={2}
                    strokeLinejoin="round"
                    strokeLinecap="round"
                  />
                  {solo !== undefined && <circle data-last cx={endMark(s).cx} cy={solo} r={4} fill={color} stroke="var(--surface-1)" strokeWidth={2} />}
                </>
              )}
              {at !== undefined && <circle cx={ax} cy={at} r={5} fill={color} stroke="var(--surface-1)" strokeWidth={2} />}
            </g>
          );
        })}

        {/* a shared run's "N kinds", unless the end marker's label already names the same group */}
        {runs
          .filter((r) => !(r.points[r.points.length - 1].round_id === last && endKinds.has(r.kinds.join(" "))))
          .map((r) => {
            const mid = r.points[Math.floor((r.points.length - 1) / 2)];
            const next = r.points[Math.floor((r.points.length - 1) / 2) + 1] ?? mid;
            const lx = (x(mid.round_id) + x(next.round_id)) / 2;
            const ly = (y(mid.value) + y(next.value)) / 2 - 8;
            const text = `${r.kinds.length} kinds`;
            if (hitsEndLabel(lx, ly, text)) return null;
            return (
              <text
                key={`runlabel-${r.kinds.join("-")}-${r.points[0].round_id}`}
                data-coincident-line-label
                x={lx}
                y={ly}
                textAnchor="middle"
                fill="var(--text-2)"
                {...HALO}
                className="font-mono text-[11px] tabular-nums"
              >
                {text}
              </text>
            );
          })}

        {/* coincident markers: one neutral mark with a text count, never one series' colour */}
        {mergedEnds.map((g, i) => {
          const { cx } = g[0];
          const cy = endY.get(g)!;
          const left = cx > M.left + plotW * 0.6;
          return (
            <g key={`end-${cx}-${cy}`} data-coincident={g.map((m) => m.kind).join(" ")}>
              <circle cx={cx} cy={cy} r={4} fill="var(--text-2)" stroke="var(--surface-1)" strokeWidth={2} />
              <text
                data-coincident-label
                x={left ? cx - 10 : cx + 10}
                y={labelYs[i]}
                textAnchor={left ? "end" : "start"}
                fill="var(--text-2)"
                {...HALO}
                className="font-mono text-[11px] tabular-nums"
              >
                {groupLabel(g)}
              </text>
            </g>
          );
        })}
        {activeGroups.map((g, i) =>
          g.length > 1 ? (
            <circle key={`at-${g[0].cy}`} data-coincident-active cx={g[0].cx} cy={activeYs[i]} r={5} fill="var(--text-2)" stroke="var(--surface-1)" strokeWidth={2} />
          ) : null,
        )}

        {labelled &&
          ends.map((e) => (
            <text key={e.kind} data-end-label x={M.left + plotW + 12} y={e.y} dy="0.32em" fill="var(--text-2)" {...HALO} className="text-[12px]">
              {seriesLabel(e.kind)}
            </text>
          ))}

        {!visible.length && (
          <text x={M.left + plotW / 2} y={top + plotH / 2} textAnchor="middle" fill="var(--text-2)" className="text-[13px]">
            Every series is hidden: pick one in the legend.
          </text>
        )}

        {/* the hit layer: the whole plot, so the pointer only has to be near a round */}
        <rect
          x={M.left - 8}
          y={top}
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
              : "absolute z-10 min-w-44 rounded-control border border-line-strong bg-surface-1 px-3 py-2.5 shadow-popover",
          )}
          style={
            compact ? undefined : {
              // below the chain switch's labels when there are any
              top: 8 + top - M.top,
              ...(ax > W * 0.55 ? { right: `calc(${(100 * (W - ax)) / W}% + 12px)` } : { left: `calc(${(100 * ax) / W}% + 12px)` }),
            }
          }
        >
          <p className="eyebrow mb-1.5">
            Round {shownId}
            {chainName(shownId) && ` · ${chainName(shownId)}`}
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
        {activeId === null || !announce ? "" : `Round ${activeId}${chainName(activeId) ? ` (${chainName(activeId)})` : ""}: ${readout.map((r) => `${seriesLabel(r.kind)} ${fmt(r.value)}`).join(", ")}`}
      </p>
    </div>
  );
}

/* ------------------------------------------------------------------ table view */

type SeriesTableProps = { series: Series[]; rounds: number[]; chains: Record<number, RoundChain>; switched: ChainSwitch | null };

/** A Network column appears when the rounds listed ran on more than one chain. */
function SeriesTable({ series, rounds, chains, switched }: SeriesTableProps) {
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
            {switched && (
              <th scope="col" className="px-4 py-3 text-left text-label font-normal whitespace-nowrap text-fg-2">
                Network
              </th>
            )}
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
              {switched && (
                <td className="px-4 py-2.5 font-mono text-label whitespace-nowrap text-fg-2">
                  {chains[id] ? `${networkLabel(chains[id].network)} · netuid ${chains[id].netuid}` : "—"}
                </td>
              )}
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

/* ------------------------------------------------------------------ notice (M7) */

/**
 * Fewer than two rounds, or every value 0: a compact notice replaces the plot (UI gate 1, M7).
 * With one non-zero round it lists that round's figures, one per kind, in slot order.
 */
export function IncentiveNotice({ text, series }: { text: string; series: Series[] }) {
  const ordered = [...series].sort((a, b) => slotOf(a.kind) - slotOf(b.kind));
  const last = Math.max(...ordered.flatMap((s) => s.points.map((p) => p.round_id)));
  const rows = ordered.flatMap((s) => {
    const p = s.points.find((q) => q.round_id === last);
    return p ? [{ kind: s.kind, value: p.value }] : [];
  });
  const zero = rows.every((r) => r.value === 0);
  return (
    <div data-testid="chart-notice" className="rounded-panel border border-line bg-surface-1 px-5 py-4 motion-safe:animate-fade-in">
      <p className="max-w-[70ch] text-meta text-fg-1">{text}</p>
      {!zero && (
        <ul className="mt-3 flex flex-wrap gap-x-6 gap-y-2">
          {rows.map((r) => (
            <li key={r.kind} className="inline-flex items-center gap-2 text-meta">
              <span aria-hidden className="h-0.5 w-3 shrink-0 rounded-pill" style={{ background: seriesColor(r.kind) }} />
              <span className="text-fg-2">{seriesLabel(r.kind)}</span>
              <span className="font-mono tabular-nums text-fg-1">{fmt(r.value)}</span>
            </li>
          ))}
        </ul>
      )}
      <p className="mt-3 text-label text-fg-3">
        Incentive is read at the start of the next round: round N&apos;s weights show up in incentive one round later.
      </p>
    </div>
  );
}
