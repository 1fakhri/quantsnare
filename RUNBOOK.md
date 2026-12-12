# Quantsnare operator runbook

A short guide to running the local subnet. Python runs only in Docker, from `app/`. In a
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
Top up the credit, then restart the validator.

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
   `docker compose --profile run up -d --force-recreate validator miners`. The restart starts a round
   at once; start the miners first if you want every miner probed in it.
7. Verify: `/`, `/rounds/<N>` and `/data/*` return 200; the new round lands in the new store and
   on the site; `quantsnare verify --round <latest>` prints MATCH (older rounds can print
   UNVERIFIABLE once the next commitment replaces theirs, so run it before the restart if you need
   it for an older round); the new host appears in no rendered HTML, JS chunk or tracked file.

Never print the token or the full origin. Deleting the old store (`DELETE /storage/stores/blob/<id>`)
is free and is the only way to end its quota exposure; it needs the owner's approval.
