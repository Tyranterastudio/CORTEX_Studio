#!/usr/bin/env bash
# Builds the Docker image, starts it with compose.yaml, checks it and removes everything again.
# Needs Docker, curl, and ports 8000 and 15432 free. It has a database of its own, so yours is not touched.
set -euo pipefail
cd "$(dirname "$0")/.."

url=http://localhost:8000
grace=30 # stop_grace_period in compose.yaml
compose() { docker compose --project-name tyrantera-check "$@"; }
get() { curl --silent --show-error --max-time 10 --noproxy localhost "$@"; }
step() { printf '\n== %s\n' "$*"; }
fail() {
  echo "FAILED: $*" >&2
  exit 1
}

finish() {
  local code=$?
  trap - EXIT
  if [ "$code" -ne 0 ]; then
    step "Logs, since a check failed"
    compose ps --all || true
    compose logs --no-color --tail 200 || true
  fi
  compose down --volumes --remove-orphans --rmi local --timeout 5 || true
  exit "$code"
}
trap finish EXIT
trap 'exit 130' INT TERM

step "Build"
compose build

step "Start the database, migrate, start the server"
# Fails when the migration does.
compose up --detach app
get --fail --retry 60 --retry-delay 1 --retry-max-time 60 --retry-all-errors "$url/readyz" 2>/dev/null || fail "It was not ready within a minute"

step "The database has every table"
compose exec -T app alembic check

step "The page and its script come from the image"
page=$(get --fail "$url/")
script=$(grep -o '/assets/[^"]*\.js' <<<"$page" | head -n 1) || fail "The page names no script: $page"
type=$(get --fail --output /dev/null --write-out '%{content_type}' "$url$script")
[[ $type == *javascript* ]] || fail "$script is $type"
echo "$script is $type"

step "An API route answers, and has looked in the database"
answer=$(get --write-out ' %{http_code}' --request POST --header 'Authorization: Bearer tyr_unknown' \
  --json '{}' "$url/v1/harnesses/00000000-0000-0000-0000-000000000000/runs")
echo "$answer"
[[ $answer == *'This access key is not known here.'*' 401' ]] || fail "That is not the refusal of an unknown key"

step "The server does not run as root"
user=$(compose exec -T app stat --format %u /proc/1)
echo "User $user"
[ "$user" -ne 0 ] || fail "The server runs as root"

step "It stops by itself"
container=$(compose ps --quiet app)
started=$SECONDS
compose stop
took=$((SECONDS - started))
code=$(docker inspect --format '{{.State.ExitCode}}' "$container")
echo "Exit code $code after $took seconds"
# 137 is what a server gets that had to be killed.
[ "$code" -eq 143 ] || [ "$code" -eq 0 ] || fail "The exit code is $code"
[ "$took" -le "$grace" ] || fail "It took over $grace seconds"

step "All checks passed"
