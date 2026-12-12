/**
 * Pure derivations for /miners (Task 14): series identity (colour and label follow the miner
 * kind, in the design direction's fixed slot order), the data-driven headline sentence, the
 * per-miner table over the lookback, and the y-axis ticks.
 */
import { pct } from "./format";
import type { PublicIndex, RevealedRound, Series } from "./schema";
import { FLAG_P, KIND_ORDER } from "./status";

/** Data-palette slots 1-6 (design direction). Never reordered by rank or by what the data holds. */
export const SERIES_KINDS = [...KIND_ORDER, "external"] as const;
export type SeriesKind = (typeof SERIES_KINDS)[number];

/** A kind outside the five demo kinds is an external miner. */
export function normalizeKind(kind: string): SeriesKind {
  return (SERIES_KINDS as readonly string[]).includes(kind) ? (kind as SeriesKind) : "external";
}

const COLOR: Record<SeriesKind, string> = {
  reference: "var(--data-reference)",
  always_clean: "var(--data-always-clean)",
  copier: "var(--data-copier)",
  sybil: "var(--data-sybil)",
  lookup: "var(--data-lookup)",
  external: "var(--data-external)",
};

const LABEL: Record<SeriesKind, string> = {
  reference: "Reference detector",
  always_clean: "Always-clean",
  copier: "Copier",
  sybil: "Sybil ×5 (summed)",
  lookup: "Fingerprint lookup",
  external: "External miners",
};

export const seriesColor = (kind: string) => COLOR[normalizeKind(kind)];
export const seriesLabel = (kind: string) => LABEL[normalizeKind(kind)];
export const slotOf = (kind: string) => SERIES_KINDS.indexOf(normalizeKind(kind));

/**
 * index.json `incentive` as series in slot order, points by round. Unknown kinds fold into one
 * "external" series, summed per round. Lagged: point {round_id: N} was read at the start of N + 1.
 */
export function incentiveSeries(index: PublicIndex): Series[] {
  const byKind = new Map<SeriesKind, Map<number, number>>();
  for (const [raw, points] of Object.entries(index.incentive)) {
    const kind = normalizeKind(raw);
    const acc = byKind.get(kind) ?? new Map<number, number>();
    for (const p of points) acc.set(p.round_id, (acc.get(p.round_id) ?? 0) + p.value);
    byKind.set(kind, acc);
  }
  return [...byKind.entries()]
    .sort(([a], [b]) => slotOf(a) - slotOf(b))
    .map(([kind, acc]) => ({
      kind,
      points: [...acc.entries()].sort(([a], [b]) => a - b).map(([round_id, value]) => ({ round_id, value })),
    }));
}

/* ------------------------------------------------------------------ headline */

export type IncentiveHeadline = { roundId: number; allZero: boolean; text: string };

/** "a", "a and b", "a, b and c" */
const joinAnd = (xs: string[]) => (xs.length < 2 ? xs.join("") : `${xs.slice(0, -1).join(", ")} and ${xs.at(-1)}`);

/** The adversary trio, in the order the claim names them. */
const GAMERS: { kind: SeriesKind; name: string }[] = [
  { kind: "copier", name: "copier" },
  { kind: "lookup", name: "lookup" },
  { kind: "always_clean", name: "always-clean" },
];

/**
 * One sentence from the last recorded round's shares. It names only kinds that have a value at
 * that round, and claims no earner when everything reads 0.
 */
export function incentiveHeadline(series: Series[]): IncentiveHeadline | null {
  const ids = series.flatMap((s) => s.points.map((p) => p.round_id));
  if (!ids.length) return null;
  const roundId = Math.max(...ids);
  const at = new Map<SeriesKind, number>();
  for (const s of series) {
    const p = s.points.find((x) => x.round_id === roundId);
    if (p) at.set(normalizeKind(s.kind), Math.max(0, p.value));
  }
  const total = [...at.values()].reduce((a, b) => a + b, 0);
  const lead = `After round ${roundId}, `;
  if (total <= 0) {
    return { roundId, allZero: true, text: `${lead}every miner kind reads 0 incentive: validator weights aren't applied on-chain yet.` };
  }
  const share = (k: SeriesKind) => pct((100 * (at.get(k) ?? 0)) / total);
  const clauses: string[] = [];
  let named: SeriesKind[];
  if (at.has("reference")) {
    clauses.push(`the reference detector earns ${share("reference")} of incentive`);
    named = ["reference"];
  } else {
    const top = [...at.entries()].sort((a, b) => b[1] - a[1] || slotOf(a[0]) - slotOf(b[0]))[0][0];
    const name = top === "sybil" ? "the Sybil hotkeys" : top === "external" ? "external miners" : LABEL[top].toLowerCase();
    const verb = top === "sybil" || top === "external" ? "earn" : "earns";
    clauses.push(`${name} ${verb} the largest share, ${share(top)} of incentive`);
    named = [top];
  }
  const gamers = GAMERS.filter((g) => at.has(g.kind) && !named.includes(g.kind));
  if (gamers.length) {
    const sum = gamers.reduce((a, g) => a + (at.get(g.kind) ?? 0), 0);
    const verb = gamers.length > 1 ? "together earn" : "earns";
    clauses.push(`${joinAnd(gamers.map((g) => g.name))} ${verb} ${pct((100 * sum) / total)}`);
  }
  if (at.has("sybil") && !named.includes("sybil")) clauses.push(`the Sybil hotkeys together earn ${share("sybil")}`);
  if (at.has("external") && !named.includes("external")) clauses.push(`external miners earn ${share("external")}`);
  return { roundId, allZero: false, text: `${lead}${clauses.join("; ")}.` };
}

/* ------------------------------------------------------------------ per-miner table */

export type MinerStat = {
  hotkey: string;
  uid: number;
  kind: SeriesKind;
  /** Rounds in the lookback this hotkey appears in. */
  rounds: number;
  meanScore: number;
  /** Round score in its newest round of the lookback. */
  lastScore: number;
  /** From its newest round; null when that document predates the field. */
  ema: number | null;
  /**
   * Its weight from the newest round in the lookback that set weights (published weights sum > 0).
   * A round whose weights all read 0 skipped set_weights (rate limit, chain error, nothing earned):
   * the chain still holds the earlier weights, so that round's 0 isn't the miner's weight.
   * null when no round in the lookback set weights (or the documents predate the field).
   */
  weight: number | null;
  /** The round `weight` comes from; null with it. */
  weightRound: number | null;
  /** Share of available plants with P >= 0.6 (a missing P is not flagged); null with no plant. */
  plantAccuracy: number | null;
  /** Share of available controls with P >= 0.6; null with no control. */
  falseAccusationRate: number | null;
};

/** Per-hotkey figures over the given revealed rounds (any order); rows in slot order, then uid. */
export function minerStats(rounds: RevealedRound[]): MinerStat[] {
  type Acc = MinerStat & { scoreSum: number; plants: number; caught: number; controls: number; accused: number };
  const acc = new Map<string, Acc>();
  for (const round of [...rounds].sort((a, b) => a.id - b.id)) {
    const live = round.plan.endpoints.filter((e) => !round.unavailable.includes(e.label));
    const plants = live.filter((e) => e.role === "plant").map((e) => e.label);
    const controls = live.filter((e) => e.role === "control").map((e) => e.label);
    const weightsSet = round.miners.reduce((t, m) => t + (m.weight ?? 0), 0) > 0;
    const flagged = (v: Record<string, number>, label: string) => typeof v[label] === "number" && v[label] >= FLAG_P;
    for (const m of round.miners) {
      const a: Acc = acc.get(m.hotkey) ?? {
        hotkey: m.hotkey, uid: m.uid, kind: "external", rounds: 0, meanScore: 0, lastScore: 0, ema: null, weight: null, weightRound: null,
        plantAccuracy: null, falseAccusationRate: null, scoreSum: 0, plants: 0, caught: 0, controls: 0, accused: 0,
      };
      // newest round wins for identity and the "last" figures (rounds run oldest -> newest)
      a.uid = m.uid;
      a.kind = normalizeKind(m.kind);
      a.rounds += 1;
      a.scoreSum += m.score;
      a.lastScore = m.score;
      a.ema = m.ema ?? null;
      if (weightsSet && m.weight !== undefined) {
        a.weight = m.weight;
        a.weightRound = round.id;
      }
      a.plants += plants.length;
      a.caught += plants.filter((l) => flagged(m.verdicts, l)).length;
      a.controls += controls.length;
      a.accused += controls.filter((l) => flagged(m.verdicts, l)).length;
      acc.set(m.hotkey, a);
    }
  }
  return [...acc.values()]
    .map(({ scoreSum, plants, caught, controls, accused, ...m }) => ({
      ...m,
      meanScore: scoreSum / m.rounds,
      plantAccuracy: plants ? caught / plants : null,
      falseAccusationRate: controls ? accused / controls : null,
    }))
    .sort((a, b) => slotOf(a.kind) - slotOf(b.kind) || a.uid - b.uid);
}

/* ------------------------------------------------------------------ axis */

/** 0 to a clean max in about 4 steps of 1, 2, 2.5 or 5 x 10^k. A max of 0 gets 0..1. */
export function niceTicks(max: number, target = 4): number[] {
  const top = max > 0 ? max : 1;
  const raw = top / target;
  const mag = 10 ** Math.floor(Math.log10(raw));
  const step = [1, 2, 2.5, 5, 10].map((f) => f * mag).find((s) => s >= raw - 1e-12)!;
  const n = Math.ceil(top / step - 1e-9);
  const digits = Math.max(0, -Math.floor(Math.log10(step)) + 2);
  return Array.from({ length: n + 1 }, (_, i) => Number((i * step).toFixed(digits)));
}
