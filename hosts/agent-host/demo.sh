#!/bin/sh
# End-to-end run of the draft 0.6 pager and the SIM robot flow (W7).
#
#   sh hosts/agent-host/demo.sh [--with-real-hold] [--out FILE]
#
# Starts bridge.py --sim, a scripted wearer and agent_host.py --robot, feeds
# the real Claude Code hook scripts, runs a SIM move against the real
# robot-gate at 127.0.0.1:8785 (mode sim, through a relay that refuses
# POST /v1/hold), and tests HOLD against a STUB gate. Then node decodes every
# drawn frame with hosts/sim/protocol.js and runs check_sim.mjs. No browser.
#
# --with-real-hold sends the step 7 HOLD to the real gate instead. It asks
# you to type HOLD first. The gate then stays latched until the gate operator releases
# it (commission tier); this script never releases a HOLD.
#
# Output goes to the terminal and to --out (default ./e2e-run.txt).
# Software only, 0 PL/SIL credit. The HOLD is not an E-stop.
set -u
HERE=$(cd "$(dirname "$0")" && pwd)
ROOT=$(cd "$HERE/../.." && pwd)
OUT=./e2e-run.txt
PASS_ARGS=""
while [ $# -gt 0 ]; do
  case "$1" in
    --out) OUT=$2; shift 2 ;;
    --with-real-hold) PASS_ARGS="$PASS_ARGS --with-real-hold"; shift ;;
    *) echo "unknown option $1" >&2; exit 2 ;;
  esac
done

for tool in python3 node; do
  command -v "$tool" >/dev/null 2>&1 || { echo "demo: $tool not found" >&2; exit 2; }
done

FRAMES=$(mktemp "${TMPDIR:-/tmp}/og-demo-frames.XXXXXX") || exit 2
trap 'rm -f "$FRAMES"' EXIT INT TERM

# The real-HOLD confirmation reads the terminal, so stdin stays attached.
# shellcheck disable=SC2086
python3 "$HERE/demo_e2e.py" --frames-out "$FRAMES" $PASS_ARGS 2>&1 | tee "$OUT"
py_status=$(tail -n 40 "$OUT" | grep -c '^demo: all checks passed$')

{
  echo
  echo "=== 8. frames decoded with hosts/sim/protocol.js (node, no browser)"
  node "$HERE/demo_frames.mjs" "$FRAMES"
  echo $? > "$FRAMES.node"
  echo
  echo "=== 9. node hosts/hud-simulator/check_sim.mjs"
  node "$ROOT/hosts/hud-simulator/check_sim.mjs"
  echo $? > "$FRAMES.sim"
} 2>&1 | tee -a "$OUT"

node_status=$(cat "$FRAMES.node" 2>/dev/null || echo 1)
sim_status=$(cat "$FRAMES.sim" 2>/dev/null || echo 1)
rm -f "$FRAMES.node" "$FRAMES.sim"

if [ "$py_status" = 1 ] && [ "$node_status" = 0 ] && [ "$sim_status" = 0 ]; then
  echo "demo.sh: PASS (output in $OUT)" | tee -a "$OUT"
  exit 0
fi
echo "demo.sh: FAIL (python ok=$py_status, frames=$node_status, check_sim=$sim_status; output in $OUT)" | tee -a "$OUT"
exit 1
