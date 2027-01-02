/**
 * Our words for the `reason` a failed round carries in the index (subnet/quantsnare/validator.py
 * publishes it). The string itself is never shown or sent to the browser: a reason that isn't
 * listed here has no words, and the pages keep their general text.
 */
type Words = {
  /** The round page's sentence. */
  sentence: string;
  /** After "Round N did not complete: " on the scoreboard. */
  short: string;
};

const WORDS = new Map<string, Words>([
  [
    "beacon_unreachable",
    {
      sentence: "The drand beacon, which unlocks the sealed verdicts, couldn't be reached, so nobody was scored.",
      short: "the drand beacon couldn't be reached",
    },
  ],
  [
    "validator_offline",
    {
      sentence: "The validator lost its own connection during the round, so nobody was scored.",
      short: "the validator lost its connection",
    },
  ],
  [
    "provider_unreachable",
    {
      sentence: "OpenRouter, which every probe goes through, couldn't be reached, so nobody was scored.",
      short: "OpenRouter couldn't be reached",
    },
  ],
  [
    "too_late_to_seal",
    {
      sentence: "The round ran too long for miners to seal their verdicts in time, so nobody was scored.",
      short: "it ran out of time to seal verdicts",
    },
  ],
  [
    "too_few_scorable",
    {
      sentence: "Too few planted faults or clean controls could be tested to score miners fairly, so nobody was scored.",
      short: "too few endpoints could be tested to score fairly",
    },
  ],
]);

export const failedReasonWords = (reason: string | undefined): Words | null => WORDS.get(reason ?? "") ?? null;
