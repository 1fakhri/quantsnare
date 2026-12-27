/**
 * Pure derivations for the round view (/rounds/[id], Task 13 rulings). Server-side, except the
 * timeline's time-dependent state, which takes `nowMs` from the caller.
 */
import { REPO_URL } from "./repo";
import { isSs58, shQuote } from "./shell";
import { costPerVerdict, networkVerdicts, REVEAL_GRACE_MS, truthOutcome, weightsReported, type Role } from "./board";
import { drandRoundTimeMs } from "./drand";
import type { RevealedRound, SealedEntry, VerdictStatus } from "./schema";
import { isLocalNetwork, KIND_LABEL, statusOf } from "./status";

/**
 * The five documented mutation families (subnet/quantsnare/mutations.py). Any other family is the
 * withheld plugin's: its name is never hard-coded here, so a rotated withheld family is still tagged.
 */
export const DOCUMENTED_FAMILIES: readonly string[] = [
  "system_prompt",
  "truncate_context",
  "sampling",
  "sibling_swap",
  "sibling_dilution",
];

export const isWithheldFamily = (family: string | null): boolean => family !== null && !DOCUMENTED_FAMILIES.includes(family);

/* ------------------------------------------------------------------ matrix */

/**
 * A verdict against planted truth: a plant is caught when flagged, a control cleared when clean.
 * An uncertain verdict counts as wrong for both ("hedged", shown with its own icon). Targets have
 * no planted truth.
 */
export type Truth = "correct" | "wrong" | "hedged" | null;

export function truthOf(role: Role, p: number | null): Truth {
  if (p === null) return null;
  const s = statusOf(p);
  // the one truth rule is board.ts truthOutcome; the matrix only tells a hedge from a miss
  return s === "uncertain" && role !== "target" ? "hedged" : truthOutcome(role, s);
}

/** Column groups in the order the rulings fix; unknown kinds are external miners. */
export const MATRIX_KIND_ORDER = ["reference", "sybil", "copier", "lookup", "always_clean", "external"] as const;
const groupOf = (kind: string) => ((MATRIX_KIND_ORDER as readonly string[]).includes(kind) ? kind : "external");

/** `unprobed`: the miner's probe set wasn't picked this round (spend cap rotation): no answers, not scored. */
export type MatrixColumn = { hotkey: string; uid: number; kind: string; score: number; unprobed: boolean };
export type MatrixGroup = { kind: string; label: string; columns: MatrixColumn[] };
export type MatrixCell = { p: number | null; status: VerdictStatus | null; truth: Truth };
export type MatrixRow = {
  label: string;
  provider: string;
  declared: string;
  role: Role;
  family: string | null;
  params: string;
  withheld: boolean;
  /** The endpoint errored or timed out this round: excluded from scoring. */
  unavailable: boolean;
  cells: MatrixCell[];
  network: MatrixCell & { agreement: number };
};
export type RevealedMatrix = { roundId: number; groups: MatrixGroup[]; rows: MatrixRow[] };
export type SealedMatrix = { labels: string[]; hotkeys: string[] };

/** "temperature_milli=1089 · top_p_milli=754" (every key; the full values are in the readout). */
export function formatParams(params: Record<string, unknown> | null | undefined): string {
  return params ? Object.entries(params).map(([k, v]) => `${k}=${v}`).join(" · ") : "";
}

export function revealedMatrix(round: RevealedRound): RevealedMatrix {
  const groups: MatrixGroup[] = MATRIX_KIND_ORDER.map((kind) => ({
    kind,
    label: KIND_LABEL[kind] ?? kind,
    columns: round.miners
      .filter((m) => groupOf(m.kind) === kind)
      .sort((a, b) => a.uid - b.uid)
      .map(({ hotkey, uid, kind, score, unprobed }) => ({ hotkey, uid, kind, score, unprobed: unprobed === true })),
  })).filter((g) => g.columns.length > 0);
  const columns = groups.flatMap((g) => g.columns);
  const minerBy = new Map(round.miners.map((m) => [m.hotkey, m]));
  const nv = networkVerdicts(round);

  const rows = [...round.plan.endpoints]
    .sort((a, b) => a.label.localeCompare(b.label))
    .map((ep): MatrixRow => {
      const unavailable = round.unavailable.includes(ep.label);
      const cell = (p: number | null): MatrixCell => ({
        p,
        status: p === null ? null : statusOf(p),
        truth: unavailable ? null : truthOf(ep.role, p),
      });
      const v = nv[ep.label];
      return {
        label: ep.label,
        provider: ep.provider_slug,
        declared: ep.declared_quant,
        role: ep.role,
        family: ep.family,
        params: formatParams(ep.params),
        withheld: isWithheldFamily(ep.family),
        unavailable,
        cells: columns.map((c) => {
          const p = minerBy.get(c.hotkey)?.verdicts[ep.label];
          return cell(typeof p === "number" ? p : null);
        }),
        network: { ...cell(v && typeof v.p === "number" ? v.p : null), agreement: v?.agreement ?? 0 },
      };
    });
  return { roundId: round.id, groups, rows };
}

/**
 * The Sybil group can show as one "Sybil ×5" column (below md) only when every Sybil hotkey sent
 * the same answer for every endpoint; otherwise each keeps its column.
 */
export function sybilsCollapsible(m: RevealedMatrix): boolean {
  let start = 0;
  for (const g of m.groups) {
    if (g.kind === "sybil") {
      if (g.columns.length < 2) return false;
      return m.rows.every((r) => {
        const ps = r.cells.slice(start, start + g.columns.length).map((c) => c.p);
        return ps.every((p) => p === ps[0]);
      });
    }
    start += g.columns.length;
  }
  return false;
}

/** Before the reveal: the labels and the hotkeys that sealed a verdict vector, nothing else. */
export function sealedMatrix(labels: string[], sealedSha256: Record<string, string> | undefined): SealedMatrix {
  return { labels: [...labels].sort(), hotkeys: Object.keys(sealedSha256 ?? {}).sort() };
}

/* ------------------------------------------------------------------ timeline */

/** inferred: derived, not reported (a hollow, dashed node, never a solid ✓). */
export type StepState = "done" | "inferred" | "current" | "pending" | "failed" | "skipped";
export type TimelineStep = {
  key: "committed" | "probing" | "sealed" | "revealed" | "weights";
  title: string;
  state: StepState;
  detail: string | null;
  /** A block number to link on a public explorer. */
  block?: number | null;
  /** When the step happened (the drand reveal), for an absolute time. */
  atMs?: number | null;
  /** Not read from chain: derived from the round's scores (the scoreboard does the same). */
  inferred?: boolean;
};

const TITLES = { committed: "Committed", probing: "Probing", sealed: "Sealed", revealed: "Revealed", weights: "Weights" } as const;
const sealedCount = (s: Record<string, string> | undefined) => {
  const n = Object.keys(s ?? {}).length;
  return `${n} sealed verdict${n === 1 ? "" : "s"}`;
};

export function revealedTimeline(round: RevealedRound): TimelineStep[] {
  const scoring = round.miners.some((m) => m.score > 0);
  const n = round.labels.length;
  return [
    { key: "committed", title: TITLES.committed, state: "done", detail: round.plan_commit_block != null ? `block ${round.plan_commit_block}` : null, block: round.plan_commit_block },
    { key: "probing", title: TITLES.probing, state: "done", detail: `${n - round.unavailable.length} of ${n} endpoints answered` },
    { key: "sealed", title: TITLES.sealed, state: "done", detail: sealedCount(round.sealed_sha256) },
    { key: "revealed", title: TITLES.revealed, state: "done", detail: `drand round ${round.reveal_drand_round}`, atMs: drandRoundTimeMs(round.reveal_drand_round) },
    weightsReported(round)
      ? { key: "weights", title: "Weights set (validator-reported)", state: "done", detail: "from the round document's miner weights" }
      : scoring
        ? { key: "weights", title: "Weights computed", state: "inferred", detail: "from round scores above 0 · not read from the chain", inferred: true }
        : { key: "weights", title: TITLES.weights, state: "skipped", detail: "no scoring miner, so no weights", inferred: true },
  ];
}

/** A round in progress, from its index entry. Past the reveal grace it didn't reveal. */
export function sealedTimeline(entry: SealedEntry, nowMs: number): TimelineStep[] {
  const revealAtMs = entry.reveal_drand_round != null ? drandRoundTimeMs(entry.reveal_drand_round) : null;
  const missed = revealAtMs !== null && nowMs > revealAtMs + REVEAL_GRACE_MS;
  const block = entry.plan_commit_block ?? null;
  return [
    { key: "committed", title: TITLES.committed, state: "done", detail: block !== null ? `block ${block}` : null, block },
    { key: "probing", title: TITLES.probing, state: "done", detail: `${entry.labels?.length || 20} endpoints probed` },
    { key: "sealed", title: TITLES.sealed, state: missed ? "done" : "current", detail: sealedCount(entry.sealed_sha256) },
    {
      key: "revealed",
      title: TITLES.revealed,
      state: missed ? "failed" : "pending",
      detail: entry.reveal_drand_round != null ? `drand round ${entry.reveal_drand_round}` : null,
      atMs: revealAtMs,
    },
    { key: "weights", title: TITLES.weights, state: "pending", detail: "after the reveal", inferred: true },
  ];
}

/* ------------------------------------------------------------------ chain */

const TESTNET_HOSTS = new Set(["test.finney.opentensor.ai"]);

function chainOf(network: string): "testnet" | "mainnet" | "local" | "other" {
  if (network === "test") return "testnet";
  if (network === "finney") return "mainnet";
  if (isLocalNetwork(network)) return "local";
  try {
    return TESTNET_HOSTS.has(new URL(network).hostname) ? "testnet" : "other";
  } catch {
    return "other";
  }
}

/** A public block explorer link, on testnet (and mainnet) only: a local chain has none. */
export function explorerBlockUrl(network: string, block: number | null | undefined): string | null {
  if (block == null) return null;
  const chain = chainOf(network);
  if (chain === "testnet") return `https://test.taostats.io/block/${block}`;
  if (chain === "mainnet") return `https://taostats.io/block/${block}`;
  return null;
}

/** The subnet's taostats page (the README's link format), on testnet only. */
export function explorerSubnetUrl(network: string, netuid: number): string | null {
  return chainOf(network) === "testnet" ? `https://test.taostats.io/subnets/${netuid}` : null;
}

export function networkLabel(network: string): string {
  return { testnet: "testnet", mainnet: "mainnet", local: "local chain", other: network }[chainOf(network)];
}

/**
 * The CLI check a judge runs against the chain (it reads the commitment at the commit block). Null
 * when the validator key isn't SS58: there is then no command to show.
 */
export const verifyCommand = (roundId: number, validatorSs58: string): string | null =>
  isSs58(validatorSs58)
    ? `quantsnare verify --round ${shQuote(String(roundId))} --validator ${shQuote(validatorSs58)}`
    : null;

/**
 * The same check, runnable from anywhere: the package isn't on PyPI, so uvx installs it from the
 * public repo. `verify` audits the round document, so the document never picks the chain endpoint:
 * only "test" and "finney" map to their own hard-coded values, a local chain sets none (only its
 * operator can reach it, so the pages show the command read-only), and anything else gets no command.
 */
export function uvxVerifyCommand(network: string, roundId: number, validatorSs58: string): string | null {
  const command = verifyCommand(roundId, validatorSs58);
  const env = isLocalNetwork(network)
    ? ""
    : network === "test"
      ? `QS_NETWORK=${shQuote("test")} `
      : network === "finney"
        ? `QS_NETWORK=${shQuote("finney")} `
        : null;
  return command === null || env === null ? null : `${env}uvx --from "git+${REPO_URL}#subdirectory=subnet" ${command}`;
}

/**
 * What the client VerifyHash gets (it crosses into the RSC payload): the exact plan_canonical
 * bytes when the document has them, else the plan to re-serialize. Never both, so the plan's
 * bytes aren't sent twice (Task 13 review, minor 4).
 */
export function verifySource(round: RevealedRound): { planCanonical: string | null; plan: unknown } {
  const planCanonical = round.plan_canonical ?? null;
  return { planCanonical, plan: planCanonical === null ? round.plan : null };
}

/* ------------------------------------------------------------------ cost */

export type CostFigures = {
  usd: number;
  verdicts: number;
  perVerdict: number | null;
  queried: number;
  scored: number;
  /** Real targets planned but unavailable this round (no verdict from them). */
  targetsUnavailable: number;
  /** Miners whose probe set wasn't picked this round (not queried, not scored). */
  unprobed: number;
  /** The validator's spend-cap accounting, when the document carries it. */
  spend: NonNullable<RevealedRound["spend"]> | null;
};

/** $ per verdict uses the scoreboard's formula: cost over real-provider verdicts. */
export function costFigures(round: RevealedRound): CostFigures {
  return {
    usd: round.cost_usd,
    verdicts: Object.keys(round.real_target_verdicts).length,
    perVerdict: costPerVerdict(round),
    queried: round.miners.filter((m) => !m.unprobed).length,
    scored: round.miners.filter((m) => m.score > 0).length,
    targetsUnavailable: round.plan.endpoints.filter((e) => e.role === "target" && round.unavailable.includes(e.label)).length,
    unprobed: round.miners.filter((m) => m.unprobed).length,
    spend: round.spend ?? null,
  };
}
