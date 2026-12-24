#!/usr/bin/env bash
# Deploy the newest commit on main whose GitHub Actions tests passed.
# Runs every 5 minutes from robotrack-update.timer (installed by setup.sh).
# Usage: update.sh            deploy only if a newer tested commit exists
#        update.sh --force    rebuild and restart even if nothing changed
#
# Everything runs inside main(), so bash has read the whole script before
# git replaces this file with a newer version.
# Prints what to restart for a newline-separated list of changed paths:
#   none:            only docs, tests, CI or these host scripts changed
#   dashboard/flows: only the web page and/or the nightly checks changed (one or both, space-separated);
#                    the pipeline containers keep running
#   all:             anything else (pipeline code, schema, dependencies, compose files)
deploy_scope() {
  local dashboard="" flows="" path
  while IFS= read -r path; do
    [ -z "$path" ] && continue
    case "$path" in
      # The dashboard's hero shows numbers from this file, which is copied into its image.
      docs/model-evaluation.json) dashboard=dashboard ;;
      *.md|docs/*|tests/*|.github/*|deploy/vps/update.sh|deploy/vps/setup.sh|.env.example|.gitignore|requirements-dev.txt) ;;
      # Offline tools, run by hand; the running services never import them.
      scripts/train_classifier.py|scripts/evaluate.py|scripts/fault_signatures.py|scripts/real_robot_study.py|scripts/scale_test.py|scripts/uptime_check.py) ;;
      dashboard/*|.streamlit/*|scripts/brand_streamlit.py|scripts/check_dashboard.py) dashboard=dashboard ;;
      # Only the flows service imports these. (Its package list is shared with the Prefect server, so it counts as all.)
      robotrack/flows.py|robotrack/health.py) flows=flows ;;
      *) echo all; return ;;
    esac
  done <<< "$1"
  local scope="$dashboard${dashboard:+${flows:+ }}$flows"
  echo "${scope:-none}"
}

# Settings files created before a feature existed get its generated secret once
# (Prefect's credential, the API's read-only database password).
ensure_secrets() {
  [ -f .env ] || return 0
  if ! grep -q '^PREFECT_API_AUTH_STRING=.' .env; then
    sed -i '/^PREFECT_API_AUTH_STRING=/d' .env
    echo "PREFECT_API_AUTH_STRING=robotrack:$(openssl rand -hex 18)" >> .env
    echo "Added a generated Prefect credential to .env"
  fi
  if ! grep -q '^POSTGRES_READER_PASSWORD=.' .env; then
    sed -i '/^POSTGRES_READER_PASSWORD=/d' .env
    echo "POSTGRES_READER_PASSWORD=$(openssl rand -hex 18)" >> .env
    echo "Added a generated read-only database password to .env"
  fi
}

# The simulation used to replay seed 706 after every restart. Unset, each restart simulates a new, never-seen
# fleet (the producer logs which seed). Only the old default is changed; any other value someone set is kept.
retire_fixed_seed() {
  [ -f .env ] || return 0
  if grep -qx 'SIMULATION_SEED=706' .env; then
    sed -i 's/^SIMULATION_SEED=706$/SIMULATION_SEED=/' .env
    echo "Simulation seed unset in .env: each restart now simulates a new fleet"
  fi
}

# Caddy reads its config only when its container starts, and the container keeps the file it started with even
# after git replaces it. If the config Caddy is running differs from the repository's, recreate just Caddy;
# the pipeline keeps running. Checked on every run, so it also catches up after a missed restart.
sync_proxy() {
  local compose=(docker compose -f docker-compose.yml -f deploy/vps/compose.vps.yml)
  [ -n "$("${compose[@]}" ps -q caddy 2>/dev/null)" ] || return 0
  if ! "${compose[@]}" exec -T caddy cat /etc/caddy/Caddyfile 2>/dev/null | cmp -s - deploy/vps/Caddyfile; then
    "${compose[@]}" up -d --force-recreate --no-deps caddy
    echo "Restarted Caddy with the updated Caddyfile"
  fi
}

main() {
  set -euo pipefail
  cd "$(dirname "$0")/../.."
  ensure_secrets
  retire_fixed_seed
  sync_proxy
  local repo api sha current
  repo=$(git remote get-url origin | sed -E 's#(https://github.com/|git@github.com:)##; s#\.git$##')
  api="https://api.github.com/repos/$repo/actions/workflows/ci.yml/runs?branch=main&status=success&per_page=1"
  sha=$(curl -fsS --max-time 20 "$api" | python3 -c \
    'import json, sys; runs = json.load(sys.stdin)["workflow_runs"]; print(runs[0]["head_sha"] if runs else "")')
  if [ -z "$sha" ]; then
    echo "No passing test run on main yet; nothing to deploy."
    return 0
  fi
  # The last commit that deployed completely. The checkout alone can't tell: git moves to the new commit before
  # the rebuild, so a failed rebuild (a registry or network blip) would otherwise never be retried.
  # Until the first deploy writes it, the checkout is the deployed commit: record it before git moves.
  local state=.git/deployed-commit   # inside .git, which git never tracks
  [ -s "$state" ] || git rev-parse HEAD > "$state"
  current=$(cat "$state")
  if [ "$sha" = "$current" ] && [ "${1:-}" != "--force" ]; then
    return 0
  fi
  git fetch --quiet origin main
  if ! git merge-base --is-ancestor "$sha" origin/main; then
    echo "Tested commit $sha is not on main; skipping." >&2
    return 1
  fi
  # Restart only what the new commit affects, so the live stream keeps running when possible.
  local changed scope
  changed=$(git diff --name-only "$current" "$sha")
  scope=$(deploy_scope "$changed")
  [ "${1:-}" = "--force" ] && scope=all
  git reset --quiet --hard "$sha"
  echo "Deploying $sha (was $current), scope: $scope"
  local compose=(docker compose -f docker-compose.yml -f deploy/vps/compose.vps.yml)
  case "$scope" in
    none) ;;
    all) "${compose[@]}" up -d --build --remove-orphans ;;
    *) "${compose[@]}" up -d --build --no-deps $scope ;;   # dashboard and/or flows
  esac
  sync_proxy
  echo "$sha" > "$state"
  docker image prune -f > /dev/null
  echo "Deployed $sha"
}
main "$@"
exit
