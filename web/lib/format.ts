/** Display formatting shared by server and client components (pure, no Date.now()). */
import { CLEAN_P, FLAG_P, statusOf } from "./status";

/** Whole percentages without decimals, else one decimal. */
export function pct(n: number): string {
  const r = Math.round(n * 10) / 10;
  return `${Number.isInteger(r) ? r.toFixed(0) : r.toFixed(1)}%`;
}

const trim = (s: string) => (s.includes(".") ? s.replace(/0+$/, "").replace(/\.$/, "") : s);

/** Under $0.01: 4 significant digits ($0.006129, $0.0049); under $1: 4 decimals; else cents. */
export function usd(n: number): string {
  if (n === 0) return "$0";
  if (n < 0.01) return `$${trim(n.toPrecision(4))}`;
  if (n < 1) return `$${trim(n.toFixed(4))}`;
  return `$${n.toFixed(2)}`;
}

/**
 * A headline money figure: 2 significant digits under $0.01 ($0.0061), else as usd(). Six decimals is
 * precision theatre in a headline; the exact figure goes in the footnote (usd()).
 */
export function usdCompact(n: number): string {
  if (n > 0 && n < 0.01) return `$${trim(n.toPrecision(2))}`;
  return usd(n);
}

/** Compact relative time: "just now", "5 min ago", "3 h ago", "3 d ago"; "—" for an unparseable time. */
export function relTime(iso: string, nowMs: number): string {
  const t = Date.parse(iso);
  if (!Number.isFinite(t)) return "—";
  const s = Math.max(0, Math.round((nowMs - t) / 1000));
  if (s < 60) return "just now";
  if (s < 3600) return `${Math.floor(s / 60)} min ago`;
  if (s < 86400) return `${Math.floor(s / 3600)} h ago`;
  return `${Math.floor(s / 86400)} d ago`;
}

/** "2026-12-11 07:18 UTC" */
export function utc(iso: string): string {
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? iso : `${d.toISOString().slice(0, 10)} ${d.toISOString().slice(11, 16)} UTC`;
}

/** ss58 hotkeys: first 6, last 3. */
export const shortKey = (ss58: string) => (ss58.length > 12 ? `${ss58.slice(0, 6)}…${ss58.slice(-3)}` : ss58);

/** sha256 hex: first 8, last 4. */
export const shortHash = (hex: string) => (hex.length > 16 ? `${hex.slice(0, 8)}…${hex.slice(-4)}` : hex);

/** "qwen/qwen3.8-27b" -> "Qwen3.8-27B" */
export function modelDisplayName(model: string): string {
  const name = model.split("/").pop() ?? model;
  return name.replace(/^./, (c) => c.toUpperCase()).replace(/-(\d+)b$/i, "-$1B");
}

/**
 * P(degraded) for display: two decimals, more only when rounding would land on the other side of
 * a status threshold (0.5998 is "Uncertain", so it must never read "0.60"). `status` defaults to
 * the threshold rule; pass the signed status when there is one.
 */
export function formatP(p: number, status: "flagged" | "clean" | "uncertain" = statusOf(p)): string {
  for (const d of [2, 3, 4]) {
    const s = p.toFixed(d);
    if (statusOf(Number(s)) === status) return s;
  }
  // No precision resolves it (the signed p is rounded after classification, e.g. 0.59996 signs
  // "uncertain" with p 0.6): show the side of the threshold the status is on.
  const rank = { clean: 0, uncertain: 1, flagged: 2 } as const;
  if (rank[statusOf(p)] > rank[status]) return status === "clean" ? `≤${CLEAN_P.toFixed(4)}` : `<${FLAG_P.toFixed(4)}`;
  return status === "flagged" ? `≥${FLAG_P.toFixed(4)}` : `>${CLEAN_P.toFixed(4)}`;
}

/**
 * When formatP needs more than 2 decimals (0.599), the threshold it sits beside ("< 0.6"), so a
 * 3-decimal value among 2-decimal ones reads as deliberate. null for an ordinary value.
 */
export function thresholdNote(p: number, status: "flagged" | "clean" | "uncertain" = statusOf(p)): string | null {
  const s = formatP(p, status);
  const decimals = /\.(\d+)$/.exec(s)?.[1].length ?? 0;
  if (decimals <= 2) return null;
  if (status === "flagged") return `≥ ${FLAG_P}`;
  if (status === "clean") return `≤ ${CLEAN_P}`;
  return p >= (FLAG_P + CLEAN_P) / 2 ? `< ${FLAG_P}` : `> ${CLEAN_P}`;
}
