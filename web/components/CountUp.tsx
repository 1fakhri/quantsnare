"use client";

import { animate } from "framer-motion";
import { useEffect, useRef } from "react";
import { pct } from "@/lib/format";

/**
 * A percentage that counts up once on first paint (600 ms). The server render and the first client
 * render both carry the final value (no hydration mismatch, correct without JS); under
 * prefers-reduced-motion it never animates.
 */
export function CountUp({ value, className }: { value: number; className?: string }) {
  const ref = useRef<HTMLSpanElement>(null);

  useEffect(() => {
    const el = ref.current;
    if (!el || window.matchMedia("(prefers-reduced-motion: reduce)").matches) return;
    const controls = animate(0, value, {
      duration: 0.6,
      ease: [0.16, 1, 0.3, 1],
      onUpdate: (v) => {
        el.textContent = pct(v);
      },
      onComplete: () => {
        el.textContent = pct(value);
      },
    });
    return () => controls.stop();
  }, [value]);

  return (
    <span ref={ref} className={className}>
      {pct(value)}
    </span>
  );
}
