"use client";

import { Warning } from "@phosphor-icons/react/dist/ssr";
import { useEffect, useState } from "react";
import type { Clock } from "@/lib/board";
import { cn } from "@/lib/cn";
import { LiveDot } from "./LiveDot";
import { RelTime } from "./RelTime";

type RoundClockProps = {
  /** The effective clock (server decision, re-derived on the client by StripPanel). */
  clock: Clock;
  /** The newest round's start (ISO); shown relative on the client, absolute on the server. */
  startedAt?: string;
  /** index.json is older than 2 x round spacing (re-derived on the client). */
  stale: boolean;
  /** Rounds are paused (audit credit): never pulse. */
  paused: boolean;
  /** "Round N" links to the round view (on the scoreboard; not on the round page itself). */
  linkRound?: boolean;
  className?: string;
};

const mmss = (ms: number) => {
  const s = Math.max(0, Math.ceil(ms / 1000));
  return `${String(Math.floor(s / 60)).padStart(2, "0")}:${String(s % 60).padStart(2, "0")}`;
};
const hhmm = (ms: number) => `${new Date(ms).toISOString().slice(11, 16)} UTC`;

/**
 * The round clock pill. The newest round's state is decided server-side (lib/board roundClock);
 * this only counts down to the drand reveal and switches to "revealing…" once it passes. It never
 * fetches: the next server render (revalidation after the reveal ping) brings the revealed round.
 */
export function RoundClock({ clock, startedAt, stale, paused, linkRound = false, className }: RoundClockProps) {
  const revealAtMs = clock.kind === "sealed" ? clock.revealAtMs : null;
  const [now, setNow] = useState<number | null>(null);

  useEffect(() => {
    if (revealAtMs === null) return;
    setNow(Date.now());
    const t = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(t);
  }, [revealAtMs]);

  const live = clock.kind === "sealed" && !paused;
  const round = (id: number) =>
    linkRound ? (
      <a
        href={`/rounds/${id}`}
        data-link="clock"
        className="-my-3.5 inline-flex min-h-11 items-center rounded-control text-fg-1 underline decoration-line-strong underline-offset-4 hover:decoration-fg-2"
      >
        Round {id}
      </a>
    ) : (
      <>Round {id}</>
    );
  let text: React.ReactNode;
  switch (clock.kind) {
    case "none":
      text = "Waiting for round 1";
      break;
    case "sealed": {
      const passed = revealAtMs !== null && now !== null && now >= revealAtMs;
      text = (
        <>
          {round(clock.roundId)} · <span className="max-sm:hidden">verdicts </span>sealed ·{" "}
          {passed ? (
            "revealing…"
          ) : revealAtMs === null ? (
            "reveals after the drand round"
          ) : (
            <>
              <span className="sr-only">reveals at {hhmm(revealAtMs)}</span>
              <span aria-hidden>
                reveals <span className="max-sm:hidden">in </span>
                <span className="tabular-nums text-fg-1">{now === null ? "--:--" : mmss(revealAtMs - now)}</span>
              </span>
            </>
          )}
        </>
      );
      break;
    }
    case "revealed":
      text = (
        <>
          {round(clock.roundId)} · revealed
          {startedAt && (
            <>
              {" · started "}
              <RelTime iso={startedAt} />
            </>
          )}
        </>
      );
      break;
    case "no_reveal":
      text = <>{round(clock.roundId)} · didn&apos;t reveal</>;
      break;
    case "did_not_complete":
      text = <>{round(clock.roundId)} · did not complete</>;
      break;
    case "paused":
      text = <>{round(clock.roundId)} · paused (audit credit)</>;
      break;
  }

  return (
    <p
      aria-live="polite"
      className={cn(
        "inline-flex min-h-8 w-fit flex-wrap items-center gap-x-2 gap-y-1 rounded-pill border border-line bg-surface-1 px-3 py-1 font-mono text-label text-fg-2",
        className,
      )}
    >
      <LiveDot live={live} />
      {/* the sealed countdown stays one line at 390, so the live dot never wraps away from its round
          (UI gate 1 minor); other states may wrap (the pre-hydration "started <ISO time>" is long) */}
      <span className={clock.kind === "sealed" ? "max-sm:whitespace-nowrap" : undefined}>{text}</span>
      {stale && (
        <span className="inline-flex items-center gap-1 text-fg-1">
          <Warning aria-hidden weight="regular" className="size-3.5 text-flagged" />
          data stale
        </span>
      )}
    </p>
  );
}
