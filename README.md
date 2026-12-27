# Quantsnare

**A Bittensor subnet that tells AI teams which inference endpoints really serve the open model they claim.**

Live scoreboard: **https://quantsnare.vercel.app**

When you call an open-weights model such as `qwen/qwen3.8-27b` through a router, the provider that
answers may quietly serve a cheaper version: a 4-bit quant, a truncated context, or a sibling model.
The reply still looks fine, and the label still says fp8 or fp16. Quantsnare pays miners to catch
this, and pays them only for catches the validator can check.

## How a round works

1. **Commit.** The validator draws a secret plan over about 20 anonymised endpoints (`ep-01` … `ep-20`):
   - **plants:** faults it injects itself on clean providers, such as fp4 dilution, sibling-model swaps, context truncation or a changed system prompt;
   - **controls:** untouched clean providers;
   - **targets:** real providers whose quality is unknown.

   It commits a hash of the plan on chain before anyone sees anything.
2. **Probe.** Each miner sends a probe suite. The validator runs every probe on every endpoint with its own
   OpenRouter key, and returns the stripped responses (text plus logprobs) to the miners.
3. **Verdict.** Miners return a probability that each endpoint is degraded, sealed with a drand timelock.
4. **Reveal and score.** After the timelock opens, the validator publishes the plan. Anyone can check it against
   the on-chain hash. Each miner is scored with a Brier skill score on plants and controls only. Controls weigh 3×, so false
   accusations cost more than misses. Miners that give identical answers split one score.
5. **Buyer output.** Verdicts on the real **targets** are weighted by each miner's accuracy on the plants. That
   gives the buyer list: endpoints flagged as degraded, which a team can drop from its OpenRouter routing.

Miners never learn which endpoints were plants. A detector that games the score has to catch real degradation.

## For hackathon judges

Quantsnare is live on **Bittensor testnet, netuid 803**:
[subnet on taostats](https://test.taostats.io/subnets/803) · validator
`5E2Z7ua4WdUxqoQ3V78KqiFr4v5zQ61Py6s11K8RjCEWRbRG`.

To check it in about a minute, open **[quantsnare.vercel.app/judge](https://quantsnare.vercel.app/judge)**: it gives a
command that recomputes the latest round's plan hash, a signed API call and the miner quickstart. To check a round
against the chain itself (Linux, macOS or WSL, with [uv](https://docs.astral.sh/uv/) and git; no account, no keys):

```sh
N=13   # a recent round number from the site
QS_NETWORK='test' uvx --from "git+https://github.com/1fakhri/quantsnare#subdirectory=subnet" \
  quantsnare verify --round "$N" --validator 5E2Z7ua4WdUxqoQ3V78KqiFr4v5zQ61Py6s11K8RjCEWRbRG
```

It prints `MATCH`. Testnet rounds start at round 11; rounds 1-10 ran on a
local chain and can't be checked against a public chain.

## What is live

- **Bittensor testnet, netuid 803** (since 2026-12-27):
  [subnet on taostats](https://test.taostats.io/subnets/803). The validator (uid 0, also the subnet-owner
  hotkey `5E2Z7ua4WdUxqoQ3V78KqiFr4v5zQ61Py6s11K8RjCEWRbRG`) and 9 demo miners (uids 1-9) run in Docker. Each
  round's plan hash is committed on chain before the round, and the plan, verdicts and scores are published to the
  site, so anyone can verify a round against testnet (below).
- **The 9 demo miners all run on one host**, in one container, and advertise a private address
  (`172.29.16.10:8091-8099`) that only that host's validator can reach. They are the demo cast (reference
  detector, always-clean, copier, lookup, 5 Sybils), not independent operators. An external miner serves its own
  public axon.
- First testnet rounds (2026-12-27): round 11 caught 100% of planted faults and round 12 caught 66.7%, both with
  **0% false accusations**, at $0.038 and $0.036 of inference. `verify` prints `MATCH` for both against the
  on-chain commitments (blocks 8754538 and 8754675). The validator's weights go on chain as timelocked
  commit-reveal commits (extrinsics `8754565-0006` and `8754702-0006`) that the chain reveals one tempo later.
- Before testnet, rounds 1-10 (Dec 11-25, 2026) ran on a local subtensor chain (`subtensor-localnet`, netuid 2):
  caught 30-100% of planted faults, with **0% false accusations** on controls in every round, at about $0.03 of
  inference per round. Round ids continue across the move.

## Repository layout

| Path | What |
|---|---|
| `subnet/quantsnare/` | validator, miners, scoring, plan commit and reveal, drand sealing, Blob publishing, `verify` CLI |
| `subnet/quantsnare/miner/` | the reference miner (detector v2) and the demo adversaries: always-clean, copier, Sybil ×5, lookup |
| `subnet/scripts/` | testnet deploy, local chain bootstrap, detector calibration, lookup-table builder |
| `subnet/tests/` | pytest suite |
| `web/` | Next.js scoreboard: rounds, miners, the incentive chart, and `/judge` (verify a round, signed buyer API) |
| `RUNBOOK.md` | operating the stack: bootstrap, start, cadence, env settings, Blob rotation, testnet (§8) |

## Verify a round yourself

```sh
N=13   # a recent round number from the site
docker compose run --rm --no-deps -e QS_NETWORK=test dev uv run quantsnare verify --round "$N" \
  --validator 5E2Z7ua4WdUxqoQ3V78KqiFr4v5zQ61Py6s11K8RjCEWRbRG
```

`verify` reads the published round, recomputes the plan hash, checks it against the commitment, and re-scores the
miners. It prints `MATCH` or the first mismatch.

The commitment is read from testnet's public node, so anyone can run this (rounds 1-10 were on the local chain;
their commitments are only on the operator's node). Verify a recent round: a public node can prune old state, and
`verify` then prints UNVERIFIABLE, never MISMATCH.

## Run a miner

<a id="run-a-miner"></a>

The reference miner is a full working detector. To run it on your own local chain (Docker, no API key):

```sh
docker compose run --rm dev uv run python scripts/localnet_bootstrap.py --miners 9
docker compose run --rm -e QS_WALLET_NAME=qs-miners dev uv run quantsnare miner --kind reference --hotkey miner-1
```

A miner implements two calls: return a probe suite, and return sealed verdicts for the anonymised responses. See
`subnet/quantsnare/protocol.py` and `subnet/quantsnare/miner/`.

## Run the whole stack locally

See `RUNBOOK.md`. In short: Docker, an OpenRouter key and a Vercel Blob token in `.env`, then
`docker compose --profile run up -d --build miners` followed by `docker compose --profile run up -d validator`.

## Hackathon notes

- Built for the 2026 Bittensor Global Hackathon (Track 1: Build a Subnet). All code in this repo was written during
  the hackathon, starting 2026-12-10. There is no pre-existing project.
- AI use: built with Claude Code as the coding assistant.
- One mutation family is withheld from this public repo on purpose (`subnet/quantsnare/_withheld/`, gitignored). It
  tests whether miners generalise to faults they have never seen.

## License

MIT (see `LICENSE`).
