/**
 * Runtime schemas and types for the public Blob documents the validator writes
 * (subnet/quantsnare/store.py is the source of truth for every field name).
 *
 * Types are inferred from the zod schemas so the two never drift. Every fetched document is
 * parsed with these; anything that does not match becomes null in lib/data.ts.
 */
import { z } from "zod";

const RoundId = z.number().int().nonnegative();
const Probability = z.number().min(0).max(1);
const Hex64 = z.string().regex(/^[0-9a-f]{64}$/);
const Timestamp = z.string().min(1);

export const HeadlineSchema = z.object({
  caught_pct: z.number(),
  false_accusation_pct: z.number(),
  n_plants: z.number().int().nonnegative(),
  n_controls: z.number().int().nonnegative(),
});

/* ---------------------------------------------------------------- index.json */

export const IndexStatusSchema = z.enum(["running", "paused_credit", "local_chain"]);
export const EntryStatusSchema = z.enum(["sealed", "revealed", "paused_credit", "failed"]);

/**
 * A round in progress lives only here (Task 11 ruling B): the seal-time index write embeds its
 * sealed details. rounds/<id>.json exists only once the round is revealed.
 */
const SealedEntrySchema = z.object({
  id: RoundId,
  status: z.literal("sealed"),
  started_at: Timestamp,
  plan_hash: Hex64.nullable().optional(),
  plan_commit_block: z.number().int().nonnegative().nullable().optional(),
  reveal_drand_round: z.number().int().nonnegative().optional(),
  validator_ss58: z.string().optional(),
  labels: z.array(z.string()).optional(),
  sealed_sha256: z.record(z.string(), Hex64).optional(),
});

const RevealedEntrySchema = z.object({
  id: RoundId,
  status: z.literal("revealed"),
  started_at: Timestamp,
  headline: HeadlineSchema.nullable().optional(),
  cost_usd: z.number().nonnegative().optional(),
  no_valid_verdicts: z.literal(true).optional(),
});

/** paused_credit / failed: aborted rounds; no round document exists for them. */
const AbortedEntrySchema = z.object({
  id: RoundId,
  status: z.enum(["paused_credit", "failed"]),
  started_at: Timestamp,
  /** Why it failed, when the validator says (lib/failedReason.ts has the wording). Anything odd reads as absent. */
  reason: z.string().optional().catch(undefined),
});

const IndexEntrySchema = z.discriminatedUnion("status", [
  SealedEntrySchema,
  RevealedEntrySchema,
  AbortedEntrySchema,
]);

const IncentivePointSchema = z.object({ round_id: RoundId, value: z.number() });

export const IndexSchema = z.object({
  status: IndexStatusSchema,
  network: z.string(),
  netuid: z.number().int().nonnegative(),
  /** Latest round with valid verdicts; a round with no opened verdict leaves it unchanged. */
  headline: HeadlineSchema.nullable(),
  updated_at: Timestamp,
  /** Last 50 rounds, newest first. */
  rounds: z.array(IndexEntrySchema),
  /** incentive[kind]: chain incentive summed per miner kind, read one round late. */
  incentive: z.record(z.string(), z.array(IncentivePointSchema)),
  /**
   * The subnet's metagraph hotkeys at the latest seal or reveal (Task 15): the buyer API admits
   * these callers. Absent on indexes written before the field existed (then only the demo hotkey).
   */
  registered_hotkeys: z.array(z.string()).optional(),
});

/* ---------------------------------------------------------------- rounds/<id>.json */

/*
 * The writer now publishes rounds/<id>.json only at reveal. The sealed and paused variants stay
 * for documents written before that change (and a lagging CDN copy): they are strict, so a
 * pre-reveal document carrying `plan` (or anything else) is rejected.
 */

/** The pre-reveal keys, exactly. */
const preRevealShape = {
  id: RoundId,
  network: z.string(),
  netuid: z.number().int().nonnegative(),
  validator_ss58: z.string(),
  started_at: Timestamp,
  plan_hash: Hex64.nullable(),
  plan_commit_block: z.number().int().nonnegative().nullable(),
  reveal_drand_round: z.number().int().nonnegative(),
  labels: z.array(z.string()),
  sealed_sha256: z.record(z.string(), Hex64),
};

const SealedRoundSchema = z.strictObject({ ...preRevealShape, status: z.literal("sealed") });
const PausedRoundSchema = z.strictObject({ ...preRevealShape, status: z.literal("paused_credit") });

// Loose objects keep unknown keys, so the plan stays byte-for-byte what was hashed
// (Task 13 recomputes the plan hash in the browser).
const EndpointSchema = z.looseObject({
  label: z.string(),
  provider_slug: z.string(),
  declared_quant: z.string(),
  role: z.enum(["target", "control", "plant"]),
  family: z.string().nullable(),
  params: z.record(z.string(), z.union([z.number().int(), z.string()])).nullable(),
});

export const PlanSchema = z.looseObject({
  round_id: RoundId,
  model: z.string(),
  endpoints: z.array(EndpointSchema),
  nonce_hex: z.string(),
});

/** Validator spend cap per round (security review L-1): a fixed budget per unique probe set. */
const SpendSchema = z.object({
  per_set_cap: z.number().nonnegative(),
  round_cap: z.number().nonnegative(),
  sets_total: z.number().int().nonnegative(),
  sets_probed: z.number().int().nonnegative(),
  sets_refused_calls: z.number().int().nonnegative(),
});

/**
 * Pre-round provider health check: endpoints checked, and those left out of this round's draw.
 * `reference`: the reference endpoint the round actually used, the stand-in when the usual one
 * failed its check (absent on rounds written before it; the UI then names REFERENCE_SLUG).
 */
const HealthSchema = z.object({
  checked: z.number().int().nonnegative(),
  dropped: z.array(z.string()),
  reference: z.string().optional(),
});

const MinerSchema = z
  .object({
    hotkey: z.string(),
    uid: z.number().int().nonnegative(),
    kind: z.string(),
    verdicts: z.record(z.string(), Probability),
    /** Required, except on an unprobed miner (the validator writes 0 there; a missing one reads 0). */
    score: z.number().optional(),
    /** The hotkey's EMA after this round (Task 14; absent on older documents: shown as "—"). */
    ema: z.number().nonnegative().optional(),
    /** The normalized weight set this round, 0 when weights were skipped (Task 14; optional likewise). */
    weight: z.number().nonnegative().optional(),
    /**
     * The miner's probe set was not picked this round (spend cap rotation): not probed, not scored
     * (score 0 here), EMA untouched. The UI shows "—" ("not probed this round") and /miners leaves
     * the round out of that miner's figures.
     */
    unprobed: z.literal(true).optional(),
  })
  .refine((m) => m.unprobed === true || typeof m.score === "number", { message: "score is required unless unprobed", path: ["score"] })
  .transform((m) => ({ ...m, score: m.score ?? 0 }));

const RevealedRoundSchema = z.object({
  ...preRevealShape,
  status: z.literal("revealed"),
  plan: PlanSchema,
  /**
   * The exact canonical_json(plan) string whose sha256 is plan_hash (Task 13; absent on older
   * documents). lib/data.ts replaces `plan` with its parsed form, so what is shown is what was hashed.
   */
  plan_canonical: z.string().optional(),
  unavailable: z.array(z.string()),
  miners: z.array(MinerSchema),
  real_target_verdicts: z.record(z.string(), Probability),
  /**
   * null when nothing was measured, never "caught 0%": with no_valid_verdicts: true no sealed verdict
   * opened; without it, every planted endpoint was unavailable (miners were still scored on controls).
   */
  headline: HeadlineSchema.nullable(),
  no_valid_verdicts: z.literal(true).optional(),
  cost_usd: z.number().nonnegative(),
  /** Spend cap accounting (absent on rounds written before it). */
  spend: SpendSchema.optional(),
  /** Pre-round provider health check (absent on rounds written before it). */
  health: HealthSchema.optional(),
});

export const RoundSchema = z.discriminatedUnion("status", [
  SealedRoundSchema,
  PausedRoundSchema,
  RevealedRoundSchema,
]);

/* ---------------------------------------------------------------- verdicts/latest.json */

export const VerdictStatusSchema = z.enum(["flagged", "clean", "uncertain"]);

export const SignedEnvelopeSchema = z.object({
  payload_json: z.string(),
  signature_hex: z.string().regex(/^[0-9a-f]+$/),
  validator_ss58: z.string(),
});

export const VerdictPayloadSchema = z.object({
  model: z.string(),
  round_id: RoundId,
  generated_at: Timestamp,
  verdicts: z.array(
    z.object({ provider_slug: z.string(), p: Probability, status: VerdictStatusSchema }),
  ),
});

/* ---------------------------------------------------------------- types */

export type Headline = z.infer<typeof HeadlineSchema>;
export type IndexStatus = z.infer<typeof IndexStatusSchema>;
export type EntryStatus = z.infer<typeof EntryStatusSchema>;
export type IndexEntry = z.infer<typeof IndexEntrySchema>;
export type SealedEntry = z.infer<typeof SealedEntrySchema>;
export type PublicIndex = z.infer<typeof IndexSchema>;
export type SealedRound = z.infer<typeof SealedRoundSchema>;
export type PausedRound = z.infer<typeof PausedRoundSchema>;
export type RevealedRound = z.infer<typeof RevealedRoundSchema>;
export type RoundPlan = z.infer<typeof PlanSchema>;
/** Discriminated on `status`; only the revealed variant has a `plan`. */
export type PublicRound = z.infer<typeof RoundSchema>;
export type VerdictStatus = z.infer<typeof VerdictStatusSchema>;
export type VerdictPayload = z.infer<typeof VerdictPayloadSchema>;

/** verdicts/latest.json, with the signed payload parsed. `payloadJson` is kept verbatim for signature checks. */
export type SignedVerdictList = {
  payloadJson: string;
  signatureHex: string;
  validatorSs58: string;
  payload: VerdictPayload;
};

export type Scoreboard = {
  index: PublicIndex;
  status: IndexStatus;
  /** The validator runs on a local chain (status local_chain, or a local `network` even while
   * paused): the UI must show the disclosure badge, always. */
  localChain: boolean;
  /** Headline of the latest round with valid verdicts (null before the first one). */
  headline: Headline | null;
  /** Newest revealed round (never a failed one), or null before the first reveal. */
  latestRevealed: RevealedRound | null;
  /** The newest round, when it is sealed (in progress): details from its index entry. */
  inProgress: SealedEntry | null;
  /** The newest revealed round has no headline (no verdict opened, or no plant was available). */
  noHeadline: boolean;
  /** The signed buyer list, or null when missing or malformed. */
  verdicts: SignedVerdictList | null;
};

/**
 * Chain incentive per miner kind. Lagged: point {round_id: N} is read at the START of round
 * N + 1, because round N's commit-reveal weights need a reveal and an epoch to show up.
 */
export type Series = { kind: string; points: { round_id: number; value: number }[] };

/** The chain a round ran on, from its own document. */
export type RoundChain = { network: string; netuid: number };
