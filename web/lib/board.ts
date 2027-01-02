/**
 * Pure derivations for the scoreboard (Task 12 rulings). Server-side: every time-dependent
 * decision takes `nowMs` from the caller, so the page decides staleness without client polling.
 */
import { drandRoundTimeMs } from "./drand";
import { failedReasonWords } from "./failedReason";
import type {
  Headline,
  IndexEntry,
  PublicIndex,
  RevealedRound,
  Scoreboard,
  SealedEntry,
  VerdictStatus,
} from "./schema";
import { KIND_LABEL, kindRank, statusOf } from "./status";

export type RevealedEntry = Extract<IndexEntry, { status: "revealed" }>;
export type Role = "target" | "control" | "plant";

/** Round spacing on testnet (QS_ROUND_SECONDS, RUNBOOK.md §8): data older than twice this is stale. */
export const ROUND_SPACING_MS = 6 * 3600_000;
export const STALE_AFTER_HOURS = (2 * ROUND_SPACING_MS) / 3600_000;
/** A sealed round this long past its reveal time didn't reveal (validator stopped, write cap). */
export const REVEAL_GRACE_MS = 15 * 60_000;
/** The reveal flip and the hero count-up play only this soon after a reveal (design direction). */
export const REVEAL_FLIP_WINDOW_MS = 15 * 60_000;

/** True while a reveal is fresh enough to animate. Re-checked on the client: ISR may serve an old render. */
export function isRecentReveal(revealedAtMs: number | null, nowMs: number): boolean {
  return revealedAtMs !== null && nowMs - revealedAtMs < REVEAL_FLIP_WINDOW_MS;
}
/** The spec's reference endpoint: always a control, declared fp16 ("BF16" class). */
export const REFERENCE_SLUG = "cerebras/fp16";
export const DEFAULT_LABELS = Array.from({ length: 20 }, (_, i) => `ep-${String(i + 1).padStart(2, "0")}`);

const newestFirst = (index: PublicIndex) => [...index.rounds].sort((a, b) => b.id - a.id);
const revealedEntries = (index: PublicIndex) =>
  newestFirst(index).filter((r): r is RevealedEntry => r.status === "revealed");

/* ------------------------------------------------------------------ hero */

export type HeroFigures = { entry: RevealedEntry & { headline: Headline }; fallbackFrom: number | null };

/**
 * The latest revealed round with a valid headline. A newer revealed round with `headline: null`
 * (nothing measured) is never shown as 0%: the hero falls back and names it in `fallbackFrom`.
 */
export function heroFigures(index: PublicIndex, ids: ReadonlySet<number>): HeroFigures | null {
  const revealed = revealedEntries(index).filter((r) => ids.has(r.id));
  const valid = revealed.find((r): r is RevealedEntry & { headline: Headline } => !!r.headline);
  if (!valid) return null;
  const newest = revealed[0];
  return { entry: valid, fallbackFrom: newest.id !== valid.id ? newest.id : null };
}

/** Plants caught out of planted, from a headline (the hero shows a fraction, not a % of a small n). */
export function caughtCount(h: Headline): { caught: number; of: number } {
  return { caught: Math.round((h.caught_pct * h.n_plants) / 100), of: h.n_plants };
}

export type Pooled = {
  caughtPct: number;
  falseAccusationPct: number;
  rounds: number;
  /** Pooled plants caught and planted, for the "27/30" form. */
  caught: number;
  plants: number;
};

/**
 * caught = Σ(caught·n_plants)/Σn_plants; false = Σ(false·n_controls)/Σn_controls, over the valid
 * rounds among `ids` (lib/scope.ts decides which chain's).
 */
export function pooledHeadline(index: PublicIndex, ids: ReadonlySet<number>): Pooled | null {
  const valid = revealedEntries(index).flatMap((r) => (r.headline && ids.has(r.id) ? [r.headline] : []));
  if (!valid.length) return null;
  let caught = 0, plants = 0, accused = 0, controls = 0, caughtN = 0;
  for (const h of valid) {
    caughtN += caughtCount(h).caught;
    caught += h.caught_pct * h.n_plants;
    plants += h.n_plants;
    accused += h.false_accusation_pct * h.n_controls;
    controls += h.n_controls;
  }
  return {
    caughtPct: plants ? caught / plants : 0,
    falseAccusationPct: controls ? accused / controls : 0,
    rounds: valid.length,
    caught: caughtN,
    plants,
  };
}

/* ------------------------------------------------------------------ product truth (UI gate 1, B2) */

/**
 * Controls are known-clean: they must serve the reference-grade model, so they come only from
 * endpoints declaring one of these (the plan generator enforces it from the next round on).
 */
export const CONTROL_QUANTS: readonly string[] = ["fp16", "bf16", "fp8"];

export type OffGradeControls = { roundId: number; controls: { slug: string; declared: string }[] };

/**
 * Controls in a revealed round that declare anything but fp16/bf16/fp8 (fp4, unknown): drawn as
 * "known-clean" though they aren't reference grade. Computed from the plan, never hard-coded to a
 * round. Unavailable controls were never scored, so they are left out; one entry per slug.
 */
export function offGradeControls(round: RevealedRound): OffGradeControls | null {
  const seen = new Set<string>();
  const controls: OffGradeControls["controls"] = [];
  for (const e of [...round.plan.endpoints].sort((a, b) => a.label.localeCompare(b.label))) {
    if (e.role !== "control" || round.unavailable.includes(e.label)) continue;
    if (CONTROL_QUANTS.includes(e.declared_quant.toLowerCase()) || seen.has(e.provider_slug)) continue;
    seen.add(e.provider_slug);
    controls.push({ slug: e.provider_slug, declared: e.declared_quant });
  }
  return controls.length ? { roundId: round.id, controls } : null;
}

export type RoleCounts = Record<Role, { planned: number; unavailable: number }>;

/** Endpoints per role in the plan, and how many of them were unavailable (not scored). */
export function roleCounts(round: RevealedRound): RoleCounts {
  const c: RoleCounts = {
    target: { planned: 0, unavailable: 0 },
    control: { planned: 0, unavailable: 0 },
    plant: { planned: 0, unavailable: 0 },
  };
  for (const e of round.plan.endpoints) {
    c[e.role].planned += 1;
    if (round.unavailable.includes(e.label)) c[e.role].unavailable += 1;
  }
  return c;
}

/** Did the validator report setting weights this round? Only a weight sum above 0 says so. */
export function weightsReported(round: RevealedRound): boolean {
  return round.miners.reduce((s, m) => s + (m.weight ?? 0), 0) > 0;
}

/** $ per verdict: the round's API cost over the real-provider verdicts it produced. */
export function costPerVerdict(round: RevealedRound): number | null {
  const n = Object.keys(round.real_target_verdicts).length;
  return n ? round.cost_usd / n : null;
}

/* ------------------------------------------------------------------ network verdicts */

export type NetworkVerdict = {
  /** Score-weighted mean p over scoring miners (score > 0) that gave a p; null if none did. */
  p: number | null;
  status: VerdictStatus | "unavailable" | null;
  /** How many scoring miners gave a p. */
  agreement: number;
};

const clamp01 = (x: number) => Math.min(1, Math.max(0, x));

/** The same rule as the validator's headline (scoring._weighted_p with round scores). */
export function networkVerdicts(round: RevealedRound): Record<string, NetworkVerdict> {
  const scoring = round.miners.filter((m) => m.score > 0);
  const out: Record<string, NetworkVerdict> = {};
  const labels = new Set([...round.labels, ...round.plan.endpoints.map((e) => e.label)]);
  for (const label of labels) {
    if (round.unavailable.includes(label)) {
      out[label] = { p: null, status: "unavailable", agreement: 0 };
      continue;
    }
    let num = 0, den = 0, n = 0;
    for (const m of scoring) {
      const p = m.verdicts[label];
      if (typeof p !== "number") continue;
      num += m.score * clamp01(p);
      den += m.score;
      n += 1;
    }
    const p = den ? num / den : null;
    out[label] = { p, status: p === null ? null : statusOf(p), agreement: n };
  }
  return out;
}

/** Plants should be flagged, controls clean; targets have no planted truth. */
export function truthOutcome(role: Role, status: NetworkVerdict["status"]): "correct" | "wrong" | null {
  if (role === "target" || status === null || status === "unavailable") return null;
  if (role === "plant") return status === "flagged" ? "correct" : "wrong";
  return status === "clean" ? "correct" : "wrong";
}

/* ------------------------------------------------------------------ round clock + strip */

export type Clock =
  | { kind: "none" }
  | { kind: "sealed"; roundId: number; revealAtMs: number | null }
  | { kind: "no_reveal"; roundId: number }
  /** `why`: a few words of ours for a known failure reason (the raw reason never reaches the client). */
  | { kind: "did_not_complete"; roundId: number; why?: string }
  | { kind: "paused"; roundId: number }
  | { kind: "revealed"; roundId: number; startedAt: string };

/** What the newest round is doing, decided server-side at render time. */
export function roundClock(sb: Scoreboard, nowMs: number): Clock {
  const newest = newestFirst(sb.index)[0];
  if (!newest) return { kind: "none" };
  switch (newest.status) {
    case "sealed": {
      const revealAtMs = newest.reveal_drand_round != null ? drandRoundTimeMs(newest.reveal_drand_round) : null;
      if (revealAtMs !== null && nowMs > revealAtMs + REVEAL_GRACE_MS) return { kind: "no_reveal", roundId: newest.id };
      return { kind: "sealed", roundId: newest.id, revealAtMs };
    }
    case "revealed":
      return { kind: "revealed", roundId: newest.id, startedAt: newest.started_at };
    case "paused_credit":
      return { kind: "paused", roundId: newest.id };
    case "failed": {
      const why = failedReasonWords(newest.reason)?.short;
      return { kind: "did_not_complete", roundId: newest.id, ...(why && { why }) };
    }
  }
}

export type Tile =
  | { label: string; state: "sealed" }
  /** A revealed round whose plan doesn't list this label (odd data). */
  | { label: string; state: "nodata" }
  | { label: string; state: "unavailable"; provider: string; role: Role }
  | {
      label: string;
      state: "revealed";
      provider: string;
      role: Role;
      p: number | null;
      status: VerdictStatus | null;
      truth: "correct" | "wrong" | null;
    };

export type StripModel = {
  /** missing: the index lists a revealed round but its document can't be read right now. */
  mode: "sealed" | "revealed" | "empty" | "missing";
  roundId: number | null;
  tiles: Tile[];
  /** When the shown round revealed (drand time); gates the flip. */
  revealedAtMs?: number;
};

const sealedTiles = (labels: string[]): Tile[] => [...labels].sort().map((label) => ({ label, state: "sealed" }));

export function stripModel(sb: Scoreboard, clock: Clock): StripModel {
  if (clock.kind === "sealed") {
    const entry = sb.index.rounds.find((r): r is SealedEntry => r.id === clock.roundId && r.status === "sealed");
    const labels = entry?.labels?.length ? entry.labels : DEFAULT_LABELS;
    return { mode: "sealed", roundId: clock.roundId, tiles: sealedTiles(labels) };
  }
  const round = sb.latestRevealed;
  if (!round) {
    const listed = revealedEntries(sb.index)[0];
    return listed
      ? { mode: "missing", roundId: listed.id, tiles: sealedTiles(DEFAULT_LABELS) }
      : { mode: "empty", roundId: null, tiles: sealedTiles(DEFAULT_LABELS) };
  }
  const nv = networkVerdicts(round);
  const byLabel = new Map(round.plan.endpoints.map((e) => [e.label, e]));
  const tiles = [...round.labels].sort().map((label): Tile => {
    const ep = byLabel.get(label);
    if (!ep) return { label, state: "nodata" };
    if (round.unavailable.includes(label)) return { label, state: "unavailable", provider: ep.provider_slug, role: ep.role };
    const v = nv[label];
    const status = v.status === "unavailable" ? null : v.status;
    return { label, state: "revealed", provider: ep.provider_slug, role: ep.role, p: v.p, status, truth: truthOutcome(ep.role, status) };
  });
  return { mode: "revealed", roundId: round.id, tiles, revealedAtMs: drandRoundTimeMs(round.reveal_drand_round) };
}

/**
 * The server decided the clock at render time; ISR can serve that render much later. The client
 * re-derives "didn't reveal" from the embedded reveal time on load (no fetch).
 */
export function effectiveClock(clock: Clock, nowMs: number): Clock {
  if (clock.kind === "sealed" && clock.revealAtMs !== null && nowMs > clock.revealAtMs + REVEAL_GRACE_MS) {
    return { kind: "no_reveal", roundId: clock.roundId };
  }
  return clock;
}

/** updated_at older than 2 x round spacing (12 h). */
export function isStaleAt(updatedAt: string, nowMs: number): boolean {
  const t = Date.parse(updatedAt);
  return Number.isFinite(t) && nowMs - t > 2 * ROUND_SPACING_MS;
}

export const indexIsStale = (index: PublicIndex, nowMs: number): boolean => isStaleAt(index.updated_at, nowMs);

/* ------------------------------------------------------------------ tables */

export type MinerP = { kind: string; hotkey: string; p: number; score: number };
export type VerdictRow = {
  slug: string;
  p: number;
  /** The signed status (authoritative; p is rounded after classification). */
  status: VerdictStatus;
  declared: string | null;
  /** Miners whose own P lands in the signed status's band, of every miner queried that round. */
  agreement: { n: number; of: number } | null;
  auditedAt: string | null;
  miners: MinerP[];
};

/**
 * Rows of the signed verdicts/latest.json, enriched from the round it was signed for: the latest
 * revealed round, or `signedRound` when the list is from an older one (a newer round opened no
 * valid verdict).
 */
export function verdictRows(sb: Scoreboard, signedRound: RevealedRound | null = null): VerdictRow[] {
  const payload = sb.verdicts?.payload;
  if (!payload) return [];
  const round = [sb.latestRevealed, signedRound].find((r) => r?.id === payload.round_id) ?? null;
  return [...payload.verdicts]
    .sort((a, b) => b.p - a.p || a.provider_slug.localeCompare(b.provider_slug))
    .map((v) => {
      const targets = round?.plan.endpoints.filter((e) => e.role === "target" && e.provider_slug === v.provider_slug) ?? [];
      const declared =
        targets[0]?.declared_quant ?? round?.plan.endpoints.find((e) => e.provider_slug === v.provider_slug)?.declared_quant ?? null;
      const labels = targets.map((e) => e.label);
      const gave = (m: { verdicts: Record<string, number> }) => labels.filter((l) => typeof m.verdicts[l] === "number");
      const miners: MinerP[] = (round?.miners ?? [])
        .filter((m) => gave(m).length > 0)
        .map((m) => {
          const ps = gave(m).map((l) => m.verdicts[l]);
          return { kind: m.kind, hotkey: m.hotkey, p: ps.reduce((a, b) => a + b, 0) / ps.length, score: m.score };
        })
        .sort((a, b) => b.score - a.score || kindRank(a.kind) - kindRank(b.kind));
      return {
        slug: v.provider_slug,
        p: v.p,
        status: v.status,
        declared,
        agreement:
          round && labels.length
            ? { n: miners.filter((m) => statusOf(m.p) === v.status).length, of: round.miners.filter((m) => !m.unprobed).length }
            : null,
        auditedAt: round?.started_at ?? null,
        miners,
      };
    });
}

export type KnownTruthRow = { slug: string; declared: string; p: number; status: VerdictStatus; flagged: boolean };

/**
 * Declared-fp4 targets with the network verdict (the validator's real_target_verdicts, which use
 * the same score-weighted rule). An honest fp4 declaration audited against the model's "BF16"
 * claim should be flagged. Targets without a verdict (unavailable) are left out, never faked.
 */
export function knownTruthRows(round: RevealedRound): KnownTruthRow[] {
  const seen = new Set<string>();
  const rows: KnownTruthRow[] = [];
  for (const e of round.plan.endpoints) {
    if (e.role !== "target" || !/fp4/i.test(e.declared_quant) || seen.has(e.provider_slug)) continue;
    seen.add(e.provider_slug);
    const p = round.real_target_verdicts[e.provider_slug];
    if (typeof p !== "number") continue;
    const status = statusOf(p);
    rows.push({ slug: e.provider_slug, declared: e.declared_quant, p, status, flagged: status === "flagged" });
  }
  return rows;
}

/** The signed list's highest P that isn't flagged: the closest call when nothing is flagged. */
export function closestCall(rows: VerdictRow[]): { slug: string; p: number; status: VerdictStatus } | null {
  const best = rows.filter((r) => r.status !== "flagged").sort((a, b) => b.p - a.p)[0];
  return best ? { slug: best.slug, p: best.p, status: best.status } : null;
}

/* ------------------------------------------------------------------ incentive preview */

export type IncentiveShares = { roundId: number; rows: { kind: string; label: string; share: number }[] };

/**
 * Each kind's share of the incentive at the last recorded round among `ids` (lagged one round).
 * null: nothing recorded. No rows: recorded, and 0 for every kind.
 */
export function incentiveShares(index: PublicIndex, ids: ReadonlySet<number>): IncentiveShares | null {
  const entries = Object.entries(index.incentive).map(([kind, pts]) => [kind, pts.filter((p) => ids.has(p.round_id))] as const);
  const recorded = entries.flatMap(([, pts]) => pts.map((p) => p.round_id));
  if (!recorded.length) return null;
  const roundId = Math.max(...recorded);
  const values = entries
    .map(([kind, pts]) => ({ kind, value: pts.find((p) => p.round_id === roundId)?.value ?? 0 }))
    .sort((a, b) => kindRank(a.kind) - kindRank(b.kind) || a.kind.localeCompare(b.kind));
  const total = values.reduce((s, v) => s + Math.max(0, v.value), 0);
  if (total <= 0) return { roundId, rows: [] };
  return {
    roundId,
    rows: values.map((v) => ({ kind: v.kind, label: KIND_LABEL[v.kind] ?? v.kind, share: Math.max(0, v.value) / total })),
  };
}

/* ------------------------------------------------------------------ how-it-works rail */

export type RailValues = {
  roundId: number;
  planHash: string | null;
  commitBlock: number | null;
  /** "18 of 20" endpoints answered (revealed rounds only). */
  answered: { n: number; of: number } | null;
  sealedMiners: number | null;
  revealDrandRound: number | null;
  /**
   * set: the validator reported weights (miners[].weight sum > 0); computed: some miner scored, so
   * weights follow, but nothing reports them set; none: no scoring miner; pending: not revealed yet.
   */
  weights: "set" | "computed" | "none" | "pending";
};

/** Live values for the 5-step rail: the round in progress if any, else the latest revealed one. */
export function railValues(sb: Scoreboard, clock: Clock): RailValues | null {
  if (clock.kind === "sealed") {
    const e = sb.index.rounds.find((r): r is SealedEntry => r.id === clock.roundId && r.status === "sealed");
    if (e) {
      return {
        roundId: e.id,
        planHash: e.plan_hash ?? null,
        commitBlock: e.plan_commit_block ?? null,
        answered: null,
        sealedMiners: e.sealed_sha256 ? Object.keys(e.sealed_sha256).length : null,
        revealDrandRound: e.reveal_drand_round ?? null,
        weights: "pending",
      };
    }
  }
  const r = sb.latestRevealed;
  if (!r) return null;
  return {
    roundId: r.id,
    planHash: r.plan_hash,
    commitBlock: r.plan_commit_block,
    answered: { n: r.labels.length - r.unavailable.length, of: r.labels.length },
    sealedMiners: Object.keys(r.sealed_sha256).length,
    revealDrandRound: r.reveal_drand_round,
    weights: weightsReported(r) ? "set" : r.miners.some((m) => m.score > 0) ? "computed" : "none",
  };
}
