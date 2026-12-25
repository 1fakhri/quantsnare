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

## What is live

- The validator, 9 demo miners and a local subtensor chain run in Docker. Each round's plan, verdicts and scores are
  published to the site and can be verified independently.
- **Network status:** the subnet currently runs on a **local subtensor chain** (`subtensor-localnet`). The testnet
  deployment is waiting on test TAO for the subnet lock. Its NetUID will be added here.
- Rounds 1–8 (Dec 11–13, 2026): caught 30–100% of planted faults, with **0% false accusations** on controls in every
  round, at about $0.03 of inference per round.

## Repository layout

| Path | What |
|---|---|
| `subnet/quantsnare/` | validator, miners, scoring, plan commit and reveal, drand sealing, Blob publishing, `verify` CLI |
| `subnet/quantsnare/miner/` | the reference miner (detector v2) and the demo adversaries: always-clean, copier, Sybil ×5, lookup |
| `subnet/scripts/` | local chain bootstrap, detector calibration, lookup-table builder |
| `subnet/tests/` | pytest suite |
| `web/` | Next.js scoreboard: rounds, miners, the incentive chart, and `/judge` (verify a round, signed buyer API) |
| `RUNBOOK.md` | operating the stack: bootstrap, start, cadence, env settings, Blob rotation |

## Verify a round yourself

```sh
docker compose run --rm --no-deps dev uv run quantsnare verify --round 5
```

`verify` reads the published round, recomputes the plan hash, checks it against the commitment, and re-scores the
miners. It prints `MATCH` or the first mismatch.

The commitment is read from the chain. While the subnet runs on a local chain only the operator can reach it,
so anyone else can check the plan hash with the command on [/judge](https://quantsnare.vercel.app/judge).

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
