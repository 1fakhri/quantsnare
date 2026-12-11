import { useEffect, useState } from "react";

/**
 * The visitor's clock, for client components only: null during the server render and hydration
 * (so markup matches), then Date.now(), refreshed every `intervalMs`. Never fetches anything.
 */
export function useNow(intervalMs = 30_000): number | null {
  const [now, setNow] = useState<number | null>(null);
  useEffect(() => {
    setNow(Date.now());
    const t = setInterval(() => setNow(Date.now()), intervalMs);
    return () => clearInterval(t);
  }, [intervalMs]);
  return now;
}
