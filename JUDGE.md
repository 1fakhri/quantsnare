# For judges

Quantsnare is a Bittensor subnet that pays miners to catch LLM endpoints serving something worse than they claim. The
validator plants known faults among real endpoints, and miners are paid for telling the faulty ones from the clean
ones. It runs on **testnet, netuid 803**. Figures below are as of round 21 (2027-01-02) unless they say otherwise.

## What it catches and what it misses

Testnet rounds 11-21, the miners' combined answer ([ledger](evidence/testnet-803/ROUNDS.md)):

| Endpoint | Flagged as degraded |
|---|---|
| Planted: cut context, hidden system prompt, changed sampling, or a sibling model on every call | 73 of 76 |
| Planted: a sibling model on some calls | 10 of 15 |
| Planted: **a 4-bit endpoint on some calls** (36% to 58% of them) | **0 of 14** |
| Clean controls (a flag here is a false accusation) | 0 of 55 |
| Real providers that declare 4-bit | 6 of 8 |
| Real providers that declare fp8 | 0 of 31 |

The real providers aren't scored, because nobody knows for certain what they serve. The 8 are two providers drawn
several times: `darkbloom/fp4` (4 of 6), which was also in the data our detector was tuned on, and
`inferact-vllm/nvfp4` (2 of 2), which was not.

### Since round 22: a new detector

Everything above is detector v2. Our miners have run detector v3 since round 22 (2027-01-02). It was changed to catch
the partial 4-bit mix, and we [published what it should do](evidence/testnet-803/detector-v3-prediction.md) before its
first round. The count against that prediction, misses included, is in
[detector-v3-results.md](evidence/testnet-803/detector-v3-results.md).

After one round the reference miner has flagged 2 of 3 such plants. It also flagged 1 of 5 clean controls (`near-ai/fp8`,
0.639 against a bar of 0.6), and a second one in the first 50 fails the prediction. The network's combined answer
didn't flag that control: round 22 caught 9 of 10 plants with no false accusation.

## What to open

1. **[quantsnare.vercel.app](https://quantsnare.vercel.app)**: the scoreboard. Open a round to see its plan, every
   miner's answers and the scores.
2. **[quantsnare.vercel.app/judge](https://quantsnare.vercel.app/judge)**: five checks with the output to expect.
3. **[evidence/testnet-803/ROUNDS.md](evidence/testnet-803/ROUNDS.md)**: every testnet round and what each attacker
   earned, generated from the public round documents.
4. **[Netuid 803 on taostats](https://test.taostats.io/subnets/803)**: the subnet on the chain.

## What to run in 60 seconds

Recompute a round's plan hash. In bash or zsh (macOS, Linux, WSL) with `curl` and `python3`, this prints `MATCH`:

```sh
curl -s https://quantsnare.vercel.app/data/rounds/21.json | python3 -c '
import sys, json, hashlib
d = json.load(sys.stdin)
plan = json.dumps(d["plan"], sort_keys=True, separators=(",", ":"))
h = hashlib.sha256(plan.encode()).hexdigest()
print(h); print("MATCH" if h == d["plan_hash"] else "MISMATCH")'
```

That shows the file agrees with itself. The next command compares it with the chain (Linux, macOS or WSL, with [uv](https://docs.astral.sh/uv/) and git; no
account or key). It took 35 s here with nothing cached:

```sh
QS_NETWORK=test uvx --from "git+https://github.com/1fakhri/quantsnare#subdirectory=subnet" \
  quantsnare verify --round 21 --validator 5E2Z7ua4WdUxqoQ3V78KqiFr4v5zQ61Py6s11K8RjCEWRbRG
```

If round 21 has left the site's window of 50 rounds, use a recent number from the scoreboard.

To recompute every miner's score, the headline, the moving averages and the weights of all testnet rounds from their
public documents (about 30 s, no chain access), run the same `uvx` command with `rescore` instead:

```sh
uvx --from "git+https://github.com/1fakhri/quantsnare#subdirectory=subnet" quantsnare rescore --from 11 --to 22
```

It names the chain and validator, gives one result per round and ends with `12 of 12 rounds match`.

## Claims and evidence

Code paths are under `subnet/quantsnare/`, tests under `subnet/tests/`.

### Incentive mechanism design (30%)

| Claim | Code | Test | Live evidence |
|---|---|---|---|
| Miners are scored only where the truth is known: planted faults and clean controls. Answers on real providers are never scored. | [`scoring.py`](subnet/quantsnare/scoring.py) `round_scores` | `test_scoring.py::test_targets_never_scored` | Any [round page](https://quantsnare.vercel.app/rounds/18) shows each endpoint's role after the reveal |
| Giving every endpoint the same safe answer earns nothing. | `scoring.py` (skill against answering 0.5) | `test_scoring.py::test_zero_effort_miners_score_zero` | Always-clean miner: score 0 in 11 of 11 rounds, incentive 0 |
| A false accusation costs three times a miss. | `scoring.py` `CONTROL_WEIGHT` | `test_scoring.py::test_false_accusation_costs_triple` | 0 false accusations on 55 controls |
| Extra hotkeys with the same answer earn no more than one hotkey. | `scoring.py` (identical answers share one score) | `test_scoring.py::test_identical_vectors_split_score` | 5 Sybil hotkeys together earned 0.9968 times the reference miner, or 0.0990 each against 0.4965. [Details](evidence/testnet-803/ROUNDS.md#what-each-attack-earned) |
| Copying last round's best answers doesn't pay, because labels are reshuffled every round. | [`plan.py`](subnet/quantsnare/plan.py) `make_plan`, [`miner/adversaries.py`](subnet/quantsnare/miner/adversaries.py) `Copier` | `test_adversaries.py::test_copier_uses_only_revealed_data` | Copier: above 0 in 1 of 11 rounds, 0.0172 times the reference's incentive |
| Miners can't read each other's answers before the reveal: they are sealed with a drand timelock. | [`sealing.py`](subnet/quantsnare/sealing.py) | `test_beacon.py::test_a_verdict_opens_only_with_its_rounds_signature`, `test_validator.py::test_sealed_hashes_published_before_opening` | `sealed_sha256` in every round document |
| Recognising a provider doesn't reveal its role: controls and plants come from the same pool. | `plan.py` `make_plan` | `test_plan.py::test_provider_identity_reveals_no_label`, `test_validator.py::test_responses_carry_no_provider_identity` | Lookup miner (matches fingerprints of public calls) scored above 0 in round 21 (1 of 11). It held 0.0497 of the weights after round 21. In rounds 11-20 it scored 0 every time; on the earlier local chain it scored above 0 in rounds 4, 7 and 8 |
| The validator can't change the plan after seeing answers: its hash is on chain before any probe. | [`chain.py`](subnet/quantsnare/chain.py) `commit_plan_hash`, [`cli.py`](subnet/quantsnare/cli.py) `verify_round` | `test_validator.py::test_verify_tampered_plan_mismatches` | `verify` prints `MATCH` for 11 of 11 rounds: [saved outputs](evidence/testnet-803/verify) |

### Technical execution (25%)

| Claim | Code | Test | Live evidence |
|---|---|---|---|
| The full round runs on testnet: commit, probe, seal, reveal, score, set weights. | [`validator.py`](subnet/quantsnare/validator.py) `run_round` | `test_validator.py::test_round_order` | 11 rounds, weights set in 11 of 11; round 21's weights are [extrinsic 8794934-0006](https://test.taostats.io/extrinsic/8794934-0006) |
| The reference miner detects real faults. | [`miner/reference.py`](subnet/quantsnare/miner/reference.py), [`miner/features.py`](subnet/quantsnare/miner/features.py) | `test_reference.py::test_flags_sibling_swap_fixture`, `test_flags_truncation_fixture`, `test_flags_system_prompt_fixture` | 83 of 105 plants caught. [By fault](evidence/testnet-803/ROUNDS.md#plants-caught-by-fault): truncation 23 of 23, but partial 4-bit mixing 0 of 14 |
| Spending has hard caps per probe suite and per round. | `validator.py` `_run_probes` | `test_validator.py::test_one_set_never_overshoots_its_budget`, `test_round_held_total_is_a_hard_limit` | $0.023 to $0.043 a round, against a $0.54 cap |
| A registered miner can't point the validator at a private address. | [`axon_policy.py`](subnet/quantsnare/axon_policy.py) | `test_axon_policy.py::test_testnet_policy_rejects_every_non_public_address` | None: no outside miner has registered yet |
| Miners answer only signed requests from a validator with a permit and enough stake. | [`auth.py`](subnet/quantsnare/auth.py), [`miner/server.py`](subnet/quantsnare/miner/server.py) | `test_miner_server.py::test_rejects_non_validator`, `test_rejects_replayed_nonce` | None public: the demo miners aren't reachable from outside |
| Buyers get a list signed by the validator's hotkey. | [`store.py`](subnet/quantsnare/store.py) `signed_verdict_list` | `test_store.py::test_signed_verdict_list_verifies_with_hotkey` | [Latest list](https://quantsnare.vercel.app/data/verdicts/latest.json); step 4 on [/judge](https://quantsnare.vercel.app/judge) checks the signature |
| The validator resumes its schedule after a restart instead of running (and paying for) an extra round. | `validator.py` `run_forever` | `test_validator.py::test_overdue_validator_runs_exactly_one_round_after_the_grace` | After the 48.5 h outage, one round ran (round 20); the missed ones were not made up |

To run the Python tests, with Docker: `docker compose run --rm --no-deps dev uv run pytest -q`.

### The other criteria

- **Market relevance (15%):** the buyer list names providers whose answers look degraded, and the site gives it as an
  OpenRouter ignore list. In round 18, `inferact-vllm/nvfp4` was flagged at 0.88.
- **Suitability for Bittensor (10%):** anyone can bring a better detector and be scored on the same hidden faults as
  ours. The [miner quickstart](README.md#run-a-miner) covers joining testnet.
- **Scalability (10%):** a round costs about $0.032 in inference. At most 3 different probe suites are probed per
  round; more miners take turns (`test_validator.py::test_fair_rotation_probes_every_set_within_the_bound`).

## Limits

- **All 9 miners on chain are ours.** They run on one machine at a private address. No outside miner has joined yet,
  so the attack results come from attackers we wrote.
- **Rounds 1-10 ran on a local chain** and can't be checked against a public one. Testnet starts at round 11.
- **The validator runs on a PC that is often switched off.** Rounds should start every 6 hours. So far there have been
  4 long gaps: 15.5 h (rounds 13 to 14), 24.8 h (rounds 17 to 18), 48.5 h (rounds 19 to 20) and 18.6 h (20 to 21).
  The chain drops a validator that has set no weights for about 16.7 h. That happened in the last 3 of them, and
  every miner's incentive fell to 0 until the validator was back ([chain readings](evidence/testnet-803/chain-incentive.txt)).
  It now resumes by itself when the PC and Docker start, but nothing runs while the PC is off.
- **There is one validator**, so there is no consensus between validators to show.
- **The lookup attacker isn't always at 0.** In round 21 it scored 0.2816, against 0.6865 for the reference, by flagging 4
  of the 10 plants and no control. It held 5% of the weights after that round.
- **The Sybil group nearly matches the reference miner, and sometimes beats it.** It took more incentive in 2 of 5
  rounds with a reading (13, 18) and had the higher round score in 4 of 11 (13, 15, 18, 21). Its mean round score is
  0.8389 against 0.8388. In round 21, the latest, the group scored 0.847 against 0.6865, and it
  holds more of the weights (48% against 47%). The five split one score, so the extra four hotkeys add nothing. The
  group runs the same code as the reference, so the gap between them comes from their different probe texts and the
  answers to those.
- **The split catches identical answers only.** Five hotkeys with five different secrets, or with small changes to
  each answer, would be scored separately. We have not run that attack.
- **Detector v2 missed partial 4-bit mixing: 0 of 14** ([v3 so far](evidence/testnet-803/detector-v3-results.md)). When a 4-bit endpoint answers only part of the calls (36% to
  58% in these rounds), the network did not flag it once on testnet (4 of 15 on the earlier local chain). This is the
  withheld fault (`fp4_dilution`): its code is kept out of this repo. In 3 of the 14 no 4-bit provider was answering, so
  there was nothing to find. A sibling model on some calls is caught 10 times out of 15.
- **An openly 4-bit provider isn't flagged every time.** `darkbloom/fp4` was a target in 5 rounds and was flagged in 3
  (0.56, 0.70, 0.46, 0.65, 0.64, with 0.6 as the bar).
- **A flag says "degraded", not what is being served.** It doesn't name the model or the precision.
- **`verify` and `rescore` can't show that the published answers are the ones miners sealed.** `verify` compares the
  published plan with the hash on chain, and `rescore` recomputes the scores from the published answers. That those are
  the sealed answers, which endpoints were unavailable, which miners were not probed and which rounds failed rests on
  the validator. Before the reveal it publishes only the answers' hashes. If publishing a round fails, the averages have
  already moved, and the next round shows a MISMATCH. That hasn't happened on testnet.
- **Our miners' incentive isn't paid out.** Their alpha balance on chain is 0. They belong to the subnet owner's
  coldkey, and the [chain's code](https://github.com/opentensor/subtensor/blob/main/pallets/subtensor/src/coinbase/run_coinbase.rs)
  recycles or burns incentive for the owner's own hotkeys. The incentive figures are shares, not earnings.
- **One model is audited:** `qwen/qwen3.8-27b`, through OpenRouter.
