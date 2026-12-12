import type { PublicIndex, PublicRound, Scoreboard, VerdictPayload, VerdictStatus } from "./schema";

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

/** Port of the validator's store.is_local_network: "local", or a local chain host. */
const LOCAL_HOSTS = new Set(["chain", "localhost", "127.0.0.1", "0.0.0.0", "host.docker.internal"]);

export function isLocalNetwork(network: string): boolean {
  if (network === "local") return true;
  try {
    return LOCAL_HOSTS.has(new URL(network).hostname.toLowerCase());
  } catch {
    return false;
  }
}

/**
 * OpenRouter request fragment that skips every flagged provider.
 *
 * Uses the signed `status`, never `p`: the validator classifies the unrounded p, then rounds p to
 * 4 places (0.59996 signs as "uncertain" with p 0.6). The signed list is authoritative.
 *
 * Slugs are OpenRouter endpoint tags such as `deepinfra/fp4`. Checked live on 2026-12-11:
 * `provider.ignore` honours tags (an `order`+`ignore` of `cerebras/fp16` with no fallbacks was
 * refused with "Filter by Ignored Providers removed cerebras/fp16"), so tags are used as-is and a
 * buyer skips only the degraded endpoint, not the provider's other quantizations.
 */
export function ignoreListSnippet(sb: Scoreboard): string {
  return JSON.stringify({ provider: { ignore: ignoreSlugs(sb.verdicts?.payload ?? null) } }, null, 2);
}

/** The sorted, unique slugs the signed list marks `flagged` (its signed status, never `p`). */
export function ignoreSlugs(payload: VerdictPayload | null): string[] {
  const flagged = new Set((payload?.verdicts ?? []).filter((v) => v.status === "flagged").map((v) => v.provider_slug));
  return [...flagged].sort();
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
 * What the UI should call a round. Only revealed rounds have a document; every other state comes
 * from the round's index entry.
 * - `failed` / `paused_credit`: aborted rounds (no document).
 * - `sealed`: the newest round, in progress.
 * - `did_not_complete`: a sealed entry below the newest round (left by a restart). Never "pending".
 * - `missing`: not in the index window, or a listed reveal whose document is unavailable.
 */
export type RoundPhase = "sealed" | "revealed" | "paused_credit" | "failed" | "did_not_complete" | "missing";

export function roundPhase(id: number, round: PublicRound | null, index: PublicIndex | null): RoundPhase {
  if (round?.status === "revealed") return "revealed";
  const entry = index?.rounds.find((r) => r.id === id);
  if (!entry || entry.status === "revealed") return "missing";
  if (entry.status !== "sealed") return entry.status;
  const newest = Math.max(...index!.rounds.map((r) => r.id));
  return id < newest ? "did_not_complete" : "sealed";
}

export const PHASE_LABEL: Record<RoundPhase, string> = {
  sealed: "Verdicts sealed",
  revealed: "Revealed",
  paused_credit: "Paused: audit credit ran out",
  failed: "Round failed",
  did_not_complete: "Round did not complete",
  missing: "No such round",
};
