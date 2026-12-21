#!/usr/bin/env bash
# Everything on this computer: database, seed data, API on :8000, web on :5173.
#   tools/dev.sh           keep the data from last time
#   tools/dev.sh --fresh   start again from the seed data
#   tools/dev.sh --fresh --real-telegram   same, but nobody's chat is set
set -euo pipefail
root="$(cd "$(dirname "$0")/.." && pwd)"
seed_flags=()
[ "${2:-}" = --real-telegram ] && seed_flags=(--real-telegram)
admin="postgresql://postgres@/birr?host=$root/.local/run&port=5439"
if [ "${1:-}" = --fresh ]; then "$root/tools/dev-db.sh" reset; else "$root/tools/dev-db.sh" start; fi
cd "$root/backend"
psql "$admin" -qtAc 'select 1 from birr.businesses limit 1' | grep -q 1 || uv run --no-sync python -m birr.seed "$admin" "${seed_flags[@]}"
trap 'kill 0' EXIT
uv run --no-sync uvicorn --factory birr.api:create_api --port 8000 &
(cd "$root/web" && npx vite --port 5173 --strictPort) &
wait
