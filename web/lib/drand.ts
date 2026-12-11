/**
 * drand quicknet timing (the network bittensor.timelock seals to). Round 1 was published at the
 * genesis; one round every 3 s after it. Used to turn a round's `reveal_drand_round` into a time.
 */
export const DRAND_QUICKNET_GENESIS_S = 1692803367;
export const DRAND_QUICKNET_PERIOD_S = 3;

/** Unix ms at which drand quicknet publishes `round`. */
export function drandRoundTimeMs(round: number): number {
  return (DRAND_QUICKNET_GENESIS_S + (round - 1) * DRAND_QUICKNET_PERIOD_S) * 1000;
}
