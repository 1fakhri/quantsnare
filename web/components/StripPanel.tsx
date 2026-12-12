"use client";

import { Check, LockSimple, PauseCircle, X } from "@phosphor-icons/react/dist/ssr";
import { effectiveClock, isStaleAt, type Clock, type StripModel } from "@/lib/board";
import { thresholdNote } from "@/lib/format";
import { STATUS_LABEL } from "@/lib/status";
import { useNow } from "@/lib/useNow";
import { STATUS_LOOK } from "./Chip";
import { CONTROL_DEFINITION } from "./ControlNotice";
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
 *
 * A paused newest round (UI gate 1, M14) never heads the tiles of the round they show: the pill
 * names the revealed round on screen, a separate chip names the paused one, and an inline notice
 * says which is shown (the same pattern as "didn't reveal").
 */
export function StripPanel({ clock, strip, fallbackStrip, renderedAtMs, startedAt, updatedAt, paused }: StripPanelProps) {
  const now = useNow();
  const at = now ?? renderedAtMs;
  const live = effectiveClock(clock, at);
  const shown = live.kind === "no_reveal" && clock.kind === "sealed" && fallbackStrip ? fallbackStrip : strip;
  const stale = isStaleAt(updatedAt, at);
  const roles = countRoles(shown);
  const pausedOver = live.kind === "paused" && shown.mode === "revealed" && shown.roundId !== null ? live.roundId : null;
  const pill: Clock =
    pausedOver !== null && shown.roundId !== null ? { kind: "revealed", roundId: shown.roundId, startedAt: "" } : live;
  const showing = shown.mode === "revealed" ? ` Showing round ${shown.roundId}.` : "";
  const note =
    live.kind === "no_reveal"
      ? `Round ${live.roundId} didn't reveal: the validator may be offline.${showing}`
      : live.kind === "did_not_complete"
        ? `Round ${live.roundId} did not complete.${showing}`
        : pausedOver !== null
          ? `Round ${pausedOver} paused before reveal.${showing}`
          : null;
  const oddP = shown.tiles.some((t) => t.state === "revealed" && t.p !== null && t.status && thresholdNote(t.p, t.status));

  return (
    <>
      <div className="flex flex-wrap items-center justify-between gap-x-4 gap-y-2">
        <span className="flex flex-wrap items-center gap-2">
          <RoundClock
            clock={pill}
            startedAt={pausedOver !== null ? undefined : startedAt}
            stale={stale}
            paused={paused}
            linkRound
          />
          {pausedOver !== null && (
            <span className="inline-flex min-h-8 items-center gap-1.5 rounded-pill border border-dashed border-line-strong px-3 font-mono text-label text-fg-2">
              <PauseCircle aria-hidden weight="regular" className="size-3.5" />
              Round {pausedOver} paused
            </span>
          )}
        </span>
        {roles && (
          <p className="font-mono text-label text-fg-3">
            {roles.target} targets · {roles.control} controls · {roles.plant} plants
          </p>
        )}
      </div>
      {note && <p className="mt-3 rounded-control border border-line-strong bg-surface-2 px-3 py-2 text-meta text-fg-1">{note}</p>}
      <EndpointStrip strip={shown} className="mt-4" />
      {shown.mode === "revealed" && <StripLegend oddP={oddP} />}
      {shown.mode === "sealed" && <SealedLegend />}
      {shown.mode === "revealed" && shown.roundId !== null && (
        <a
          href={`/rounds/${shown.roundId}`}
          data-link="full-round"
          className="-mx-2 mt-3 inline-flex min-h-11 w-fit items-center gap-1.5 rounded-control px-2 text-meta text-fg-1 underline decoration-line-strong underline-offset-4 hover:decoration-fg-2"
        >
          Full round {shown.roundId} →
        </a>
      )}
    </>
  );
}

function countRoles(strip: StripModel) {
  if (strip.mode !== "revealed") return null;
  const c = { target: 0, control: 0, plant: 0 };
  for (const t of strip.tiles) if (t.state === "revealed" || t.state === "unavailable") c[t.role] += 1;
  return c;
}

const ITEM = "inline-flex items-center gap-1.5";

/** Revealed tiles only: the verdict bands, the truth marks and what a control is (UI gate 1, B2). */
function StripLegend({ oddP }: { oddP: boolean }) {
  return (
    <div className="mt-4 flex flex-col gap-2">
      <ul aria-label="Legend" className="flex flex-wrap gap-x-4 gap-y-2 text-label text-fg-3">
        {(["flagged", "uncertain", "clean"] as const).map((s) => {
          const { Icon, mark } = STATUS_LOOK[s];
          return (
            <li key={s} className={ITEM}>
              <Icon aria-hidden weight="regular" className={`size-3.5 ${mark}`} />
              {STATUS_LABEL[s]}
              <span className="font-mono">{s === "flagged" ? "≥ 0.6" : s === "clean" ? "≤ 0.3" : "0.3–0.6"}</span>
            </li>
          );
        })}
        <li className={ITEM}>
          <Check aria-hidden weight="bold" className="size-3 text-fg-1" />
          <X aria-hidden weight="bold" className="size-3 text-fg-1" />
          vs planted truth
        </li>
        {oddP && (
          <li className={ITEM}>
            <span className="font-mono">0.599 &lt; 0.6</span>: extra decimals keep a value on its side of a threshold
          </li>
        )}
      </ul>
      <p className="font-mono text-label text-fg-3">{CONTROL_DEFINITION}</p>
    </div>
  );
}

/** Every tile sealed: no verdict legend under tiles that carry no verdict. */
function SealedLegend() {
  return (
    <ul aria-label="Legend" className="mt-4 flex flex-wrap gap-x-4 gap-y-2 text-label text-fg-3">
      <li className={ITEM}>
        <LockSimple aria-hidden weight="regular" className="size-3.5" />
        sealed: verdicts open at the drand reveal
      </li>
    </ul>
  );
}
