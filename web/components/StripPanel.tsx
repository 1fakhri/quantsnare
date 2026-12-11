"use client";

import { Check, LockSimple, X } from "@phosphor-icons/react/dist/ssr";
import { effectiveClock, isStaleAt, type Clock, type StripModel } from "@/lib/board";
import { STATUS_LABEL } from "@/lib/status";
import { useNow } from "@/lib/useNow";
import { STATUS_LOOK } from "./Chip";
import { EndpointStrip } from "./EndpointStrip";
import { RoundClock } from "./RoundClock";

type StripPanelProps = {
  /** The server's decision at render time. */
  clock: Clock;
  strip: StripModel;
  /** What to show instead if a sealed round turns out not to have revealed (the latest revealed round). */
  fallbackStrip: StripModel | null;
  /** Server render time (ISR may serve this render much later). */
  renderedAtMs: number;
  startedAt?: string;
  updatedAt: string;
  paused: boolean;
};

/**
 * Round clock + note + endpoint strip + legend. The server decides every state at render time;
 * because a cached render can be served long after, the client re-derives "didn't reveal" (15 min
 * past the drand reveal time) and the 4 h data-staleness flag from the embedded timestamps on
 * load and every 30 s. No fetch, no change to the read budget.
 */
export function StripPanel({ clock, strip, fallbackStrip, renderedAtMs, startedAt, updatedAt, paused }: StripPanelProps) {
  const now = useNow();
  const at = now ?? renderedAtMs;
  const live = effectiveClock(clock, at);
  const shown = live.kind === "no_reveal" && clock.kind === "sealed" && fallbackStrip ? fallbackStrip : strip;
  const stale = isStaleAt(updatedAt, at);
  const roles = countRoles(shown);
  const showing = shown.mode === "revealed" ? ` Showing round ${shown.roundId}.` : "";
  const note =
    live.kind === "no_reveal"
      ? `Round ${live.roundId} didn't reveal: the validator may be offline.${showing}`
      : live.kind === "did_not_complete"
        ? `Round ${live.roundId} did not complete.${showing}`
        : null;

  return (
    <>
      <div className="flex flex-wrap items-center justify-between gap-x-4 gap-y-2">
        <RoundClock clock={live} startedAt={startedAt} stale={stale} paused={paused} />
        {roles && (
          <p className="font-mono text-label text-fg-3">
            {roles.target} targets · {roles.control} controls · {roles.plant} plants
          </p>
        )}
      </div>
      {note && <p className="mt-3 rounded-control border border-line-strong bg-surface-2 px-3 py-2 text-meta text-fg-1">{note}</p>}
      <EndpointStrip strip={shown} nowMs={renderedAtMs} className="mt-4" />
      {shown.mode === "sealed" || shown.mode === "revealed" ? <StripLegend /> : null}
    </>
  );
}

function countRoles(strip: StripModel) {
  if (strip.mode !== "revealed") return null;
  const c = { target: 0, control: 0, plant: 0 };
  for (const t of strip.tiles) if (t.state === "revealed" || t.state === "unavailable") c[t.role] += 1;
  return c;
}

function StripLegend() {
  const item = "inline-flex items-center gap-1.5";
  return (
    <ul aria-label="Legend" className="mt-4 flex flex-wrap gap-x-4 gap-y-2 text-label text-fg-3">
      {(["flagged", "uncertain", "clean"] as const).map((s) => {
        const { Icon, mark } = STATUS_LOOK[s];
        return (
          <li key={s} className={item}>
            <Icon aria-hidden weight="regular" className={`size-3.5 ${mark}`} />
            {STATUS_LABEL[s]}
            <span className="font-mono">{s === "flagged" ? "≥ 0.6" : s === "clean" ? "≤ 0.3" : "0.3–0.6"}</span>
          </li>
        );
      })}
      <li className={item}>
        <Check aria-hidden weight="bold" className="size-3 text-fg-1" />
        <X aria-hidden weight="bold" className="size-3 text-fg-1" />
        vs planted truth
      </li>
      <li className={item}>
        <LockSimple aria-hidden weight="regular" className="size-3.5" />
        sealed
      </li>
    </ul>
  );
}
