#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
bash promotion.sh
export COMPOSE_PROJECT_NAME="boardgames-test-$$"
compose() { docker compose -f compose.yaml "$@"; }
trap 'compose down -v --remove-orphans; docker image rm "$COMPOSE_PROJECT_NAME-api:local" >/dev/null 2>&1 || true' EXIT
compose build api
compose up -d --wait db api web
api="http://$(compose port api 8080)"
web="http://$(compose port web 80)"
expect() {
  local status
  status=$(curl --max-time 8 -sS -o /dev/null -w '%{http_code}' "$api/$1")
  if [[ $status != "$2" ]]; then echo "$1: expected $2, got $status"; exit 1; fi
}
curl --retry-connrefused --retry 5 --retry-all-errors --max-time 5 -fsS "$api/healthz"
expect readyz 503
expect internal/covers/source/run/id 404
expect api/me 404
expect api/collection 404
expect api/locations 404
expect api/copies 404
compose run --rm migrate
expect readyz 200
compose run --rm migrate alembic downgrade base
expect readyz 503
compose run --rm migrate
expect readyz 200
compose run --rm --no-deps -T api python -c '
from importlib.util import find_spec
assert find_spec("pip") is None and find_spec("ensurepip") is None
'
compose run --rm --no-deps -T api python - < auth_flow.py
compose stop db
expect healthz 200
expect readyz 503
expect 'private-canary?email=fixture-canary' 404
metrics=$(curl -fsS "$api/metrics")
grep -E '^boardgames_http_requests_total\{status="5xx"\} 3\.0$' <<< "$metrics"
[[ $metrics != *canary* ]]
compose up -d --wait db
expect readyz 200
logs=$(compose logs api)
[[ $logs != *canary* && $logs != *fixture-api* ]]
compose stop api
curl -fsS "$web/" | cmp - ../../index.html
curl -fsS "$web/main.js" | cmp - ../../main.js
curl -fsS "$web/data/games.json" | cmp - ../../data/games.json
if [[ -n ${REHEARSED_IMAGE:-} ]]; then
  docker tag "$COMPOSE_PROJECT_NAME-api:local" "$REHEARSED_IMAGE"
fi
echo 'Rehearsal passed'
