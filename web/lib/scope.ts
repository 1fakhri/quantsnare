/**
 * Which rounds count as the subnet's own. The index names the chain the subnet is on now; only a
 * round document says which chain that round ran on (rounds before the testnet deploy ran on a local
 * chain). Every count, rate and "over N rounds" phrase goes through chainScope, so the pages can't
 * disagree about what was on testnet.
 */
import { networkLabel } from "./round";
import type { PublicIndex, RoundChain } from "./schema";

const LOCAL = networkLabel("local");

/** Same network and netuid as the subnet now. */
export const sameChain = (a: RoundChain, b: RoundChain): boolean =>
  networkLabel(a.network) === networkLabel(b.network) && a.netuid === b.netuid;

export type ChainScope = {
  /** The current chain in words ("testnet", "local chain"). */
  chain: string;
  netuid: number;
  /** Revealed rounds on the current chain. */
  current: ReadonlySet<number>;
  /** Revealed local-chain rounds that don't count (empty while the subnet is itself local), ascending. */
  local: number[];
};

/** A round with no readable document is in neither list: nothing is claimed about it. */
export function chainScope(index: PublicIndex, chains: Record<number, RoundChain>): ChainScope {
  const current = new Set<number>();
  const local: number[] = [];
  for (const { id, status } of index.rounds) {
    const chain = chains[id];
    if (status !== "revealed" || !chain) continue;
    if (sameChain(chain, index)) current.add(id);
    else if (networkLabel(chain.network) === LOCAL) local.push(id);
  }
  return { chain: networkLabel(index.network), netuid: index.netuid, current, local: local.sort((a, b) => a - b) };
}

/** "testnet", or "local-chain" before a noun. */
export const chainAdjective = (chain: string) => (chain === LOCAL ? "local-chain" : chain);

/** "1 testnet round", "9 scored local-chain rounds". */
export const roundsPhrase = (n: number, chain: string, qualifier = "") =>
  `${n} ${qualifier ? `${qualifier} ` : ""}${chainAdjective(chain)} round${n === 1 ? "" : "s"}`;

/** "Round 4", "Rounds 1–10"; a list of runs when a round in `current` sits in between. */
export function roundRange(ids: number[], current: ReadonlySet<number>): string {
  const runs: [number, number][] = [];
  for (const id of [...ids].sort((a, b) => a - b)) {
    const run = runs.at(-1);
    if (run && ![...current].some((c) => c > run[1] && c < id)) run[1] = id;
    else runs.push([id, id]);
  }
  const text = runs.map(([a, b]) => (a === b ? `${a}` : `${a}–${b}`)).join(", ");
  return `${ids.length === 1 ? "Round" : "Rounds"} ${text}`;
}
