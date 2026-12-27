/**
 * Where the subnet is deployed (README, RUNBOOK §8). Pages read the network and netuid from the
 * documents; this only fills the gap when there are none to read.
 */
export const TESTNET = { network: "test", netuid: 803 } as const;
