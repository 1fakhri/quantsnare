# Quantsnare

**A Bittensor subnet that pays miners to catch LLM endpoints serving something worse than the open model they claim.**

Live scoreboard: **https://quantsnare.vercel.app** · Judges: start with **[JUDGE.md](JUDGE.md)** · Every testnet
round: [evidence/testnet-803/ROUNDS.md](evidence/testnet-803/ROUNDS.md)

When you call an open-weights model such as `qwen/qwen3.8-27b` through a router, the provider that
answers may quietly serve a cheaper version: a 4-bit quant (a lower-precision copy), a truncated
context, or a sibling model. The reply still looks fine, and the label still says fp8 or fp16 (8- or 16-bit). Quantsnare pays miners to catch
this, and pays them only for catches the validator can check.

## How a round works

1. **Commit.** The validator draws a secret plan over about 20 anonymised endpoints (`ep-01` … `ep-20`):
   - **plants:** faults it injects itself on clean providers, such as a 4-bit endpoint mixed into part of the calls, sibling-model swaps, context truncation or a changed system prompt;
   - **controls:** untouched clean providers;
   - **targets:** real providers whose quality is unknown.

   It commits a hash of the plan on chain before anyone sees anything.
2. **Probe.** Each miner sends a probe suite. The validator runs every probe on every endpoint with its own
   OpenRouter key, and returns the stripped responses (text plus logprobs) to the miners.
3. **Verdict.** Miners return a probability that each endpoint is degraded, sealed with a drand timelock.
4. **Reveal and score.** After the timelock opens, the validator publishes the plan. Anyone can check it against
   the on-chain hash. Each miner is scored with a Brier skill score on plants and controls only. Controls weigh 3×, so false
   accusations cost more than misses. Miners that give identical answers split one score.
   Answers that differ at all are scored separately.
5. **Buyer output.** Verdicts on the real **targets** are weighted by each miner's accuracy on the plants. That
   gives the buyer list: endpoints flagged as degraded, which a team can drop from its OpenRouter routing.

Miners don't learn which endpoints were plants until the round is over. To score, a detector has to tell the planted
faults from the clean controls.

## For hackathon judges

Quantsnare is live on **Bittensor testnet, netuid 803**:
[subnet on taostats](https://test.taostats.io/subnets/803) · validator
`5E2Z7ua4WdUxqoQ3V78KqiFr4v5zQ61Py6s11K8RjCEWRbRG`.

To check it in about a minute, open **[quantsnare.vercel.app/judge](https://quantsnare.vercel.app/judge)**: it gives a
command that recomputes the latest round's plan hash, a signed API call and a local-chain miner quickstart (testnet:
[below](#run-a-miner)). To check a round
against the chain itself (Linux, macOS or WSL, with [uv](https://docs.astral.sh/uv/) and git; no account, no keys):

```sh
N=21   # a recent round number from the site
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
- Testnet rounds 11-21 (since Dec 27, 2026) caught 83 of 105 planted faults with **0 false accusations** on 55
  controls, at about $0.032 of inference per round. **A 4-bit endpoint mixed into
  part of the calls was caught 0 of 14 times** (4 of 15 on the earlier local chain). That was detector v2; v3 started in
  round 22 and has [its own count](evidence/testnet-803/detector-v3-results.md). `verify` prints `MATCH` for all 11.
  The generated [round ledger](evidence/testnet-803/ROUNDS.md) has every round, the times the validator was offline, and
  what each attacker earned.
- Before testnet, rounds 1-10 (Dec 11-25, 2026) ran on a local subtensor chain (`subtensor-localnet`, netuid 2):
  the nine rounds with valid verdicts caught 30-100% of planted faults with **0% false accusations** on controls;
  round 9 had no valid verdicts. Round ids continue across the move.

## Repository layout

| Path | What |
|---|---|
| `subnet/quantsnare/` | validator, miners, scoring, plan commit and reveal, drand sealing, Blob publishing, `verify` CLI |
| `subnet/quantsnare/miner/` | the reference miner (detector v3) and the demo adversaries: always-clean, copier, Sybil ×5, lookup |
| `subnet/scripts/` | testnet deploy, local chain bootstrap, detector calibration, lookup-table builder |
| `subnet/tests/` | pytest suite |
| `web/` | Next.js scoreboard: rounds, miners, the incentive chart, and `/judge` (verify a round, signed buyer API) |
| `JUDGE.md`, `evidence/` | claims with their code, tests and live evidence; the generated testnet round ledger |
| `RUNBOOK.md` | operating the stack: bootstrap, start, cadence, env settings, Blob rotation, testnet (§8) |

## Verify a round yourself

```sh
N=21   # a recent round number from the site
docker compose run --rm --no-deps -e QS_NETWORK=test dev uv run quantsnare verify --round "$N" \
  --validator 5E2Z7ua4WdUxqoQ3V78KqiFr4v5zQ61Py6s11K8RjCEWRbRG
```

`verify` reads the published round, recomputes the plan's hash and compares it with the commitment on chain. It
prints `MATCH`, or `MISMATCH` if the plan was changed after it was committed. To check the scores, run
`quantsnare rescore --from 11 --to "$N"` the same way: it recomputes them from the published plans and answers by the
rule in `subnet/quantsnare/scoring.py`, with the moving averages and weights that follow.

The commitment is read from testnet's public node, so anyone can run this (rounds 1-10 were on the local chain;
their commitments are only on the operator's node). Verify a recent round: a public node can prune old state, and
`verify` then prints UNVERIFIABLE, never MISMATCH.

## Run a miner

<a id="run-a-miner"></a>

The reference miner is a full working detector. It needs no API key and no GPU: the validator pays for the
probes. Run it on a local chain to try it, or on testnet to be scored.

### On your own local chain

Needs Docker.

```sh
docker compose run --rm dev uv run python scripts/localnet_bootstrap.py --miners 9
docker compose run --rm -e QS_WALLET_NAME=qs-miners dev uv run quantsnare miner --kind reference --hotkey miner-1
```

This starts a miner and registers it on your chain: it logs `served axon`. No validator runs there, so nothing probes it.

### On testnet (netuid 803)

You need:

- A Linux or macOS machine, or WSL (the Bittensor SDK has no Windows wheel), with a **public IPv4 address** and
  one open TCP port. A small VPS is enough. Keep its clock synced with NTP: the miner refuses
  requests more than 10 s old, or more than 2 s in the future.
- git and [uv](https://docs.astral.sh/uv/).
- A little testnet TAO. On 2026-12-30, registering cost 0.0005 TAO plus about 0.0012 TAO in fees.

**1. Install.** This gives you `quantsnare` and the matching `btcli` (11.3.8). Run every command below from `subnet/`.

```sh
git clone https://github.com/1fakhri/quantsnare && cd quantsnare/subnet
uv sync
```

**2. Create a wallet.** This makes a coldkey (holds TAO, pays for registration) and a hotkey (runs the miner). It asks
for a coldkey password and prints two recovery phrases; write them down.

```sh
uv run btcli wallet create -w me -H miner
```

You can do steps 2-4 on your own computer. The server then needs only the hotkey file,
`~/.bittensor/wallets/me/hotkeys/miner`, at the same path. The miner never uses the coldkey.

**3. Get testnet TAO.** The Bittensor docs don't name a source. The
[Taoswap testnet faucet](https://taoswap.org/testnet-faucet), which the hackathon's admins pinned in their Telegram
group, gave us 2 test TAO on 2026-12-25. If it is down, ask in the Bittensor Discord. Send it to the `coldkey_ss58`
that step 2 printed, then check it arrived:

```sh
uv run btcli -n test wallet balance -w me
```

**4. Register the hotkey.** The dry run shows the current cost and submits nothing. The second command spends the TAO,
and the third prints your uid.

```sh
uv run btcli -n test subnets register --netuid 803 -w me -H miner --dry-run
uv run btcli -n test subnets register --netuid 803 -w me -H miner
uv run btcli -n test query uid --netuid 803 --hotkey me/miner
```

**5. Start the miner.** Do this after registering: on start, it publishes your address on chain, and the chain
accepts that only from a registered hotkey. Replace `203.0.113.7` with your server's public IPv4, and open port 8091
(TCP) in your firewall.

```sh
export QS_NETWORK=test QS_NETUID=803 QS_WALLET_NAME=me QS_HOTKEY=miner
export QS_PUBLIC_IP=203.0.113.7
export QS_PORT=8091
uv run quantsnare miner --kind reference
```

It should log `served axon <your ip>:8091`. `QS_PUBLIC_IP` must be public: the validator never dials private,
loopback or link-local addresses. The port you publish is the port it listens on, so don't remap it. Keep the process
running with tmux or systemd.

**6. Check it from another machine.** `401` is the right answer: your port is reachable and the miner refuses
unsigned requests. A timeout means the firewall or the address is wrong.

```sh
curl -i -X POST http://<your ip>:8091/probes
```

**What to expect**

- **Rounds are meant to start every 6 hours, but only while our validator is on.** It runs on a PC that is often
  switched off, once for about two days, so you can wait that long for a round. The
  [gaps are listed](evidence/testnet-803/ROUNDS.md#gaps). After about 16.7 hours without the validator, every
  miner's incentive drops to 0 until it is back.
- **You are being probed** when the miner logs `round N: probe suite sent (8 probes)`, and a few minutes later
  `round N: sealed verdicts sent (… endpoints)`.
- **Your first round will probably show only the first line.** The validator pays to probe at most 3 different probe
  suites a round, and our demo miners already use 3. Suites take turns and a newcomer joins the back of the queue,
  so expect to be scored from your second round, and in about 3 rounds of 4 after that.
- **Your result is public** when the round is revealed, on the site and in the round document. You appear as
  `external`. This prints your entry; `"unprobed": true` means it wasn't your turn:

  ```sh
  curl -s https://quantsnare.vercel.app/data/rounds/<N>.json | python3 -c '
  import sys, json
  print([m for m in json.load(sys.stdin)["miners"] if m["hotkey"] == "<your hotkey ss58>"])'
  ```

- **Incentive shows up later than the score.** Weights go on chain sealed, and the chain applies them one to two
  tempos (about 72 to 144 minutes) after the round. Your share starts small because weights use a moving average:
  your first scored round counts for 30%. Look for your hotkey here:

  ```sh
  uv run btcli -n test subnets metagraph 803
  ```

- **A score of 0** means your answers were no better than saying 0.5 for everything.

**What a miner sees.** The round number, 20 labels (`ep-01` … `ep-20`), and each endpoint's answers to its own
probes: text, tokens and logprobs. **What it doesn't see:** provider names, which endpoints are plants, controls or
targets, response times, or other miners' probes and verdicts. After the reveal, all of that except the probes and
response times is public, including your verdicts.

### Write your own

A miner is an HTTP server with two POST routes:

- `/probes` returns a probe suite.
- `/responses` returns `{"sealed": "<hex>"}`: your verdicts, under a drand timelock for the request's `reveal_round`.

The shortest way is to implement `MinerStrategy` (`probes` and `verdicts`) and serve it with `make_miner_app`, both in
`subnet/quantsnare/miner/server.py`. That handles signatures, sealing and size limits. `quantsnare miner --kind` runs
only the built-in kinds, so add yours to `strategy_for` in `miner/adversaries.py` and to the `--kind` choices in
`cli.py`.

If you write your own server, the limits are:

| What | Limit |
|---|---|
| Probe suite | 8 probes; each at most 16 messages, 4,000 characters as JSON and 64 output tokens |
| Verdicts | 512 bytes before sealing (the compact encoding in `protocol.py`) |
| Your reply | HTTP 200 within 10 s, at most 64 KiB, not compressed, no redirects |
| What you receive | signed requests (btauth/1); `/responses` bodies of up to 1.5 MiB |

The message formats are in `subnet/quantsnare/protocol.py`. Copying the reference miner unchanged is allowed and gets scored on its own, because each
installation draws its own secret probe texts. Two miners whose answers are identical share one score.

## Run the whole stack locally

See `RUNBOOK.md`. In short: Docker, an OpenRouter key and a Vercel Blob token in `.env`, then
`docker compose --profile run up -d --build miners` followed by `docker compose --profile run up -d validator`.

## Hackathon notes

- Built for the 2026 Bittensor Global Hackathon (Track 1: Build a Subnet). All code in this repo was written during
  the hackathon, starting 2026-12-10. There is no pre-existing project.
- AI use: built with Claude Code as the coding assistant.
- One mutation family, partial 4-bit mixing, is withheld from this public repo on purpose (`subnet/quantsnare/_withheld/`, gitignored). It
  tests whether detectors catch a fault whose code they can't read.

## License

MIT (see `LICENSE`).
