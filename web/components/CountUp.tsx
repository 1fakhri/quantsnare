"use client";

import { animate } from "framer-motion";
import { useEffect, useRef } from "react";
import { isRecentReveal } from "@/lib/board";
import { pct } from "@/lib/format";

const SEEN_KEY = "qs:countup-seen";

/** pct: "90%"; count: a whole number (the hero fraction's numerator). */
type Kind = "pct" | "count";
const show = (v: number, kind: Kind) => (kind === "count" ? String(Math.round(v)) : pct(v));

/**
 * A number that counts up (600 ms), gated like the reveal flip: only within 15 min of the round's
 * reveal (re-checked on the visitor's clock), once per browser, never under reduced motion.
 * Otherwise it is just the final value, so an old round never flashes 90% -> 0% -> 90%. The server
 * render carries the final value (correct without JS).
 */
export function CountUp({
  value,
  revealedAtMs = null,
  kind = "pct",
  className,
}: {
  value: number;
  revealedAtMs?: number | null;
  kind?: Kind;
  className?: string;
}) {
  const ref = useRef<HTMLSpanElement>(null);

  useEffect(() => {
    const el = ref.current;
    if (!el || !isRecentReveal(revealedAtMs, Date.now())) return;
    if (window.matchMedia("(prefers-reduced-motion: reduce)").matches) return;
    try {
      if (localStorage.getItem(SEEN_KEY) === String(revealedAtMs)) return;
    } catch {
      /* storage blocked: count on every view of a fresh reveal */
    }
    const controls = animate(0, value, {
      duration: 0.6,
      ease: [0.16, 1, 0.3, 1],
      onUpdate: (v) => {
        el.textContent = show(v, kind);
      },
      onComplete: () => {
        el.textContent = show(value, kind);
        // marked seen only once it finished: StrictMode's mount-unmount-mount never freezes it
        try {
          localStorage.setItem(SEEN_KEY, String(revealedAtMs));
        } catch {
          /* ignore */
        }
      },
    });
    return () => {
      controls.stop();
      el.textContent = show(value, kind);
    };
  }, [value, revealedAtMs, kind]);

  return (
    <span ref={ref} className={className}>
      {show(value, kind)}
    </span>
  );
}
