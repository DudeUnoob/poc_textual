#!/usr/bin/env bash
# This script is installed as a restricted SSM Run Command document.
set -euo pipefail

revision="$1"
[[ "$revision" =~ ^[0-9a-f]{40}$ ]]
cd /opt/census
exec 9>/run/lock/census-deploy.lock
flock -w 900 9
test -z "$(git status --porcelain --untracked-files=no)"

git fetch --quiet origin refs/heads/main
latest="$(git rev-parse FETCH_HEAD)"
if [[ "$revision" != "$latest" ]]; then
  echo "Skipping $revision because main is now at $latest."
  exit 0
fi

previous="$(git rev-parse HEAD)"
if [[ "$revision" == "$previous" ]]; then
  echo "$revision is already checked out. Checking the running services."
fi

compose() {
  docker compose -f docker-compose.yml -f docker-compose.aws.yml "$@"
}

check_services() {
  systemctl is-active --quiet census.service &&
    curl -fsS --max-time 10 http://127.0.0.1/healthz >/dev/null &&
    curl -fsS --max-time 20 http://127.0.0.1/login >/dev/null &&
    compose ps --status running --services | grep -qx worker
}

if [[ "$revision" == "$previous" ]] && check_services; then
  echo "Release $revision is already healthy."
  exit 0
fi

restart_attempted=false
restore_previous() {
  local status=$?
  if (( status == 0 )); then
    return
  fi
  echo "Deployment failed. Restoring $previous." >&2
  git switch --detach "$previous" || return "$status"
  if "$restart_attempted"; then
    systemctl restart census.service || echo "Rollback restart failed." >&2
  fi
  return "$status"
}
trap restore_previous EXIT

git switch --detach "$revision"
build_log="$(mktemp)"
if ! compose build >"$build_log" 2>&1; then
  tail -n 60 "$build_log" >&2
  rm -f "$build_log"
  exit 1
fi
rm -f "$build_log"
restart_attempted=true
systemctl restart census.service
check_services
echo "Release $revision is healthy."
