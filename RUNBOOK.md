# Quantsnare operator runbook

A short guide to running the subnet: the local chain (§1-7) and Bittensor testnet (§8). Python runs only in Docker, from `app/`. In a
non-interactive shell, add `-T` and `</dev/null` to `docker compose run`.

## 1. Bootstrap (once per fresh chain)

```sh
docker compose up -d chain
docker compose run --rm dev uv run python scripts/localnet_bootstrap.py --miners 9
```

The bootstrap creates the wallets under `.wallets/` and funds them from //Alice. It registers the
subnet, registers 1 validator and 9 miner hotkeys, and stakes the validator. It then raises the
activity cutoff, and writes `.wallets/localnet.json` and `.wallets/miner_kinds.json`. It is
idempotent: on a chain that still has the subnet, it reuses it.

The cutoff step signs a sudo call with //Alice, whose key is public. The script refuses that call
unless the network is `ws://chain:9944`, or `ws://` on `127.0.0.1` or `localhost`.

## 2. Start the stack

1. Copy `.env.example` to `.env` and fill in the validator secrets: `OPENROUTER_API_KEY`,
   `BLOB_READ_WRITE_TOKEN`, `BLOB_BASE_URL` and the revalidate pair. `.env` is gitignored. The
   processes refuse to start on empty or placeholder secrets.
2. Start the miners and the validator:

```sh
docker compose --profile run up -d --build miners   # 9 demo miners, ports 8091-8099
docker compose --profile run up -d validator        # the round loop
```

- The miners get no `.env`, no OpenRouter or Blob secrets, and no validator wallet.
- The miners run from the built image, so rebuild with `--build` after code changes.
- The validator runs from the bind-mounted source, so it picks up code changes on its next restart.

## 3. Round cadence

`QS_ROUND_SECONDS` is the time between round starts. The code default is 7200 (2 h); the live
`.env` sets 21600 (6 h) to keep OpenRouter spend inside the credit. Each round makes 4 Blob writes,
so 7200 s gives about 1,440 writes per 30 days. A change applies at the next validator restart.
A restart does not start a round at once: the validator waits until the next one is due (§8,
"Restarts and forcing a round").

Between rounds, the validator re-submits its EMA weights so the chain never marks it inactive.
This costs no Blob writes and no OpenRouter calls. When `set_weights` keeps failing, the retries
back off: 12 s, 24 s, 48 s and so on, but never less often than once per keep-alive interval.

## 4. Check a round

- Logs: `docker compose logs -f validator`. Each round logs its health check, the commit block,
  the spend, then `round N revealed: caught …, false accusations …, $…`.
- Site: `https://quantsnare.vercel.app/rounds/<N>`, where "Verify plan hash" should show ✓ MATCH.
  `/` and `/miners` show the latest figures.
- Chain check:
  `docker compose run --rm dev uv run quantsnare verify --round <N> --validator <SS58>`.
  Verify the latest round: older commitments can be pruned (the command then prints UNVERIFIABLE,
  never MISMATCH).

## 5. Env settings: spend caps and excluded providers

| Setting | Default | What it does |
|---|---|---|
| `QS_SET_SPEND_CAP_USD` | 0.18 | Budget per unique probe set (identical suites are one set). Each call is reserved at a uniform worst case before it is sent. |
| `QS_ROUND_SPEND_CAP_USD` | 0.54 | Hard ceiling per round, health checks included. At most floor(round / set) sets are probed per round, by fair rotation. |
| `QS_FALLBACK_PRICE_PER_1K_USD` | 0.001 | Price used for calls without a listed price. |
| `QS_HEALTH_TIMEOUT_S` | 20 | Timeout for each pre-round health call. Endpoints that fail sit that round out. |
| `QS_EXCLUDED_CLEAN_PROVIDERS` | `wafer/fp8` | Comma-separated slugs that are never a control or a plant base and never the reference. They can still be targets. `scripts/calibrate_reference.py` collect mode uses the same setting. |
| `QS_BLOB_MAX_WRITES_30D` | 1500 | Rolling 30-day cap on Blob writes. Past the cap, writes are skipped and logged, and rounds go on. |

When OpenRouter credit runs out, the validator writes `paused_credit` and starts no new rounds.
Top up the credit, then restart the validator; the next round starts when it is due (§8 shows how to
force one).

## 6. Blob write counter: two caveats

The rolling 30-day write counter is kept in the validator state file,
`.wallets/<QS_WALLET_NAME>-state.json`.

- **Don't run `quantsnare blob-selftest` while the validator runs.** Both processes read the state
  file, count their own writes and save it, so the last one to save drops the other's writes. The
  counter then under-counts. Stop the validator first, or accept a few uncounted writes.
- **Deleting `.wallets` resets the counter to 0.** The Blob store still remembers the writes of
  the last 30 days, so a reset counter can let the validator pass the Hobby limit (2,000 advanced
  operations per 30 days; going over locks the store for 30 days). Back up the state file before
  wiping `.wallets`, or lower `QS_BLOB_MAX_WRITES_30D` for the next 30 days.

## 7. Rotating the Blob store

Rotate when the store origin (`https://<id>.public.blob.vercel-storage.com`) has been published:
anyone holding it can spend the account's Blob read quota directly. Hobby quotas are per account,
not per store, so a retired store stays a quota risk until it is deleted. Last rotation: 2026-12-12,
`quantsnare-rounds` → `quantsnare-public-2` (the old store is kept, not deleted).

1. Pick a gap between rounds: `docker compose --profile run logs --since 30m validator` shows only
   weight keep-alives. Stop the writer: `docker compose --profile run stop validator`.
2. Create a public store in the same Vercel team: `POST https://api.vercel.com/storage/stores/blob?teamId=…`
   with `{"name": "…", "access": "public", "region": "iad1"}` (1 advanced operation).
3. Get its read-write token: the secrets endpoint needs a dashboard sudo challenge, so connect the
   store to the project instead (`POST /v1/storage/stores/<id>/connections` with `projectId`,
   `envVarEnvironments`, `envVarPrefix`, `"type": "integration"`) and read the created env var with
   `GET /v1/projects/<project>/env/<envId>`. The public origin is
   `https://<token part 4, lowercased>.public.blob.vercel-storage.com`.
4. Copy every object byte for byte: list the old store, download each object, PUT it to the new one
   with the same pathname, `x-content-type` and `x-cache-control-max-age`, then compare sha256 of
   each pair. Add every list, create and PUT to `blob_writes` in
   `.wallets/qs-validator-state.json` while the validator is stopped (unix-time floats).
5. Switch `BLOB_READ_WRITE_TOKEN` and `BLOB_BASE_URL` in `app/.env`, `ht/.secrets/quantsnare.env`,
   the 1Password item "Quantsnare Vercel Blob rw token" (`credential` = token, `store` = bare URL),
   and the Vercel project env (Production and Preview). Move the project's store connection from the
   old store to the new one so the dashboard shows the right store.
6. Redeploy production from `app/web`, then
   `docker compose --profile run up -d --force-recreate validator miners`. The restart waits
   until the next round is due; to get a round in the new store now, stop the validator, run
   `docker compose --profile run run --rm -T validator uv run quantsnare validator --once </dev/null`,
   then start it again.
7. Verify: `/`, `/rounds/<N>` and `/data/*` return 200; the new round lands in the new store and
   on the site; `quantsnare verify --round <latest>` prints MATCH (older rounds can print
   UNVERIFIABLE once the next commitment replaces theirs, so run it before the restart if you need
   it for an older round); the new host appears in no rendered HTML, JS chunk or tracked file.

Never print the token or the full origin. Deleting the old store (`DELETE /storage/stores/blob/<id>`)
is free and is the only way to end its quota exposure; it needs the owner's approval.

## 8. Bittensor testnet

Live since 2026-12-27: **netuid 803** on testnet (`QS_NETWORK=test`,
`wss://test.finney.opentensor.ai:443`). The local-chain stack (`--profile run`) is stopped; only the
testnet validator publishes rounds. Round ids continue the local ones (the store index is shared); the first
testnet round does not record the new subnet's incentive against the last local round.

### Accounts and files

| What | Where |
|---|---|
| Coldkey `qs-owner` `5GVsE7JZiLTJ6adJ6mJoTi8offSzQrE4HRuMdkLsFUKJK6Tc` | `ht/.secrets/bittensor-wallets/qs-owner` (outside the repo), mounted **read-only** into `testnet-deploy` and `validator-testnet` only. It pays the lock, the burns, the stake and every plan commitment. |
| Validator hotkey `qs-owner/validator` `5E2Z7ua4WdUxqoQ3V78KqiFr4v5zQ61Py6s11K8RjCEWRbRG` | next to the coldkey. It is also the subnet-owner hotkey, so it is uid 0 with no registration burn. |
| 9 miner hotkeys `qs-tn-miners/miner-1..9` | `.wallets/testnet/qs-tn-miners` (gitignored; hotkeys only, no coldkey file). The `qs-owner` coldkey registered them. |
| Deploy state | `.wallets/testnet/testnet.json` (netuid, hotkeys, every extrinsic), `testnet-deploy.log`, `miner_kinds.json` |
| Releases | image `quantsnare-subnet:live-<release>` and `.wallets/live/releases/<release>` (compose file and withheld pack); `.wallets/live/current` names the deployed one (see "Releases") |
| Withheld mutation pack | written in `subnet/quantsnare/_withheld` (gitignored); each release has its own copy, mounted **read-only** into `validator-testnet` only. It is in no image and no miner container. |
| Validator state | `.wallets/testnet/qs-owner-state.json` (last round start, revealed rounds, EMA, rotation, Blob write log; seeded from `qs-validator-state.json` at the switch so the 30-day write counter carried over) |

### Deploy (once)

```sh
docker compose run --rm -T testnet-deploy uv run --no-sync python scripts/testnet_deploy.py --dry-run
docker compose run --rm -T testnet-deploy uv run --no-sync python scripts/testnet_deploy.py --tip-tao 0.01 --max-tip-tao 0.15
```

- The dry run prints every planned extrinsic at its worst-case price, the reserve, the next
  registration window and the tips recent windows were won with. The real run re-checks the chain
  before every step and refuses any step that would take this deploy past **2.0 TAO spent** in total
  across runs, or the coldkey below the 0.2 TAO reserve. Spent is the larger of two measures:
  - the costs in `testnet.json`: every recorded fee, plus the lock, burn or stake of each successful
    extrinsic; a `pending` entry written **before** each submit, charged at its worst case until it
    settles (it stays charged if the process dies or the RPC call raises after the submit; a re-run
    waits out its mortal era, then keeps it as `assumed` if the chain shows its effect, else drops
    it); and `adopted` entries for anything the chain shows done with no entry at all;
  - the drop from `baseline_balance_tao`, recorded once and never overwritten (it also counts the
    validator's commitment fees since then, ~0.0004 TAO a round).
  A top-up only lowers the second measure, so it cannot raise the cap; a spend the file never saw
  still shows in the second. The stake counts as done when a successful `add_stake` is on record or
  the coldkey's stake on the validator is worth at least half the planned stake.
- It is idempotent: a subnet the coldkey already owns (from `testnet.json`, else found on chain via
  the validator hotkey) is reused, never registered again. Re-running finishes whatever is missing.
- **Subnet registration is a race.** `NetworkRateLimit` is 720 blocks chain-wide, and on
  2026-12-25 every window was taken in its first block, ordered by tip (0.001-0.12 TAO). The script
  signs ahead and sends when the head is the block before the window opens (the pool validates
  against the next block). A lost window costs nothing (the pool drops the loser); the tip rises per
  window up to `--max-tip-tao`.
- A new subnet's registration burn starts at 0.1 TAO and rises ×1.26 per registration, decaying
  with `burn_half_life` (360 blocks by default). The script sets the owner hyperparameter
  `burn_half_life` to 1 block, then registers each hotkey only once the burn is ≤ 0.005 TAO.
- No sudo and no //Alice: the bootstrap's activity-cutoff and freeze-window steps are local only.
  Every other hyperparameter stays at the testnet default.

Extrinsics (also in `testnet.json`; explorer: `https://test.taostats.io/extrinsic/<block>-<index>`):

| Step | Extrinsic (block-index) | Hash | Paid (TAO) |
|---|---|---|---|
| register_subnet | [`8754235-0006`](https://test.taostats.io/extrinsic/8754235-0006) | `0x0846234f662ec12631338e8b2a94e083e16756ff452ac25aa6c5032cc470fc5a` | 1.011732 (lock 1.0 + fee 0.011732, which includes the 0.01 tip) |
| start_call | [`8754236-0007`](https://test.taostats.io/extrinsic/8754236-0007) | `0xe4b999b1d855f0c318069bfab14cefa969b0342c37119ef01aab8f745f08089e` | 0.000172 (fee) |
| set burn_half_life | [`8754239-0006`](https://test.taostats.io/extrinsic/8754239-0006) | `0x48de77b6d4cee4d7e6a6b02d466aa788e2097e6a993d657769d705333089d3c3` | 0.000172 (fee) |
| register miner-1 | [`8754248-0006`](https://test.taostats.io/extrinsic/8754248-0006) | `0x03c608933e4127d914dedc4f2a17e0c1465ca363e4f32804211deed39e24c382` | 0.004966 (burn + fee) |
| register miner-2 | [`8754251-0007`](https://test.taostats.io/extrinsic/8754251-0007) | `0x6816349bef0e1d7830d01330f31a789928f1be01798f432df64659e5cb9bb3bb` | 0.001700 (burn + fee) |
| register miner-3 | [`8754254-0006`](https://test.taostats.io/extrinsic/8754254-0006) | `0xc01b9a0f027970cc16cc5839ed32e9f6778a7d44954f1242a599932b7f553e51` | 0.001590 (burn + fee) |
| register miner-4 | [`8754257-0007`](https://test.taostats.io/extrinsic/8754257-0007) | `0xb1454c0eb09761a68a937234b1f0845933945e5ec2c9efa27218c8aafad78bdf` | 0.001590 (burn + fee) |
| register miner-5 | [`8754260-0006`](https://test.taostats.io/extrinsic/8754260-0006) | `0x2c79f331cdd87219cba2ad726cf8b31d4854ca351b88dff2d7c4d14a56263b10` | 0.001590 (burn + fee) |
| register miner-6 | [`8754263-0006`](https://test.taostats.io/extrinsic/8754263-0006) | `0x535e88fb6279af7bc30b58edc163b638f46822ab6755115fc62b6edd2a28970a` | 0.001590 (burn + fee) |
| register miner-7 | [`8754266-0008`](https://test.taostats.io/extrinsic/8754266-0008) | `0xc6306f19fc1908f69014f93281047386b79ff5dbcb4017eb07192c97e6d9c152` | 0.001590 (burn + fee) |
| register miner-8 | [`8754269-0006`](https://test.taostats.io/extrinsic/8754269-0006) | `0x9954e00814a0342f3b5a641530d2a50197a86dab18f893f290a5f78fbed5d42c` | 0.001590 (burn + fee) |
| register miner-9 | [`8754272-0006`](https://test.taostats.io/extrinsic/8754272-0006) | `0xf55b81a45d3c78116f30c11ea23b47497542cdb84b07fd2924c2aeebcc67a1b9` | 0.001590 (burn + fee) |
| add_stake | [`8754275-0006`](https://test.taostats.io/extrinsic/8754275-0006) | `0x18eec0b73c5a9024a1b4552b0f80d849ff070321de2c2666275323c5cecd9aa4` | 0.200831 (stake 0.2 + fee) |

Total spent: **1.228652 TAO** (balance 22.000000 → 20.771348; the deploy cap is 2.0 TAO).

### Run

```sh
bash subnet/scripts/live.sh up      # the deployed release: 9 demo miners and the validator
bash subnet/scripts/live.sh logs -f validator-testnet
```

On a new machine, make and deploy a release first (next section). Always use `live.sh` for these two
services: plain `docker compose --profile testnet up` refuses to start them (`No such image`).

- Axons: all 9 demo miners run in one container on this host and advertise
  `172.29.16.10:8091-8099`, a fixed address on the `qs-testnet` bridge network
  (`172.29.16.0/24`). The validator container is on the same network. Nobody else can reach these
  miners; an external miner serves its own public IP and port.
- **The validator dials only public axons on testnet** (SSRF guard: anyone can register a hotkey and
  publish `127.0.0.1`, `169.254.169.254` or a LAN address). Unparseable, private, loopback,
  link-local, shared, reserved and multicast addresses are skipped (one INFO line per round with the
  uids, no addresses); IPv4-mapped IPv6 is unwrapped first. `QS_AXON_ALLOW=172.29.16.10:8091-8099`
  (exact `ip:port` / `ip:lo-hi` pairs, comma-separated) admits our own demo miners. Site-local,
  6to4, Teredo and NAT64 IPv6 are refused explicitly; the URL is built from the checked address and
  redirects are never followed. Only the local-chain `validator` (`--profile run`) sets
  `QS_ALLOW_PRIVATE_AXONS=1` to dial its private docker-network miners; the validator refuses to
  start with that flag on test or finney, and the RPC endpoint's name never turns it on.
- The testnet miners accept only validators with a permit and at least 1000 alpha
  (`QS_MIN_VALIDATOR_STAKE`, left at its default; compose does not set it). Our validator clears it
  with about 8,100 alpha (the subnet-owner hotkey's lock alpha, the 0.2 TAO stake and the owner cut).
- Both containers have `restart: unless-stopped`: they come back with Docker after a reboot, unless
  you stopped them. Docker Desktop itself must start at sign-in (Settings → General → "Start
  Docker Desktop when you sign in to your computer").
- Back to the local chain: `bash subnet/scripts/live.sh stop validator-testnet miners-testnet` first, then
  `docker compose --profile run up -d miners validator`. Never run both validators at once: they
  share the Blob store and its write budget.

### Releases

Both testnet services run a **release**: an image built from a git commit, that commit's
`docker-compose.yml`, and a copy of the withheld pack. Edits in the folder never reach them. A restart
or a reboot needs no command and keeps the same release. Only `live.sh deploy` changes it. `.env` is not
part of a release: `live.sh up` and `deploy` read the current one, a restart or a reboot does not.

**Release new code.** Commit first. Everything comes from the commit you name, so it is safe while someone
else is editing the folder: uncommitted changes are listed in a warning and left out. Only the pack is
copied from the folder, because it is not in git.

```sh
bash subnet/scripts/live.sh release <commit>   # default HEAD; prints the release name; nothing live changes
bash subnet/scripts/live.sh deploy <release>   # recreates both containers, checks them, shows the status
```

- The name is `<commit>-<hash of the pack>`, so an edit to the pack alone is also a new release.
- `release` needs no network if an image on this machine was fully built with the same `Dockerfile`,
  `pyproject.toml` and `uv.lock`; otherwise it needs Docker Hub, ghcr.io, Debian and PyPI.
- `deploy` refuses if anything of the release is missing or damaged, if the validator state file is
  missing, if the chain cannot be reached (a running validator survives an outage, a new one cannot
  start), or if a round started in the last 15 minutes (a restart would lose it; `--force` skips only
  this last check).
- It then watches both containers for 40 s. If one is not running or still restarts in the second half,
  or you interrupt it, `deploy` starts the previous release again and exits with an error. One failed
  start that recovers is fine.
- The state file is not part of a release. The new container reads the same one and waits until the
  next round is due.

**See what is live:** `bash subnet/scripts/live.sh status` shows the deployed release, the release and state
of each container (with a warning if they differ), the last deployments and the releases on this machine.
Each process also logs `code version: <commit>` when it starts. After a deploy that was killed or cut off
by a power failure, `status` shows the difference: run `live.sh up` to start the deployed release again,
then `rmdir .wallets/live/lock`.

**Roll back:** deploy an older release from that list. Its image, compose file and pack come back together.
The release `before-<hash>` is the setup from before releases: the code of `fde401a`, not the folder's. The
first `deploy` saves it, and goes back to it by itself if it fails.

```sh
bash subnet/scripts/live.sh deploy <older release>
```

Old releases stay until you remove them (`docker image rm quantsnare-subnet:live-<release>`, and
`.wallets/live/releases/<release>`). `docker image prune -a` deletes the image of every release
that is not running, also `before-...`, and with them the roll-back.

**Plain `docker compose`** cannot start the two live services. Their image tag needs a release name, and
`deploy` writes a gitignored `docker-compose.override.yml` that blocks them even if an older
`docker-compose.yml` is checked out. Do not get around it with `-f`.

### Restarts and forcing a round

A validator start is not a round. Each round saves its start time (`last_round_started_at` in the
validator state file) before its first paid call. On start, the next round is due at that time +
`QS_ROUND_SECONDS`:

| At start | What happens |
|---|---|
| Not due yet | It waits, with weight keep-alives from the first second. |
| Due or overdue | One round after `QS_STARTUP_GRACE_SECONDS` (150 s in compose, so the miners are serving), then the usual spacing. Missed rounds are not caught up. The round sets the weights; if it fails, a keep-alive follows at once. |
| The last round crashed or was killed | It counts as started: no second paid try until the next interval. |
| State file from before this setting | The newest round's start time in the public index is used. |
| Public index unreadable when a round is due | The round is skipped and stays due (see below). |
| Start time unreadable or in the future, or the state file is corrupt | Counts as a round started now, saved once: it waits one interval, and more restarts do not extend the wait. |
| No round ever | One round after the grace. |

The log line `first round in N s` shows the decision. If the start time cannot be saved (disk
full), the round fails before it spends anything.

**Force a round now** (OpenRouter spend, 4 Blob writes) with a one-off `--once` container. Stop the
service first: the two would share the state file and the Blob counter.

```sh
bash subnet/scripts/live.sh stop validator-testnet
bash subnet/scripts/live.sh run --rm --no-deps -T validator-testnet uv run --no-sync quantsnare validator --once </dev/null
bash subnet/scripts/live.sh up   # always: a stopped service stays down after a reboot
```

`run` containers have no restart policy, so the forced round cannot repeat, and the
service then counts from it. Never put `--once` in the service command: every automatic restart
would run a paid round.

A refused start (missing or placeholder secret) exits before it touches the wallet, the chain, the
store or the state file. Docker retries it with a growing delay, up to 1 minute. Check with
`bash subnet/scripts/live.sh logs --tail 20 validator-testnet`.

### If the public index cannot be read

`index.json` holds the round history and is rewritten whole by every round, so the validator never
treats a failed read as an empty history. A network error, a timeout, any status but 200, invalid
JSON, or an index that lacks a revealed round it already saw is **unreadable**. So is a 404, unless
this validator never saw an index. It then:

- reads again after 5, 15 and 45 s, before any paid call;
- skips the round if that fails: no OpenRouter call, no commit, no Blob write, no recorded start. The
  log says `round skipped, nothing spent or written: <reason>`;
- tries again after 5 min, doubling up to 1 h. Keep-alives go on and the round stays due.

The revealed rounds of the last index read or written are kept as `published_rounds` in the state
file. An index write that would drop one of them is refused (`index.json not written: it would drop
revealed rounds [...]`), unless it fell out of the 50-round window.

If the index is really gone or damaged, stop the validator and put a good copy back in the store (a
saved `https://quantsnare.vercel.app/data/index.json`, or one rebuilt from the `rounds/<N>.json`
documents, which are never deleted). Only to start an empty history on purpose: set
`"published_rounds": null` in the state file while the validator is stopped.

### If the drand beacon cannot be reached

Sealed verdicts open only with the signature that drand publishes for the reveal round. The validator
fetches it once per round and tries five public relays in turn (`quantsnare/beacon.py`; Cloudflare's
first). It checks each answer against a payload it sealed itself, so a false signature is skipped like a
dead relay.

- **Before a round:** if no relay returns the round of 30 s ago, the round is skipped like one with an
  unreadable index: nothing spent or written, tries after 5 min, doubling up to 1 h, keep-alives go on. The
  log says `round skipped, nothing spent or written: no drand relay returned a recent round`.
- **At the reveal:** it asks again for up to 1 h (never more than half of `QS_ROUND_SECONDS`), with
  keep-alives. Without a signature the round is published as `failed` (`"reason": "beacon_unreachable"`
  in its `index.json` entry), nobody is scored, and EMA and weights stay as they were. The round's
  OpenRouter spend is lost; the next round starts on time. Don't restart or deploy during this wait: that
  loses the round. `live.sh deploy` only checks the first 15 minutes of a round.
- A malformed verdict, or one sealed to another round, still scores 0. Miners can't cause either case above.

Test the relays from this PC (free, no keys):

```sh
docker compose run --rm -T --no-deps dev uv run --no-sync pytest -q -s -m live tests/integration/test_beacon_live.py
```

### If our own connection or OpenRouter drops during a round

From the first `/probes` request to the last `/responses` reply, the validator checks its own connection every
5 s: one free GET request to OpenRouter and two drand relays (`quantsnare/uplink.py`). Any HTTP answer counts
as online. After two misses in a row it stops the paid calls and publishes the round as `failed` with
`"reason": "validator_offline"`. If the reveal is too close for miners to seal (a stalled chain read, a suspended
PC), the reason is `too_late_to_seal`. If OpenRouter's own free check gets no answer or a 5xx twice in a row
while the probes run, the reason is `provider_unreachable`; after the probes it no longer matters. Nobody is
scored, EMA and weights stay as they were, and the next round
comes after the usual interval.

- If Blob is out of reach too, the `failed` entry is written later: tries after 5 min, doubling up to 1 h.
- With fewer than 7 plants or 2 controls available, "all clean" or "all flagged" would win, so the round is `failed`
  too (`too_few_scorable`). Only the validator's own canary calls decide which endpoints are available: up to 5
  one-token calls per endpoint, spread over the probes, about $0.001 a round and never more than $0.008.
  Miners' calls have no say, and each probe set has its own share of the provider calls.
- A provider's 429 is waited out (the call goes back in its queue for 10 s or more) and counts as no failure.
- The other providers that plants call (fp4 endpoints, the sibling model) are checked before the plan. The log
  says `no plant may use <slug> for <model> this round` when one fails, and other mutations are drawn.
- A plant that mixes two providers is out if either one stops answering. `served` in the revealed round document
  gives its answered calls and how many the other provider answered, to compare with the share in its params.
- `provider calls per set: ...` in the log gives each set's mean and worst call time and its probes cut short. With
  three sets, an honest one keeps all its calls up to a mean of about 3 s even if the others hang.
- The live test above also shows which of the checked hosts answer.

### `testnet_deploy.py` and mainnet, and the memory limit

- `testnet_deploy.py` accepts only `test` and its known endpoint. Anything else needs
  `--allow-mainnet-and-spend-real-tao`.
- `validator-testnet` may use 2 GB of memory; past that Docker restarts it, and the round in progress is lost.

### Verify a testnet round

```sh
docker compose run --rm --no-deps -T -e QS_NETWORK=test dev uv run --no-sync quantsnare verify --round <N> --validator 5E2Z7ua4WdUxqoQ3V78KqiFr4v5zQ61Py6s11K8RjCEWRbRG
```

First testnet rounds: 11 (plan committed at block 8754538) and 12 (block 8754675), both `MATCH`; round 11
still verifies from the node's state at its commit block after round 12 replaced the commitment. Round 12 was
started by a validator restart, and round 13 by the restart that deployed the axon guard, so the
6 h cadence counts from 2026-12-27 20:17 UTC.

Weights: `subnet_hyperparameters` gives `commit_reveal_weights_enabled` true and
`commit_reveal_period` 1, so the validator commits timelocked weights and the chain reveals them a
tempo (360 blocks, ~72 min) later.

### Cadence and the chain's limits

| Limit (testnet default) | Value | Against the 6 h cadence (1,800 blocks) |
|---|---|---|
| `weights_rate_limit` | 100 blocks | one set per round plus keep-alives every max(105, cutoff/2) blocks: never near it |
| activity cutoff | 5,000 blocks (~16.7 h; factor 13,889 × tempo 360) | weights are set at least every 1,800 blocks (each round), keep-alive every 2,500: the validator never goes inactive |
| tempo | 360 blocks (~72 min) | weights reach incentive within ~2 tempos of a round |
| `serving_rate_limit` | 50 blocks | miners re-serve only when their address changes |
| `immunity_period` | 5,000 blocks | the demo miners can be pruned only if the subnet fills its 256 uids |

Risk: if the validator is down for more than ~16.7 h it is marked inactive and its weights stop
counting until it sets them again. It restarts with Docker and sets them within minutes (keep-alive
or the overdue round), so only a host that stays off, or Docker not starting, causes this.
