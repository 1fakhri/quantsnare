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
# The first deploy saves the setup from before releases as one more release, before-<hash of the pack>.
set -euo pipefail
shopt -s inherit_errexit # a failed step inside $(...) stops the script too
export MSYS_NO_PATHCONV=1 # Git Bash must not rewrite container paths
cd "$(dirname "${BASH_SOURCE[0]}")/../.."

REPO=quantsnare-subnet
PROJECT=app
PACK=subnet/quantsnare/_withheld
LIVE=.wallets/live # releases/<name>/, current (the deployed release), deployments.log, lock/
STATE=.wallets/testnet/qs-owner-state.json
GUARD=docker-compose.override.yml
BEFORE=fde401a                     # the last commit that ran the working tree, in image $REPO:before-live
ROUND_MAX_S=900                    # a round takes about 6 minutes
SETTLE_S=${QS_LIVE_SETTLE_S:-20}   # a validator that cannot reach the chain exits after 10-15 s
SERVICES=(validator-testnet miners-testnet)

die() { echo "live.sh: $*" >&2; exit 1; }
note() { echo "$(date -u +%Y-%m-%dT%H:%M:%SZ) $*" >>"$LIVE/deployments.log"; }
set_current() { echo "$1" >"$LIVE/current.new" && mv "$LIVE/current.new" "$LIVE/current"; }
current() { cat "$LIVE/current" 2>/dev/null || true; }
pack_files() { (cd "$1" && find . -type f ! -path '*/__pycache__/*' | LC_ALL=C sort); }
pack_hash() { pack_files "$1" | (cd "$1" && while IFS= read -r f; do echo "$f"; cat "$f"; done) | sha256sum | cut -c1-8; }

compose() { # RELEASE ARGS...: docker compose with that release's file, never the folder's
  local name=$1
  shift
  QS_LIVE_RELEASE="$name" docker compose -p "$PROJECT" --project-directory . \
    -f "$LIVE/releases/$name/docker-compose.yml" --profile testnet "$@"
}

copy_pack() { # the pack in the folder to directory $1
  local f
  [ -f "$PACK/__init__.py" ] || die "no withheld pack at $PACK; the live validator needs it"
  mkdir -p "$1"
  pack_files "$PACK" | while IFS= read -r f; do
    mkdir -p "$1/$(dirname "$f")"
    cp "$PACK/$f" "$1/$f"
  done
}

full_build_like() { # COMMIT: the tag of a full build here with the same dependencies, or nothing
  local tag rev on
  for tag in $(docker image ls "$REPO" --format '{{.Tag}}'); do
    [[ "$tag" == live-* ]] || continue
    IFS='|' read -r rev on <<<"$(docker image inspect --format \
      '{{with .Config.Labels}}{{index . "org.opencontainers.image.revision"}}|{{index . "quantsnare.built-on"}}{{end}}' \
      "$REPO:$tag")"
    if [ -n "$rev" ] && [ -z "$on" ] && git diff --quiet "$rev" "$1" -- \
      subnet/Dockerfile subnet/pyproject.toml subnet/uv.lock 2>/dev/null; then
      echo "$tag"
      return
    fi
  done
}

release() {
  local commit name dirty tmp id base args
  commit=$(git rev-parse --verify --quiet "${1:-HEAD}^{commit}") || die "unknown commit: ${1:-HEAD}"
  git show "$commit:docker-compose.yml" | grep -F "$REPO:live-\${QS_LIVE_RELEASE" >/dev/null \
    || die "commit ${commit:0:12} is from before releases: its compose file cannot name one"
  dirty=$(git status --porcelain -- subnet docker-compose.yml)
  if [ -n "$dirty" ]; then
    printf 'WARNING: uncommitted changes, NOT in this release (it is built from commit %s):\n%s\n' \
      "${commit:0:12}" "$dirty" >&2
  fi

  mkdir -p "$LIVE/releases"
  tmp=$(mktemp -d "$LIVE/releases/.new.XXXXXX")
  trap "rm -rf '$tmp'" EXIT
  copy_pack "$tmp/r/withheld"
  git show "$commit:docker-compose.yml" >"$tmp/r/docker-compose.yml"
  name="${commit:0:12}-$(pack_hash "$tmp/r/withheld")"
  if [ -d "$LIVE/releases/$name" ] && docker image inspect "$REPO:live-$name" >/dev/null 2>&1; then
    echo "release $name already exists; a release never changes"
    return
  fi

  args=(--build-arg "BASE_IMAGE=${QS_BASE_IMAGE:-python:3.12-slim}")
  base=$(full_build_like "$commit")
  if [ -n "$base" ] && [ -z "${QS_BASE_IMAGE:-}" ] && git cat-file -e "$commit:subnet/Dockerfile.release" 2>/dev/null; then
    echo "same dependencies as $base: building on that image, no network needed"
    args=(-f Dockerfile.release --build-arg "BASE=$REPO:$base" --label "quantsnare.built-on=$base")
  fi
  git -c core.autocrlf=false archive --format=tar "$commit:subnet" | docker build --iidfile "$tmp/image" \
    "${args[@]}" --build-arg "GIT_COMMIT=$commit" \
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

save_before() { # the setup from before releases, pinned, as a release; prints its name
  local name tmp at="./$LIVE/releases/\${QS_LIVE_RELEASE}"
  name="before-$(pack_hash "$PACK")"
  if [ ! -d "$LIVE/releases/$name" ] || ! docker image inspect "$REPO:live-$name" >/dev/null 2>&1; then
    docker image inspect "$REPO:before-live" >/dev/null 2>&1 \
      || die "no image $REPO:before-live, so a failed first deploy could not go back; nothing changed"
    mkdir -p "$LIVE/releases"
    tmp=$(mktemp -d "$LIVE/releases/.new.XXXXXX")
    copy_pack "$tmp/withheld"
    git -c core.autocrlf=false archive --format=tar "$BEFORE" subnet | tar -x -C "$tmp"
    mkdir -p "$tmp/subnet/quantsnare/_withheld" # the mount point; its parent is mounted read-only
    git show "$BEFORE:docker-compose.yml" | sed -e "s#image: $REPO:dev#image: $REPO:live-\${QS_LIVE_RELEASE}#" \
      -e "s#^\( *\)- \./subnet:/app/subnet#\1- $at/subnet:/app/subnet:ro\n\1- $at/withheld:/app/subnet/quantsnare/_withheld:ro#" \
      >"$tmp/docker-compose.yml"
    if [ -d "$LIVE/releases/$name" ]; then rm -rf "$tmp"; else mv "$tmp" "$LIVE/releases/$name"; fi
    docker tag "$REPO:before-live" "$REPO:live-$name"
  fi
  echo "$name"
}

chain_answers() { # RELEASE: its own code can connect to the chain (no wallet, no secrets)
  docker run --rm "$REPO:live-$1" python -c \
    "import asyncio; from quantsnare.chain import Chain; asyncio.run(asyncio.wait_for(Chain(None).connect('test'), 40))" 2>&1 | tail -n 1 >&2
}

container() { # SERVICE: "image|status|restart count|started" of its container, or nothing
  local ids
  ids=$(docker ps -aq --filter "label=com.docker.compose.project=$PROJECT" \
    --filter "label=com.docker.compose.service=$1" --filter label=com.docker.compose.oneoff=False)
  [ -z "$ids" ] || docker inspect --format \
    '{{.Config.Image}}|{{.State.Status}}|{{.RestartCount}}|{{.State.StartedAt}}' "${ids%%$'\n'*}"
}

healthy() { # RELEASE: both containers run it, and do not restart during a second wait
  # Docker never resets the restart count of a running container, so one failed start must not count.
  local svc image state restarts since first=""
  sleep "$SETTLE_S"
  for svc in "${SERVICES[@]}"; do
    IFS='|' read -r image state restarts since <<<"$(container "$svc")"
    first+="$svc=$restarts "
  done
  sleep "$SETTLE_S"
  for svc in "${SERVICES[@]}"; do
    IFS='|' read -r image state restarts since <<<"$(container "$svc")"
    if [ "$image|$state" != "$REPO:live-$1|running" ] || [[ "$first" != *"$svc=$restarts "* ]]; then
      echo "live.sh: $svc did not start, or keeps restarting; its last lines:" >&2
      compose "$1" logs --no-log-prefix --tail 3 "$svc" 2>&1 | cut -c1-300 >&2
      return 1
    fi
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
    echo "live.sh: deploy of $name FAILED and there is no previous release to go back to. Its containers may" \
      "still be there: see 'live.sh status' and 'docker logs <container>'" >&2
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
  # a running validator survives an outage, but a new one cannot start during it
  chain_answers "$name" || die "the chain cannot be reached; nothing changed. Try again when it answers"
  mkdir "$LIVE/lock" 2>/dev/null || die "another deploy is running (if not: rmdir $LIVE/lock)"
  trap 'rmdir "$LIVE/lock"' EXIT

  previous=$(current)
  if [ -z "$previous" ] && [ -n "$(container "${SERVICES[0]}")$(container "${SERVICES[1]}")" ]; then
    previous=$(save_before) # first deploy, over the setup from before releases
    set_current "$previous" # also what 'live.sh up' starts if this deploy is killed
  fi
  block_plain_compose
  note "deploying $name"
  trap "undo '$name' '$previous'" EXIT
  trap 'exit 130' INT TERM HUP
  compose "$name" up -d --no-build "${SERVICES[@]}"
  healthy "$name"
  set_current "$name"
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
