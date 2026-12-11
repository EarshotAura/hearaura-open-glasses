#!/bin/sh
# Runs every test in this repo. Stdlib only: a C compiler, node and python3.
#   sh tests/run_all.sh
# Exits 0 only when every suite passes. Prints "run_all: N failures" last.
set -u
ROOT=$(cd "$(dirname "$0")/.." && pwd)
cd "$ROOT" || exit 2
BUILD=$(mktemp -d "${TMPDIR:-/tmp}/og-tests.XXXXXX") || exit 2
trap 'rm -rf "$BUILD"' EXIT INT TERM
CC=${CC:-cc}
failures=0

run() {
  name=$1; shift
  echo "== $name"
  if "$@"; then
    echo "-- $name: ok"
  else
    echo "-- $name: FAILED"
    failures=$((failures + 1))
  fi
}

need() {
  if ! command -v "$1" >/dev/null 2>&1; then
    echo "== $1 not found: counted as a failure"
    failures=$((failures + 1))
    return 1
  fi
}

if need "$CC"; then
  run "C test_doa" sh -c "$CC -O2 -o '$BUILD/test_doa' tests/test_doa.c -lm && '$BUILD/test_doa'"
  run "C test_protocol" sh -c "$CC -O2 -o '$BUILD/test_protocol' tests/test_protocol.c && '$BUILD/test_protocol'"
fi

if need node; then
  run "node --check sim.js" node --check hosts/hud-simulator/sim.js
  run "node check_sim.mjs" node hosts/hud-simulator/check_sim.mjs
  run "node --check hosts/sim/protocol.js" node --check hosts/sim/protocol.js
  run "node check_sim_input.mjs" node tests/check_sim_input.mjs
fi

if need python3; then
  run "python3 -m unittest" python3 -m unittest discover -s tests -p 'test_*.py'
  # The duck suites also run above; this line names them so a duck failure is easy to see.
  run "python3 duck suites" python3 -m unittest tests.test_duck tests.test_duck_skill \
    tests.test_duck_walk tests.test_duck_sound tests.test_duck_status
fi

echo "run_all: $failures failures"
[ "$failures" -eq 0 ]
