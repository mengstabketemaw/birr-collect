#!/usr/bin/env bash
# Parse the matching suite's SMS with Finco's own parser.
#   tools/finco-rows.sh          rewrite backend/tests/suites/matching.rows.json
#   tools/finco-rows.sh --check  fail if it is out of date
set -euo pipefail
cd "$(dirname "$0")/.."
suite=backend/tests/suites
python3 $suite/make_matching.py
fresh="$(python3 -c 'import json,sys; print(json.dumps(json.load(open(sys.argv[1]))["cases"]))' $suite/matching.json |
  cargo run -q --release --locked --manifest-path tools/finco-bridge/Cargo.toml)"
if [ "${1:-}" = --check ]; then
  git diff --exit-code -- $suite/matching.json
  diff <(echo "$fresh") $suite/matching.rows.json && echo "rows match Finco's parser"
else
  echo "$fresh" > $suite/matching.rows.json
fi
