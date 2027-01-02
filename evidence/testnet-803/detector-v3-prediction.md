# Detector v3: prediction, written before its first round

Written 2027-01-02, before any round was run with detector v3.

**What changed.** Detector v2 gave providers that mix a 4-bit endpoint into part of their calls a middling
probability, and almost never reached the 0.6 needed to flag them. v3 uses the same probes and features and only
recalibrates the final probability.

**What we already know, so it isn't a test.** Replayed on rounds 11-21, v3 flags 10 of 11 such plants with the
reference miner's probe texts and 4 of 10 with the Sybil group's, with no false accusation on 54 clean controls. We had
looked at those rounds before we chose the method.

**What v3 was fitted on.** The saved calibration rounds only: the documented fault families, clean controls, and endpoints
that openly declare 4-bit. It was not fitted on the partial 4-bit mix. Two caveats: 24 of its 530 training rows are whole
4-bit endpoints, including `darkbloom/fp4`, which the mix also uses; and the form of the recalibration was chosen after
seeing rounds 11-21.

**How it is tested.** From the first round whose miners run v3, using the reference miner's revealed answer (flagged means
0.6 or more):

- Partial 4-bit plants whose 4-bit provider answered during the round (the `served` field): we expect about 65% flagged.
- Clean controls: we expect fewer than 1% flagged.

**It has failed if** fewer than 22 of the first 40 such plants are flagged (or, if fewer than 40 have been drawn by
2027-01-19, fewer than 55% of them), or if 2 or more of the first 50 controls are flagged. A detector that really catches 45%
would pass the 40-plant test about 13% of the time, and one that catches 65% would pass it about 93% of the time. With
fewer plants the test is weaker, and we will say how many there were.
