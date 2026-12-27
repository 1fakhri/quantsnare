/**
 * Pure derivations for /miners (Task 14): series identity (colour and label follow the miner
 * kind, in the design direction's fixed slot order), the data-driven headline sentence, the
 * per-miner table over the lookback, and the y-axis ticks.
 */
import { networkLabel } from "./round";
import { sameChain } from "./scope";
import type { PublicIndex, RevealedRound, RoundChain, Series } from "./schema";
import { FLAG_P, KIND_LABEL, KIND_ORDER } from "./status";

/**
 * Incentive is always a percentage with 1 decimal (UI gate 1, M10): the headline, the y-axis, the
 * tooltip, the table view, the scoreboard bars and the per-miner weights. One unit, one precision.
 */
export const incentivePct = (v: number) => `${(Math.max(0, v) * 100).toFixed(1)}%`;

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

/** One name per kind everywhere (status.ts KIND_LABEL); the Sybil series says what it sums. */
const LABEL: Record<SeriesKind, string> = {
  reference: KIND_LABEL.reference,
  always_clean: KIND_LABEL.always_clean,
  copier: KIND_LABEL.copier,
  sybil: "Sybil ×5 (one answer, split 5 ways)",
  lookup: KIND_LABEL.lookup,
  external: KIND_LABEL.external,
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

/* ------------------------------------------------------------------ chain switch */

/** The first round that ran on a different chain from the rounds before it. */
export type ChainSwitch = { at: number; from: string; to: string; netuid: number };

/**
 * Where the plotted rounds change chain (local chain -> testnet), from each round document's own
 * network. Rounds with no readable document are passed over. null: every known round on one chain.
 */
export function chainSwitch(rounds: number[], chains: Record<number, RoundChain>): ChainSwitch | null {
  let from: string | null = null;
  for (const id of [...rounds].sort((a, b) => a - b)) {
    const chain = chains[id];
    if (!chain) continue;
    const to = networkLabel(chain.network);
    if (from !== null && to !== from) return { at: id, from, to, netuid: chain.netuid };
    from = to;
  }
  return null;
}

/**
 * The series as charted. A point with no readable document is dropped when it could sit on the wrong
 * side of a switch unmarked: older than the index window, or between two chains' known rounds.
 */
export function chartSeries(series: Series[], index: PublicIndex, chains: Record<number, RoundChain>): Series[] {
  const oldest = index.rounds.length ? Math.min(...index.rounds.map((r) => r.id)) : 0;
  const known = Object.keys(chains).map(Number).sort((a, b) => a - b);
  const keep = (id: number) => {
    if (chains[id]) return true;
    if (id < oldest) return false;
    const before = known.findLast((k) => k < id);
    const after = known.find((k) => k > id);
    return before === undefined || after === undefined || sameChain(chains[before], chains[after]);
  };
  return series.map((s) => ({ kind: s.kind, points: s.points.filter((p) => keep(p.round_id)) })).filter((s) => s.points.length);
}

/** Only the points of the given rounds (the current chain's): what sentences and bars are computed from. */
export function seriesOn(series: Series[], ids: ReadonlySet<number>): Series[] {
  return series.map((s) => ({ kind: s.kind, points: s.points.filter((p) => ids.has(p.round_id)) })).filter((s) => s.points.length);
}

/* ------------------------------------------------------------------ headline */

export type IncentiveHeadline = { roundId: number; allZero: boolean; text: string };

/**
 * Incentive is read lagged: the series point for round N is the chain's incentive as round N + 1
 * starts, so round N's commit-reveal weights are not in it yet; they show up in incentive one
 * round later (the one phrasing the page, the chart caption and its footnote share; no tempo
 * promise). The table's "Last weight set" can name the incentive round itself (the newest round
 * skipped weights) or a newer one; this sentence says so (empty when the weight set is older, or
 * there is none).
 */
function pendingWeights(incentiveRound: number, lastWeightRound: number | null): string {
  return lastWeightRound !== null && lastWeightRound >= incentiveRound
    ? `Round ${lastWeightRound}'s weights were set and show up in incentive one round later.`
    : "";
}
const withPending = (text: string, n: number, m: number | null) => [text, pendingWeights(n, m)].filter(Boolean).join(" ");

/** The newest round any miner's weight comes from: the round the table's "Last weight set" names. */
export function lastWeightSetRound(stats: Pick<MinerStat, "weightRound">[]): number | null {
  return stats.reduce<number | null>((r, m) => (m.weightRound !== null && (r === null || m.weightRound > r) ? m.weightRound : r), null);
}

/** "a", "a and b", "a, b and c" */
const joinAnd = (xs: string[]) => (xs.length < 2 ? xs.join("") : `${xs.slice(0, -1).join(", ")} and ${xs.at(-1)}`);

/** The Sybil series is one answer split five ways (UI gate 1, M6): the sentence says so. */
const SYBIL_PHRASE = "the 5 Sybil hotkeys (one answer, split 5 ways)";

/** The adversary trio, in the order the claim names them. */
const GAMERS: { kind: SeriesKind; name: string }[] = [
  { kind: "copier", name: "copier" },
  { kind: "lookup", name: "lookup" },
  { kind: "always_clean", name: "always-clean" },
];

/**
 * One sentence from the last recorded round's shares. It names only kinds that have a value at
 * that round, and claims no earner when everything reads 0. `lastWeightRound` (lastWeightSetRound)
 * adds that a newer round's weights were set, so the headline agrees with the table.
 */
export function incentiveHeadline(series: Series[], lastWeightRound: number | null = null): IncentiveHeadline | null {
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
    const text = `Incentive shown is from the chain as of round ${roundId}: 0 for every miner kind, because no validator weights had reached it by then.`;
    return { roundId, allZero: true, text: withPending(text, roundId, lastWeightRound) };
  }
  const share = (k: SeriesKind) => incentivePct((at.get(k) ?? 0) / total);
  const clauses: string[] = [];
  let named: SeriesKind[];
  if (at.has("reference")) {
    clauses.push(`the reference detector earns ${share("reference")} of incentive`);
    named = ["reference"];
  } else {
    const top = [...at.entries()].sort((a, b) => b[1] - a[1] || slotOf(a[0]) - slotOf(b[0]))[0][0];
    const name = top === "sybil" ? SYBIL_PHRASE : top === "external" ? "external miners" : LABEL[top].toLowerCase();
    const verb = top === "sybil" || top === "external" ? "earn" : "earns";
    clauses.push(`${name} ${verb} the largest share, ${share(top)} of incentive`);
    named = [top];
  }
  const gamers = GAMERS.filter((g) => at.has(g.kind) && !named.includes(g.kind));
  if (gamers.length) {
    const sum = gamers.reduce((a, g) => a + (at.get(g.kind) ?? 0), 0);
    const verb = gamers.length > 1 ? "together earn" : "earns";
    clauses.push(`${joinAnd(gamers.map((g) => g.name))} ${verb} ${incentivePct(sum / total)}`);
  }
  if (at.has("sybil") && !named.includes("sybil")) clauses.push(`${SYBIL_PHRASE} together earn ${share("sybil")}`);
  if (at.has("external") && !named.includes("external")) clauses.push(`external miners earn ${share("external")}`);
  return { roundId, allZero: false, text: withPending(`${lead}${clauses.join("; ")}.`, roundId, lastWeightRound) };
}

/* ------------------------------------------------------------------ per-miner table */

export type MinerStat = {
  hotkey: string;
  uid: number;
  kind: SeriesKind;
  /** Rounds in the lookback this hotkey was probed and scored in (its mean and rates use these). */
  rounds: number;
  /** Rounds in the lookback it appears in unprobed (its probe set wasn't picked): left out of every figure. */
  unprobed: number;
  /** The newest round in the lookback it appears in (probed or not). */
  lastRound: number;
  /** Mean round score over the probed rounds; null when it was never probed in the window. */
  meanScore: number | null;
  /** Round score in `lastRound`; null when that round didn't probe it ("—", not a 0). */
  lastScore: number | null;
  /** From its newest round (an unprobed round keeps the EMA untouched); null when that document predates the field. */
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
        hotkey: m.hotkey, uid: m.uid, kind: "external", rounds: 0, unprobed: 0, lastRound: round.id, meanScore: null, lastScore: null,
        ema: null, weight: null, weightRound: null, plantAccuracy: null, falseAccusationRate: null,
        scoreSum: 0, plants: 0, caught: 0, controls: 0, accused: 0,
      };
      // newest round wins for identity and the "last" figures (rounds run oldest -> newest)
      a.uid = m.uid;
      a.kind = normalizeKind(m.kind);
      a.lastRound = round.id;
      a.ema = m.ema ?? null;
      if (weightsSet && m.weight !== undefined) {
        a.weight = m.weight;
        a.weightRound = round.id;
      }
      if (m.unprobed) {
        // not probed this round: its score 0 is no answer, so the round counts nowhere
        a.unprobed += 1;
        a.lastScore = null;
      } else {
        a.rounds += 1;
        a.scoreSum += m.score;
        a.lastScore = m.score;
        a.plants += plants.length;
        a.caught += plants.filter((l) => flagged(m.verdicts, l)).length;
        a.controls += controls.length;
        a.accused += controls.filter((l) => flagged(m.verdicts, l)).length;
      }
      acc.set(m.hotkey, a);
    }
  }
  return [...acc.values()]
    .map(({ scoreSum, plants, caught, controls, accused, ...m }) => ({
      ...m,
      meanScore: m.rounds ? scoreSum / m.rounds : null,
      plantAccuracy: plants ? caught / plants : null,
      falseAccusationRate: controls ? accused / controls : null,
    }))
    .sort((a, b) => slotOf(a.kind) - slotOf(b.kind) || a.uid - b.uid);
}

/** The figures a grouped Sybil row shows: scores, EMA and weight summed; the shared rates averaged. */
export type SybilSum = Pick<MinerStat, "meanScore" | "lastScore" | "ema" | "weight" | "plantAccuracy" | "falseAccusationRate">;
export type MinerRow = { type: "miner"; stat: MinerStat } | { type: "sybils"; members: MinerStat[]; sum: SybilSum };

const sumOf = (xs: (number | null)[]) => (xs.some((x) => x === null) ? null : xs.reduce<number>((t, x) => t + (x as number), 0));
const meanOf = (xs: (number | null)[]) => {
  const v = xs.filter((x): x is number => x !== null);
  return v.length ? v.reduce((t, x) => t + x, 0) / v.length : null;
};

/**
 * Table rows: two or more Sybil hotkeys fold into one expandable row in the Sybil slot (UI gate 1,
 * M6). Its score, EMA and weight are the members' sum: five copies split one answer's score, so the
 * sum is what that one answer earns. Plant accuracy and false accusations are shared (identical
 * answers), shown as the members' mean.
 */
export function minerRows(stats: MinerStat[]): MinerRow[] {
  const sybils = stats.filter((m) => m.kind === "sybil");
  if (sybils.length < 2) return stats.map((stat) => ({ type: "miner", stat }));
  const rows: MinerRow[] = [];
  for (const stat of stats) {
    if (stat.kind !== "sybil") rows.push({ type: "miner", stat });
    else if (stat === sybils[0]) {
      rows.push({
        type: "sybils",
        members: sybils,
        sum: {
          meanScore: sumOf(sybils.map((m) => m.meanScore)),
          lastScore: sumOf(sybils.map((m) => m.lastScore)),
          ema: sumOf(sybils.map((m) => m.ema)),
          weight: sumOf(sybils.map((m) => m.weight)),
          plantAccuracy: meanOf(sybils.map((m) => m.plantAccuracy)),
          falseAccusationRate: meanOf(sybils.map((m) => m.falseAccusationRate)),
        },
      });
    }
  }
  return rows;
}

/**
 * "5 hotkeys × 0.139 = 0.695" from the newest round with two or more probed Sybils. The total is
 * taken over the shown 3-decimal share, so the arithmetic on screen is exact. null: no such round.
 */
export function sybilRule(rounds: RevealedRound[]): { roundId: number; n: number; each: string; total: string } | null {
  for (const r of [...rounds].sort((a, b) => b.id - a.id)) {
    const s = r.miners.filter((m) => normalizeKind(m.kind) === "sybil" && !m.unprobed);
    if (s.length < 2) continue;
    const each = Number(s[0].score.toFixed(3));
    return { roundId: r.id, n: s.length, each: each.toFixed(3), total: (s.length * each).toFixed(3) };
  }
  return null;
}

/* ------------------------------------------------------------------ chart notice (M7) */

/**
 * With fewer than two recorded rounds, or every value 0, a plot is a large empty frame: a compact
 * notice replaces it (and the page moves the per-miner table first). null: draw the plot (or, with
 * no series at all, the chart's own empty state).
 */
export function chartNotice(series: Series[], lastWeightRound: number | null = null): { kind: "zero" | "one"; text: string } | null {
  const ids = [...new Set(series.flatMap((s) => s.points.map((p) => p.round_id)))].sort((a, b) => a - b);
  if (!ids.length) return null;
  const allZero = series.every((s) => s.points.every((p) => p.value === 0));
  const first = ids[0];
  const last = ids[ids.length - 1];
  if (allZero) {
    const span = ids.length === 1 ? `as of round ${last}` : `in all ${ids.length} recorded rounds (${first}–${last})`;
    const text = `Incentive from the chain is 0 for every kind ${span}: no validator weights had reached it by then.`;
    return { kind: "zero", text: `${withPending(text, last, lastWeightRound)} The chart starts at the first non-zero round.` };
  }
  if (ids.length === 1) {
    return { kind: "one", text: `One round recorded so far (round ${last}). The chart draws from the second round; this round's incentive:` };
  }
  return null;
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
