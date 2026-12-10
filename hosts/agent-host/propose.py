#!/usr/bin/env python3
"""Send a SIM robot plan to the glasses for approval. Standard library only.

This is the short way to drive the robot flow from a terminal or from Claude
Code (`/arm pick up the block` uses it). It never moves anything itself:

    propose.py  ->  agent-host /robot/plan  ->  robot-gate dry-run (sim)
                ->  card on the glasses     ->  you approve or deny
                ->  robot-gate executes in sim only

Examples:
    propose.py --list-poses
    propose.py --poses home,inspect_mat,home --goal look_at_mat
    propose.py --file plan.json
    echo '{"goal":"x","steps":[...]}' | propose.py --file -

It talks to agent-host (127.0.0.1:8773) and, for --poses and --list-poses
only, reads robot-gate's status with GET. It sends nothing else to the gate.
Exit codes: 0 executed in sim, 1 denied, failed or stopped, 2 usage or
connection error.
"""
import argparse
import http.client
import json
import os
import sys
from urllib.parse import urlsplit

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import robot  # noqa: E402  (validate_plan only)

DEFAULT_AGENT_HOST = "http://127.0.0.1:8773"
DEFAULT_GATE = "http://127.0.0.1:8785"
WAIT_S = 180  # card TTL, dry-run, execute and slack
# Arm motion only. The gate also lists host.* (installs, restarts) and the
# E-stop tools; none of those belong in a plan approved with a tap.
PLAN_TOOLS = frozenset({"arm.reach", "arm.move_to", "arm.home", "arm.pick", "arm.place",
                        "arm.state", "status.report"})

# What each outcome means, in plain words.
MEANING = {
    "executed": "Approved on the glasses and run in SIM. Nothing moved on hardware.",
    "failed": "Approved, but the SIM run did not finish. See the reason.",
    "denied": "Not approved: denied on the glasses, timed out, or the glasses dropped.",
    "not_approved": "Not approved: denied on the glasses, timed out, or the glasses dropped.",
    "aborted": "Stopped before any card: the gate pre-check or the glasses link said no.",
    "error": "Something went wrong talking to robot-gate.",
}


def _loopback(url, what):
    parts = urlsplit(url)
    if parts.scheme != "http" or parts.hostname not in ("127.0.0.1", "localhost", "::1"):
        raise SystemExit(f"{what} must be an http:// loopback URL")
    return parts.hostname, parts.port or 80


def _get(url, path):
    host, port = _loopback(url, "the gate")
    conn = http.client.HTTPConnection(host, port, timeout=3)
    try:
        conn.request("GET", path, headers={"Accept": "application/json"})
        resp = conn.getresponse()
        data = resp.read()
        if resp.status != 200:
            raise OSError(f"GET {path} returned {resp.status}")
        return json.loads(data)
    finally:
        conn.close()


def named_poses(gate):
    status = _get(gate, "/v1/bob/status")
    poses = status.get("named_poses") or {}
    return {k: v for k, v in poses.items() if isinstance(v, dict) and isinstance(v.get("tcp_xyz_m"), list)}


def workspace(gate):
    try:
        env = _get(gate, "/v1/console/state").get("envelope") or {}
        return env.get("workspace"), env.get("allowed_tools")
    except (OSError, ValueError, http.client.HTTPException):
        return None, None


def plan_from_poses(names, poses, goal):
    steps = []
    for name in names:
        if name not in poses:
            raise SystemExit(f"unknown pose {name!r}; known: {', '.join(sorted(poses))}")
        steps.append({"name": name, "tool": "arm.reach", "target_xyz_m": list(poses[name]["tcp_xyz_m"])})
    return {"goal": goal or "move_" + "_".join(names), "steps": steps}


def submit(agent_host, plan):
    host, port = _loopback(agent_host, "--agent-host")
    conn = http.client.HTTPConnection(host, port, timeout=WAIT_S)
    try:
        conn.request("POST", "/robot/plan", body=json.dumps(plan).encode("utf-8"),
                     headers={"Content-Type": "application/json"})
        resp = conn.getresponse()
        return resp.status, json.loads(resp.read() or b"{}")
    finally:
        conn.close()


def main(argv=None):
    p = argparse.ArgumentParser(description="Send a SIM robot plan to the glasses for approval.")
    src = p.add_mutually_exclusive_group(required=True)
    src.add_argument("--poses", help="comma-separated named poses, e.g. home,inspect_mat,home")
    src.add_argument("--file", help="IntentPlan JSON file, or - for stdin")
    src.add_argument("--list-poses", action="store_true", help="show the gate's named poses and workspace")
    p.add_argument("--goal", help="short goal name (letters, digits, _), shown on the card")
    p.add_argument("--check", action="store_true", help="validate the plan and print it; send nothing")
    p.add_argument("--agent-host", default=DEFAULT_AGENT_HOST)
    p.add_argument("--gate", default=DEFAULT_GATE, help="read with GET only, for poses")
    args = p.parse_args(argv)

    try:
        if args.list_poses:
            for name, pose in sorted(named_poses(args.gate).items()):
                print(f"{name:12} {pose['tcp_xyz_m']}  {pose.get('label', '')}")
            ws, tools = workspace(args.gate)
            if ws:
                print(f"workspace (m): min {ws.get('min')} max {ws.get('max')}")
            if tools:
                print("tools: " + ", ".join(tools))
            return 0
        if args.poses:
            names = [n.strip() for n in args.poses.split(",") if n.strip()]
            plan = plan_from_poses(names, named_poses(args.gate), args.goal)
        else:
            raw = sys.stdin.read() if args.file == "-" else open(args.file, encoding="utf-8").read()
            plan = json.loads(raw)
            if args.goal:
                plan["goal"] = args.goal
    except (OSError, ValueError, http.client.HTTPException) as exc:
        print(f"propose: {exc}", file=sys.stderr)
        return 2

    try:
        plan = robot.validate_plan(plan)
        bad = sorted({s["tool"] for s in plan["steps"]} - PLAN_TOOLS)
        if bad:
            raise robot.PlanError(f"tools not allowed from here: {', '.join(bad)} "
                                  f"(allowed: {', '.join(sorted(PLAN_TOOLS))})")
    except robot.PlanError as exc:
        print(f"propose: plan refused before sending: {exc}", file=sys.stderr)
        return 2
    if args.check:
        print(json.dumps(plan, indent=2))
        return 0

    print(f"Sent '{plan['goal']}' ({len(plan['steps'])} steps). Look at the glasses: "
          "double tap or nod to approve, deny to refuse.", flush=True)
    try:
        status, out = submit(args.agent_host, plan)
    except (OSError, http.client.HTTPException) as exc:
        print(f"propose: agent-host not reachable ({exc}). Is it running with --robot? Try: hosts/up.py status",
              file=sys.stderr)
        return 2
    if status == 404:
        print("propose: agent-host is running without --robot. Restart it with hosts/up.py.", file=sys.stderr)
        return 2
    if status != 200:
        print(f"propose: agent-host said {status}: {out.get('message') or out}", file=sys.stderr)
        return 2
    result = out.get("status", "unknown")
    print(f"{result}: {out.get('reason', '')}")
    print(MEANING.get(result, ""))
    return 0 if result == "executed" else 1


if __name__ == "__main__":
    sys.exit(main())
