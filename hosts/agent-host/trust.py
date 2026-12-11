#!/usr/bin/env python3
"""Where the robot stands on robot-gate's trust ladder, and the next step. Read-only.

    python3 hosts/agent-host/trust.py [--decision-log FILE]

It reads robot-gate with GET only (/v1/health, /v1/bob/status,
/v1/console/state) and, if given, agent-host's decision log. It never
records a run, promotes, arms or releases anything: those stay with the
operator, in robot-gate's console, after checking the hardware E-stop by
hand. This prints what to check and where to click.

The ladder (robot-gate trust.py):
    L0_OBSERVE            no motion; sim and dry-runs only.   1 clean run to graduate
    L1_ATOMIC_ASSIST      one action at a time, 30% speed,    3 clean runs
                          50% force, approval every step
    L2_SUPERVISED_CHAIN   multi-step chains, 60% speed,       5 clean runs and a frozen
                          approval per chain                  skill file to graduate
    L3_AUTONOMOUS_FROZEN  frozen skills only, needs the watchdog heartbeat
Any fault demotes, and the clean-run count starts again.

The software HOLD and every level here carry 0 PL/SIL. None of this replaces
the hardwired E-stop.
"""
import argparse
import http.client
import json
import sys
from urllib.parse import urlsplit

DEFAULT_GATE = "http://127.0.0.1:8785"

NEXT = {
    0: ("L1_ATOMIC_ASSIST", "the real arm may move, one small action at a time, at 30% speed and 50% force, "
        "with your approval for every step"),
    1: ("L2_SUPERVISED_CHAIN", "multi-step tasks at 60% speed, with your approval for each chain"),
    2: ("L3_AUTONOMOUS_FROZEN", "frozen skills run without step approval, full bounded speed, "
        "only while the watchdog heartbeat is alive"),
}


def get(gate, path):
    parts = urlsplit(gate)
    if parts.scheme != "http" or parts.hostname not in ("127.0.0.1", "localhost", "::1"):
        raise SystemExit("--gate must be an http:// loopback URL")
    conn = http.client.HTTPConnection(parts.hostname, parts.port or 80, timeout=3)
    try:
        conn.request("GET", path, headers={"Accept": "application/json"})
        resp = conn.getresponse()
        data = resp.read()
        if resp.status != 200:
            raise OSError(f"GET {path} returned {resp.status}")
        return json.loads(data)
    finally:
        conn.close()


def glasses_runs(path):
    """Robot proposals answered on the glasses, from agent-host's --decision-log."""
    approved = denied = 0
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                try:
                    d = json.loads(line)
                except ValueError:
                    continue
                if not d.get("robot") or d.get("kind"):
                    continue  # phone outcomes and full-auto changes are not glasses answers
                if d.get("decision") == "allow":
                    approved += 1
                else:
                    denied += 1
    except OSError:
        return None
    return approved, denied


def report(health, status, ladder, runs=None, gate=DEFAULT_GATE):
    """Returns the report as a list of lines. Pure, for tests."""
    a = (ladder or {}).get("active") or {}
    level = int(a.get("level", status.get("trust_level", 0)) or 0)
    have = int(a.get("clean_runs_at_level", 0) or 0)
    need = int(a.get("runs_needed_to_graduate", 0) or 0)
    ready = bool(a.get("ready_for_promotion"))
    mode = health.get("mode")
    held = bool(health.get("estop_latched") or status.get("hold_latched"))
    wd = health.get("watchdog") or {}
    console = gate.rstrip("/") + "/console"
    out = [
        f"Robot      {status.get('embodiment', '?')} on robot-gate {health.get('version', '?')}, mode {mode}",
        f"Tier       {status.get('trust_level_name') or a.get('level_name') or a.get('label', '?')}",
        f"Evidence   {have}/{need} clean runs at this level"
        f"   ({a.get('total_verified_runs', 0)} verified in all, {a.get('demotions', 0)} demotions)",
    ]
    if a.get("last_event"):
        out.append(f"Last event {a['last_event']}")
    if runs is not None:
        out.append(f"Glasses    {runs[0]} robot plans approved, {runs[1]} not approved (decision log)")
    out.append("")

    if held:
        out += ["Now        A HOLD is latched. Nothing moves and nothing can be promoted until you",
                "           release it at commission tier, after checking the cell by hand."]
        return out
    if level >= 3:
        out += ["Now        Top of the ladder. Full auto runs only while the phone's signed heartbeat",
                "           arrives; a missed heartbeat or any HOLD (glasses, Watch, phone) ends it."]
        return out

    name, allows = NEXT[level]
    out.append(f"Next       {name}: {allows}.")
    out.append("")
    steps = []
    if not ready:
        left = max(0, need - have)
        if level == 0:
            steps.append(f"Earn {left} more clean run{'s' if left != 1 else ''} at L0: send SIM plans to the glasses "
                         "(propose_motion.py --pose home,inspect_mat,home, or /glasses-operate), approve, and watch each finish. Then, for each "
                         f"one you watched succeed, click 'Log Clean Run' in {console}.")
        else:
            steps.append(f"Earn {left} more clean run{'s' if left != 1 else ''} at L{level}: real moves through the "
                         f"console or Claude Code with /graft-robotics:operate, E-stop in reach, then 'Log Clean Run' for each clean one.")
    steps.append("Test the hardwired E-stop now: press it, see the servos lose power, release it. "
                 "Promotion asks you to confirm this, and only you can.")
    steps.append("Clear the bench and keep people out of reach.")
    if level == 2:
        if not wd.get("reachable"):
            steps.append("Start the graft-watchdog (it is not reachable now). L3 demotes at once without its heartbeat.")
        steps.append("Freeze the skill: L3 needs a skills/*.yaml file and its hash.")
        steps.append("Full auto is unlocked on the phone: a fresh Face ID AUTHORIZE for one lease "
                     "(at most 240 min). From the glasses, POST /robot/full-auto shows the request card; "
                     "the phone's heartbeat keeps it on and any HOLD ends it.")
    steps.append(f"Promote one step in {console} (Promote +1). The gate checks every servo it reports "
                 f"for {status.get('embodiment') or 'this robot'} against that robot's own voltage and "
                 "temperature limits and refuses if anything is off.")
    if mode == "sim":
        steps.append("Promotion does not switch the gate to live. Live hardware is a separate start of "
                     "robot-gate in live mode, also yours.")
    out += [f"  {i}. {s}" for i, s in enumerate(steps, 1)]
    if level == 0:
        out += ["", "Glasses    The glasses run SIM moves at L0. After promotion the glasses show the card",
                "           and pass an approve gesture to the phone, where Face ID signs the AUTHORIZE."]
    out += ["", "0 PL/SIL: software checks only; never a replacement for a hardwired ISO 13850 E-stop."]
    return out


def main(argv=None):
    p = argparse.ArgumentParser(description="Show robot-gate's trust ladder and the next step. Read-only.")
    p.add_argument("--gate", default=DEFAULT_GATE)
    p.add_argument("--decision-log", help="agent-host --decision-log file, to count glasses approvals")
    args = p.parse_args(argv)
    try:
        health = get(args.gate, "/v1/health")
        status = get(args.gate, "/v1/bob/status")
        ladder = get(args.gate, "/v1/console/state").get("trust_ladder")
    except (OSError, ValueError, http.client.HTTPException) as exc:
        print(f"trust: robot-gate not reachable at {args.gate} ({exc})", file=sys.stderr)
        return 2
    runs = glasses_runs(args.decision_log) if args.decision_log else None
    print("\n".join(report(health, status, ladder, runs, args.gate)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
