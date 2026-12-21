#!/usr/bin/env bash
# A private Postgres for local work, in .local/ (never touches a system one).
#   tools/dev-db.sh start | stop | reset
set -euo pipefail
root="$(cd "$(dirname "$0")/.." && pwd)"
data="$root/.local/pg"; run="$root/.local/run"; port=5439
# Debian and Ubuntu keep the server programs off PATH.
command -v initdb >/dev/null || PATH="$(ls -d /usr/lib/postgresql/*/bin | sort -V | tail -1):$PATH"
export PGHOST="$run" PGPORT=$port PGUSER=postgres
start() {
  mkdir -p "$run"
  [ -d "$data" ] || initdb -D "$data" -U postgres --auth=trust --encoding=UTF8 --locale=C >/dev/null
  pg_ctl -D "$data" status >/dev/null 2>&1 ||
    pg_ctl -D "$data" -w -l "$root/.local/pg.log" -o "-k '$run' -p $port -c listen_addresses=''" start >/dev/null
  psql -qtAc "select 1 from pg_database where datname='birr'" | grep -q 1 || createdb birr
  (cd "$root/backend" && uv run --no-sync python -m birr.migrate "postgresql://postgres@/birr?host=$run&port=$port")
  psql -qc "alter role birr_app login"
}
case "${1:-start}" in
  start) start ;;
  stop) pg_ctl -D "$data" -m fast stop ;;
  reset) start; dropdb --force birr; start ;;
  *) echo "usage: $0 start|stop|reset" >&2; exit 2 ;;
esac
