"use client";

import { animate } from "framer-motion";
import { useEffect, useRef } from "react";
import { isRecentReveal } from "@/lib/board";
import { pct } from "@/lib/format";

const SEEN_KEY = "qs:countup-seen";

/**
 * A percentage that counts up (600 ms), gated like the reveal flip: only within 15 min of the
 * round's reveal (re-checked on the visitor's clock), once per browser, never under reduced motion.
 * Otherwise it is just the final value, so an old round never flashes 90% -> 0% -> 90%. The server
 * render carries the final value (correct without JS).
 */
export function CountUp({ value, revealedAtMs = null, className }: { value: number; revealedAtMs?: number | null; className?: string }) {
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
        el.textContent = pct(v);
      },
      onComplete: () => {
        el.textContent = pct(value);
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
      el.textContent = pct(value);
    };
  }, [value, revealedAtMs]);

  return (
    <span ref={ref} className={className}>
      {pct(value)}
    </span>
  );
}
