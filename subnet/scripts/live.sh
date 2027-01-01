#!/usr/bin/env bash
# The only way to change the code the live testnet validator and miners run (RUNBOOK.md §8,
# "Releases"). Run on the Docker host, from anywhere:
#   bash subnet/scripts/live.sh release [COMMIT]          build a release (default HEAD); nothing live changes
#   bash subnet/scripts/live.sh deploy RELEASE [--force]  run that release; also how to roll back
#   bash subnet/scripts/live.sh status                    what runs now, and the releases to choose from
#
# A release is an image built from a git commit (never from the working tree) plus a copy of the
# withheld mutation pack, which is not in git and must not be in the image: the miners run the same
# image. Its name is <commit>-<hash of the pack>. Packs are kept under .wallets/live (gitignored).
set -euo pipefail
export MSYS_NO_PATHCONV=1 # Git Bash must not rewrite container paths
cd "$(dirname "${BASH_SOURCE[0]}")/../.."

REPO=quantsnare-subnet
PACK=subnet/quantsnare/_withheld
LIVE=.wallets/live # releases/<name>/withheld, withheld (mounted by docker-compose.yml), deployments.log
STATE=.wallets/testnet/qs-owner-state.json
ROUND_MAX_S=900 # a round takes about 6 minutes
SERVICES=(validator-testnet miners-testnet)

die() { echo "live.sh: $*" >&2; exit 1; }
pack_files() { (cd "$1" && find . -type f ! -path '*/__pycache__/*' | LC_ALL=C sort); }
pack_hash() { pack_files "$1" | (cd "$1" && while IFS= read -r f; do echo "$f"; cat "$f"; done) | sha256sum | cut -c1-8; }

release() {
  local commit name image dirty
  commit=$(git rev-parse --verify --quiet "${1:-HEAD}^{commit}") || die "unknown commit: ${1:-HEAD}"
  [ -f "$PACK/__init__.py" ] || die "no withheld pack at $PACK; the live validator needs it"
  dirty=$(git status --porcelain -- subnet docker-compose.yml)
  if [ -n "$dirty" ]; then
    printf 'WARNING: uncommitted changes, NOT in this release (it is built from commit %s):\n%s\n' \
      "${commit:0:12}" "$dirty" >&2
  fi
  name="${commit:0:12}-$(pack_hash "$PACK")"
  image="$REPO:live-$name"

  git -c core.autocrlf=false archive --format=tar "$commit:subnet" | docker build \
    --build-arg "BASE_IMAGE=${QS_BASE_IMAGE:-python:3.12-slim}" --build-arg "GIT_COMMIT=$commit" \
    --label "org.opencontainers.image.revision=$commit" -t "$image" -
  docker run --rm --network none "$image" python -c \
    "import sys, importlib.util as u, quantsnare.cli; sys.exit(u.find_spec('quantsnare._withheld') is not None)" \
    || die "$image does not import, or contains the withheld pack; do not deploy it"

  mkdir -p "$LIVE/releases/$name/withheld"
  copy_pack "$PACK" "$LIVE/releases/$name/withheld"
  echo "built release $name; nothing live changed. To run it:"
  echo "  bash subnet/scripts/live.sh deploy $name"
}

copy_pack() { # make $2 hold exactly the files of $1, in place ($2 may be mounted)
  local f
  pack_files "$1" | while IFS= read -r f; do mkdir -p "$2/$(dirname "$f")"; cp "$1/$f" "$2/$f"; done
  pack_files "$2" | while IFS= read -r f; do [ -e "$1/$f" ] || rm "$2/$f"; done
}

deploy() {
  local name="${1:-}" force="${2:-}" started now
  [ -n "$name" ] || die "which release? see: live.sh status"
  docker image inspect "$REPO:live-$name" >/dev/null 2>&1 || die "no image $REPO:live-$name; see: live.sh status"
  [ -f "$LIVE/releases/$name/withheld/__init__.py" ] || die "release $name has no withheld pack"
  [ -z "$(git status --porcelain -- docker-compose.yml)" ] || die "docker-compose.yml has uncommitted changes"
  # without its state file the validator starts a paid round at once, with no scores
  [ -s "$STATE" ] || die "validator state file $STATE is missing or empty"
  started=$(sed -n 's/.*"last_round_started_at": *\([0-9]\{1,\}\).*/\1/p' "$STATE")
  now=$(date +%s)
  if [ -n "$started" ] && [ $((now - started)) -lt "$ROUND_MAX_S" ] && [ "$force" != --force ]; then
    die "a round started $((now - started)) s ago; a restart now would lose it. Wait, or add --force"
  fi
  mkdir -p "$LIVE/withheld"
  docker tag "$REPO:live-$name" "$REPO:live"
  copy_pack "$LIVE/releases/$name/withheld" "$LIVE/withheld"
  docker compose --profile testnet up -d --no-build "${SERVICES[@]}"
  echo "$(date -u +%Y-%m-%dT%H:%M:%SZ) $name" >>"$LIVE/deployments.log"
  status
}

status() {
  local svc id
  echo "running:"
  for svc in "${SERVICES[@]}"; do
    id=$(docker compose --profile testnet ps -q "$svc")
    if [ -z "$id" ]; then echo "  $svc: not running"; continue; fi
    docker inspect --format "  $svc: {{with index .Config.Labels \"org.opencontainers.image.revision\"}}commit {{.}}{{else}}NOT a release{{end}}, image {{.Config.Image}}, started {{.State.StartedAt}}" "$id"
  done
  echo "last deployments (UTC):"
  tail -n 5 "$LIVE/deployments.log" 2>/dev/null | sed 's/^/  /' || true
  echo "releases, newest first:"
  docker image ls "$REPO" --format '{{.Tag}} {{.CreatedAt}}' | sed -n 's/^live-/  /p'
}

case "${1:-}" in
  release) release "${2:-}" ;;
  deploy) deploy "${2:-}" "${3:-}" ;;
  status) status ;;
  *) sed -n '2,7p' "${BASH_SOURCE[0]}" >&2; exit 2 ;;
esac
