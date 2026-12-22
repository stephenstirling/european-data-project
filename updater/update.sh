#!/bin/sh
# One-step deploys: watches the GitHub repo for a new tag named deploy-*,
# copies that version's api/, web/ and fetcher/ folders over the running
# project, then restarts the api, web and fetcher containers.
#
# To deploy, push a tag on the commit you want live, for example
#     git tag deploy-2026-12-17a && git push origin deploy-2026-12-17a
# (or create a release with that tag from the GitHub website or app). The NAS
# picks it up within POLL_SECONDS. To roll back, tag an older commit.
#
# Deliberately NOT copied: .env (secrets), docker-compose.yml (a change there
# needs Container Manager's Build anyway, so it is reported, not applied),
# backups, and the fetcher's runtime state files.
set -u

: "${REPO:?set REPO, e.g. stephenstirling/european-data-projects}"
: "${GITHUB_TOKEN:?set UPDATER_GITHUB_TOKEN in .env: a fine-grained token with read-only Contents access to the repo}"
POLL_SECONDS="${POLL_SECONDS:-300}"
BRANCH="${BRANCH:-seed-full}"
PROJECT="${PROJECT_DIR:-/project}"
WORK="/tmp/checkout"
DEPLOYED="$PROJECT/.deployed-tag"
DOCKER="${DOCKER_HOST_URL:-http://socket-proxy:2375}"
PREFIX="${COMPOSE_PREFIX:-european-data-project}"
URL="${REPO_URL:-https://x-access-token:${GITHUB_TOKEN}@github.com/${REPO}.git}"

log() { echo "$(date -u '+%Y-%m-%d %H:%M:%S') [updater] $*"; }

latest_tag() {
  # Newest deploy-* tag by name; tags are dated so name order is time order.
  git ls-remote --tags --refs "$URL" 'deploy-*' 2>/dev/null \
    | awk '{print $2}' | sed 's#refs/tags/##' | sort | tail -n1
}

restart() {
  ok=0
  for svc in api web fetcher; do
    code=$(curl -s -o /dev/null -w '%{http_code}' -X POST \
      "$DOCKER/containers/${PREFIX}-${svc}-1/restart?t=20")
    log "restart $svc: HTTP $code"
    [ "$code" = "204" ] || ok=1
  done
  return $ok
}

deploy() {
  tag="$1"
  rm -rf "$WORK"
  if ! git clone -q --depth 1 --branch "$tag" "$URL" "$WORK" 2>/dev/null; then
    log "could not fetch $tag"; return 1
  fi
  # Only deploy commits that are on the deploy branch, so a stray tag on an
  # experimental branch cannot go live.
  commit=$(git -C "$WORK" rev-parse HEAD)
  if ! git -C "$WORK" fetch -q --shallow-since=2026-01-01 origin "$BRANCH" 2>/dev/null \
     || ! git -C "$WORK" merge-base --is-ancestor "$commit" FETCH_HEAD; then
    log "$tag ($commit) is not on $BRANCH; not deploying"; return 1
  fi
  for d in api web fetcher; do
    [ -d "$WORK/$d" ] || { log "$tag has no $d/ folder; not deploying"; return 1; }
  done
  # Sanity check before touching anything live: the key files must exist and
  # not be empty. (Code is tested before a deploy tag is pushed.)
  for f in api/main.py api/charts.py fetcher/run_all.py web/index.html web/app.js; do
    [ -s "$WORK/$f" ] || { log "$tag: $f missing or empty; not deploying"; return 1; }
  done
  rsync -rlt --delete --exclude '__pycache__/' "$WORK/api/" "$PROJECT/api/" \
    && rsync -rlt --delete --exclude '__pycache__/' "$WORK/web/" "$PROJECT/web/" \
    && rsync -rlt --exclude '__pycache__/' --exclude 'data/*state*.json' --exclude 'data/*.tmp' \
         "$WORK/fetcher/" "$PROJECT/fetcher/" \
    || { log "copying $tag failed part-way; NOT restarting, fix and re-tag"; return 1; }
  if ! cmp -s "$WORK/docker-compose.yml" "$PROJECT/docker-compose.yml"; then
    log "note: docker-compose.yml differs in $tag; apply it with Container Manager > Build"
  fi
  # Files are in place; only record the tag as live once all three restarts
  # succeed. A failed restart leaves the tag unrecorded, so the next loop
  # copies (unchanged) files again and retries the restarts.
  if ! restart; then
    log "files for $tag copied but a restart failed; will retry next check"
    return 1
  fi
  echo "$tag $commit $(date -u '+%Y-%m-%dT%H:%M:%SZ')" > "$DEPLOYED"
  log "deployed $tag ($commit)"
}

log "watching $REPO for deploy-* tags every ${POLL_SECONDS}s"
while true; do
  tag=$(latest_tag)
  current=$(cut -d' ' -f1 "$DEPLOYED" 2>/dev/null || true)
  if [ -z "$tag" ]; then
    log "no deploy-* tag found (or GitHub unreachable)"
  elif [ "$tag" != "$current" ]; then
    log "new tag $tag (live: ${current:-none})"
    deploy "$tag" || log "deploy of $tag failed; live site unchanged"
  fi
  sleep "$POLL_SECONDS"
done
