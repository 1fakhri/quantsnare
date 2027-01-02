#!/usr/bin/env bash
# The only way to run or change the live testnet validator and miners (RUNBOOK.md §8, "Releases").
#   bash subnet/scripts/live.sh release [COMMIT]          build a release (default HEAD); nothing live changes
#   bash subnet/scripts/live.sh deploy RELEASE [--force]  run that release; also how to roll back
#   bash subnet/scripts/live.sh status                    the deployed release, and what really runs
#   bash subnet/scripts/live.sh up                        start the deployed release again
#   bash subnet/scripts/live.sh stop|logs|run ARGS...     docker compose, with the deployed release's file
#
# A release is fixed: an image built from a git commit, that commit's docker-compose.yml, and a copy of
# the withheld mutation pack (not in git, and not in the image: the miners run the same one). Nothing is
# read from the working tree except the pack, when the release is made, and .env. Its name is
# <commit>-<hash of the pack>; its files are in .wallets/live/releases/<name> (gitignored). Containers
# name their release's own image tag and pack directory, so a failed deploy has nothing to switch back.
set -euo pipefail
export MSYS_NO_PATHCONV=1 # Git Bash must not rewrite container paths
cd "$(dirname "${BASH_SOURCE[0]}")/../.."

REPO=quantsnare-subnet
PROJECT=app
PACK=subnet/quantsnare/_withheld
LIVE=.wallets/live # releases/<name>/, current (the deployed release), deployments.log, lock/
STATE=.wallets/testnet/qs-owner-state.json
GUARD=docker-compose.override.yml
ROUND_MAX_S=900                    # a round takes about 6 minutes
SETTLE_S=${QS_LIVE_SETTLE_S:-15}   # a validator that cannot start exits within seconds
SERVICES=(validator-testnet miners-testnet)

die() { echo "live.sh: $*" >&2; exit 1; }
note() { echo "$(date -u +%Y-%m-%dT%H:%M:%SZ) $*" >>"$LIVE/deployments.log"; }
current() { cat "$LIVE/current" 2>/dev/null || true; }
pack_files() { (cd "$1" && find . -type f ! -path '*/__pycache__/*' | LC_ALL=C sort); }
pack_hash() { pack_files "$1" | (cd "$1" && while IFS= read -r f; do echo "$f"; cat "$f"; done) | sha256sum | cut -c1-8; }

compose() { # RELEASE ARGS...: docker compose with that release's file, never the folder's
  local name=$1
  shift
  QS_LIVE_RELEASE="$name" docker compose -p "$PROJECT" --project-directory . \
    -f "$LIVE/releases/$name/docker-compose.yml" --profile testnet "$@"
}

release() {
  local commit name dirty tmp id f
  commit=$(git rev-parse --verify --quiet "${1:-HEAD}^{commit}") || die "unknown commit: ${1:-HEAD}"
  git show "$commit:docker-compose.yml" | grep -F "$REPO:live-\${QS_LIVE_RELEASE" >/dev/null \
    || die "commit ${commit:0:12} is from before releases: its compose file cannot name one"
  [ -f "$PACK/__init__.py" ] || die "no withheld pack at $PACK; the live validator needs it"
  dirty=$(git status --porcelain -- subnet docker-compose.yml)
  if [ -n "$dirty" ]; then
    printf 'WARNING: uncommitted changes, NOT in this release (it is built from commit %s):\n%s\n' \
      "${commit:0:12}" "$dirty" >&2
  fi

  mkdir -p "$LIVE/releases"
  tmp=$(mktemp -d "$LIVE/releases/.new.XXXXXX")
  trap "rm -rf '$tmp'" EXIT
  mkdir -p "$tmp/r/withheld"
  pack_files "$PACK" | while IFS= read -r f; do
    mkdir -p "$tmp/r/withheld/$(dirname "$f")"
    cp "$PACK/$f" "$tmp/r/withheld/$f"
  done
  git show "$commit:docker-compose.yml" >"$tmp/r/docker-compose.yml"
  name="${commit:0:12}-$(pack_hash "$tmp/r/withheld")"
  if [ -d "$LIVE/releases/$name" ] && docker image inspect "$REPO:live-$name" >/dev/null 2>&1; then
    echo "release $name already exists; a release never changes"
    return
  fi

  git -c core.autocrlf=false archive --format=tar "$commit:subnet" | docker build --iidfile "$tmp/image" \
    --build-arg "BASE_IMAGE=${QS_BASE_IMAGE:-python:3.12-slim}" --build-arg "GIT_COMMIT=$commit" \
    --label "org.opencontainers.image.revision=$commit" -
  id=$(cat "$tmp/image")
  docker run --rm --network none "$id" python -c \
    "import sys, importlib.util as u, quantsnare.cli; sys.exit(u.find_spec('quantsnare._withheld') is not None)" \
    || die "the image does not import, or contains the withheld pack; no release was made"

  [ -d "$LIVE/releases/$name" ] || mv "$tmp/r" "$LIVE/releases/$name"
  docker tag "$id" "$REPO:live-$name"
  echo "built release $name; nothing live changed. To run it:"
  echo "  bash subnet/scripts/live.sh deploy $name"
}

container() { # SERVICE: "image|status|restart count|started" of its container, or nothing
  local ids
  ids=$(docker ps -aq --filter "label=com.docker.compose.project=$PROJECT" \
    --filter "label=com.docker.compose.service=$1" --filter label=com.docker.compose.oneoff=False)
  [ -z "$ids" ] || docker inspect --format \
    '{{.Config.Image}}|{{.State.Status}}|{{.RestartCount}}|{{.State.StartedAt}}' "${ids%%$'\n'*}"
}

healthy() { # RELEASE: both containers run it and have not restarted
  local svc
  sleep "$SETTLE_S"
  for svc in "${SERVICES[@]}"; do
    case "$(container "$svc")" in
      "$REPO:live-$1|running|0|"*) ;;
      *) echo "live.sh: $svc did not start, or keeps restarting" >&2; return 1 ;;
    esac
  done
}

block_plain_compose() {
  # Plain `docker compose` merges this file into whatever docker-compose.yml is in the folder, also an
  # old one that would run the working tree. `compose` above passes -f, so it ignores it.
  if [ -e "$GUARD" ] && ! grep -q live.sh "$GUARD"; then
    die "$GUARD exists and is not ours; move its content elsewhere"
  fi
  {
    echo "# Written by subnet/scripts/live.sh: plain 'docker compose up' must not start the live testnet"
    echo "# services with this folder's settings. Use: bash subnet/scripts/live.sh up"
    echo "services:"
    # no networks or volumes: compose would first apply the folder's changes to those, and remove the
    # running containers, before it finds that the image is missing
    printf "  %s: { image: '$REPO:use-subnet-scripts-live.sh', build: !reset null, pull_policy: never, profiles: [testnet], networks: !reset null, network_mode: none, volumes: !reset null }\n" \
      "${SERVICES[@]}"
  } >"$GUARD"
}

undo() { # runs when a deploy fails or is interrupted
  local code=$? name=$1 previous=$2
  trap - EXIT
  trap '' INT TERM HUP
  set +e
  if [ -z "$previous" ]; then
    note "failed $name"
    echo "live.sh: deploy of $name FAILED and there is no previous release to go back to. Check 'live.sh status';" \
      "see RUNBOOK.md §8, \"Back to the setup before releases\"" >&2
  elif compose "$previous" up -d --no-build "${SERVICES[@]}" && healthy "$previous"; then
    note "failed $name, back to $previous"
    echo "live.sh: deploy of $name FAILED; $previous is back" >&2
  else
    note "failed $name, and $previous did not come back"
    echo "live.sh: deploy of $name FAILED and $previous did not come back. Check 'live.sh status'" >&2
  fi
  rmdir "$LIVE/lock"
  [ "$code" -ne 0 ] || code=1
  exit "$code"
}

deploy() {
  local name="${1:-}" force="${2:-}" dir started now previous
  [ -n "$name" ] || die "which release? see: live.sh status"
  dir="$LIVE/releases/$name"
  docker image inspect "$REPO:live-$name" >/dev/null 2>&1 || die "no image $REPO:live-$name; see: live.sh status"
  [ -f "$dir/docker-compose.yml" ] || die "release $name has no compose file"
  [ "$(pack_hash "$dir/withheld")" = "${name##*-}" ] || die "the withheld pack of $name is damaged; delete $dir and make the release again"
  compose "$name" config -q || die "the compose file of $name is not valid"
  # without it the validator starts with no scores, no revealed-round list and no Blob write count
  [ -s "$STATE" ] || die "validator state file $STATE is missing or empty"
  started=$(sed -n 's/.*"last_round_started_at": *\([0-9]\{1,\}\).*/\1/p' "$STATE")
  now=$(date +%s)
  if [ -n "$started" ] && [ $((now - started)) -lt "$ROUND_MAX_S" ] && [ "$force" != --force ]; then
    die "a round started $((now - started)) s ago; a restart now would lose it. Wait, or add --force"
  fi
  mkdir "$LIVE/lock" 2>/dev/null || die "another deploy is running (if not: rmdir $LIVE/lock)"
  trap 'rmdir "$LIVE/lock"' EXIT
  block_plain_compose

  previous=$(current)
  note "deploying $name"
  trap "undo '$name' '$previous'" EXIT
  trap 'exit 130' INT TERM HUP
  compose "$name" up -d --no-build "${SERVICES[@]}"
  healthy "$name"
  echo "$name" >"$LIVE/current.new"
  mv "$LIVE/current.new" "$LIVE/current"
  trap 'rmdir "$LIVE/lock"' EXIT
  note "done $name"
  status
}

status() {
  local svc image state restarts since now_runs deployed d
  deployed=$(current)
  echo "deployed release: ${deployed:-none}"
  echo "running:"
  for svc in "${SERVICES[@]}"; do
    IFS='|' read -r image state restarts since <<<"$(container "$svc")"
    now_runs=${image#"$REPO:live-"}
    if [ -z "$image" ]; then
      echo "  $svc: no container"
    else
      [ "$now_runs" != "$image" ] || now_runs="$image (not a release)"
      echo "  $svc: $now_runs, $state, $restarts restarts, started $since"
    fi
    if [ -n "$deployed" ] && { [ "$now_runs" != "$deployed" ] || [ "$state" != running ]; }; then
      echo "  WARNING: $svc does not run the deployed release; 'live.sh up' starts $deployed"
    fi
  done
  echo "last deployments (UTC):"
  tail -n 6 "$LIVE/deployments.log" 2>/dev/null | sed 's/^/  /' || true
  echo "releases, newest first:"
  for d in $(ls -t "$LIVE/releases" 2>/dev/null); do
    [ ! -f "$LIVE/releases/$d/docker-compose.yml" ] || echo "  $d"
  done
}

with_deployed() { # ARGS...: docker compose with the deployed release
  local name
  name=$(current)
  [ -n "$name" ] || die "nothing deployed yet; see: live.sh release, live.sh deploy"
  compose "$name" "$@"
}

case "${1:-}" in
  release) release "${2:-}" ;;
  deploy) deploy "${2:-}" "${3:-}" ;;
  status) status ;;
  up) with_deployed up -d --no-build "${SERVICES[@]}" ;;
  stop | logs | run) with_deployed "$@" ;;
  *) sed -n '2,7p' "${BASH_SOURCE[0]}" >&2; exit 2 ;;
esac
