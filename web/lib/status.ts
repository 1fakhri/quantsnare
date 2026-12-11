import type { PublicIndex, PublicRound, Scoreboard, VerdictStatus } from "./schema";

/** Subnet thresholds (same as the validator's store.verdict_status). */
export const FLAG_P = 0.6;
export const CLEAN_P = 0.3;

export function statusOf(p: number): "flagged" | "clean" | "uncertain" {
  if (p >= FLAG_P) return "flagged";
  if (p <= CLEAN_P) return "clean";
  return "uncertain";
}

export const STATUS_LABEL: Record<VerdictStatus | "sealed", string> = {
  flagged: "Flagged",
  clean: "Clean",
  uncertain: "Uncertain",
  sealed: "Sealed",
};

/**
 * OpenRouter request fragment that skips every flagged provider.
 *
 * Slugs are OpenRouter endpoint tags such as `deepinfra/fp4`. Checked live on 2026-12-11:
 * `provider.ignore` honours tags (an `order`+`ignore` of `cerebras/fp16` with no fallbacks was
 * refused with "Filter by Ignored Providers removed cerebras/fp16"), so tags are used as-is and a
 * buyer skips only the degraded endpoint, not the provider's other quantizations.
 */
export function ignoreListSnippet(sb: Scoreboard): string {
  const flagged = new Set(
    (sb.verdicts?.payload.verdicts ?? [])
      .filter((v) => statusOf(v.p) === "flagged")
      .map((v) => v.provider_slug),
  );
  return JSON.stringify({ provider: { ignore: [...flagged].sort() } }, null, 2);
}

/** Fixed miner-kind order; it also fixes each kind's data-palette slot (design direction). */
export const KIND_ORDER = ["reference", "always_clean", "copier", "sybil", "lookup"] as const;

export const KIND_LABEL: Record<string, string> = {
  reference: "Reference detector",
  always_clean: "Always-clean",
  copier: "Copier",
  sybil: "Sybil ×5",
  lookup: "Fingerprint lookup",
  external: "External miners",
};

export function kindRank(kind: string): number {
  const i = (KIND_ORDER as readonly string[]).indexOf(kind);
  return i === -1 ? KIND_ORDER.length : i;
}

/**
 * What the UI should call a round.
 * - `failed`: the index lists it as failed (aborted after its commit; no round document).
 * - `did_not_complete`: a stale "sealed" document left behind by a validator restart: its id is
 *   below the newest index round and the index does not list it as sealed. Never "pending".
 * - `missing`: no document and no index entry.
 */
export type RoundPhase = "sealed" | "revealed" | "paused_credit" | "failed" | "did_not_complete" | "missing";

export function roundPhase(id: number, round: PublicRound | null, index: PublicIndex | null): RoundPhase {
  const entry = index?.rounds.find((r) => r.id === id);
  if (entry?.status === "failed") return "failed";
  if (!round) return "missing";
  if (round.status !== "sealed") return round.status;
  const newest = Math.max(-1, ...(index?.rounds.map((r) => r.id) ?? []));
  if (id < newest && entry?.status !== "sealed") return "did_not_complete";
  return "sealed";
}

export const PHASE_LABEL: Record<RoundPhase, string> = {
  sealed: "Verdicts sealed",
  revealed: "Revealed",
  paused_credit: "Paused: audit credit ran out",
  failed: "Round failed",
  did_not_complete: "Round did not complete",
  missing: "No such round",
};
