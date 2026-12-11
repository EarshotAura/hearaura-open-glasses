#!/usr/bin/env python3
"""propose_motion for the glasses: a Motion Approval card you answer on the glasses.

Same inputs and words as the Graft Robotics plugin's `propose_motion`
(robot-gate's Claude Code plugin and Gemini CLI extension), for the glasses
SIM flow. Standard library only.

    propose_motion.py --pose ready                  # one named pose
    propose_motion.py --pose home,inspect_mat,home  # waypoints through named poses
    propose_motion.py --relative-m 0,0,0.03         # nudge from the active pose
    propose_motion.py --target-m 0.16,0,0.12        # a point in the base frame, metres
    propose_motion.py --steps plan.json             # IntentPlan JSON (or a list of steps); - for stdin
    propose_motion.py --pose ready --preflight      # pre-flight only: zero actuation, no glasses
    propose_motion.py --cell-status                 # named poses, workspace, trust tier
    propose_motion.py --duck --skill nod            # one duck skill, approved on the glasses
    propose_motion.py --duck --cell-status          # which duck agent-host drives, and its tier

The flow, all through robot-gate (127.0.0.1:8785), which owns the arm:

    pre-flight   robot-gate dry-run (5-stage Envelope 0.2): ALLOW or DENY, clearance, planHash
    approval     Motion Approval card on the glasses: double tap / nod+tap approves, deny refuses
    execute      robot-gate executes the same planHash, in SIM, at L0_OBSERVE only

It sends plans through agent-host's /robot/plan (robot.py), and for
--preflight calls robot.py's dry-run directly. Nothing here arms, promotes,
releases or switches the gate to live; execution on hardware is the plugin's
execute_verified_motion in L1+, with the operator's E-stop check.

Exit codes: 0 ALLOW and executed in SIM (or pre-flight ALLOW), 1 DENY, denied,
failed or stopped, 2 usage or connection error.

--duck is a separate flow for a Microduck through agent-host's /duck/plan
(duck.py). It has no gate: the card says `no gate`, and its tools are
DUCK_TOOLS only. A plan is one skill the duck already lists; no walking.

0 PL/SIL: software checks only. Never a replacement for a hardwired ISO 13850 E-stop.
"""
import argparse
import http.client
import json
import os
import sys
from urllib.parse import urlsplit

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import robot  # noqa: E402  (validate_plan, GateClient, check_gate)
import duck  # noqa: E402  (validate_skill_plan; no duck I/O from here)

DEFAULT_AGENT_HOST = "http://127.0.0.1:8773"
DEFAULT_GATE = "http://127.0.0.1:8785"
WAIT_S = 180  # card TTL, dry-run, execute and slack
# Arm motion only. The gate also lists host.* (installs, restarts) and the
# E-stop tools; none of those belong in a plan approved with a tap.
PLAN_TOOLS = frozenset({"arm.reach", "arm.move_to", "arm.home", "arm.pick", "arm.place",
                        "arm.state", "status.report"})
# The duck, with --duck: one skill, the duck's state, and the report. No walking.
DUCK_TOOLS = ("duck.do_skill", "duck.state", "status.report")
DUCK_RESULT = {
    "done": "the duck accepted the skill, no stop while it played",
    "stopped": "stop sent while the skill played (it may finish); pick the duck up",
    "lane_blocked": "lane blocked, stop not confirmed; pick the duck up",
    "not_accepted": "the duck refused the skill",
    "denied": "DENIED on the glasses, nothing sent",
    "refused": "refused before the card",
    "aborted": "stopped before the card",
    "failed": "nothing sent",
    "error": "duck error",
    "busy": "another duck proposal is running",
}

# robot.py outcome -> how the plugin would say it.
RESULT = {
    "executed": "executed in SIM",
    "failed": "SIM run did not finish",
    "denied": "DENIED on the glasses",
    "not_approved": "pre-flight DENY: stop and revise the plan",
    "aborted": "stopped before the card",
    "error": "robot-gate error",
}
DENY_WORDS = {
    "denied": "denied on the glasses", "ttl": "timed out on the glasses",
    "link_lost": "glasses link dropped", "stale_sensors": "glasses stopped sending",
    "not_live": "glasses not live", "cancelled": "answered elsewhere",
}


class Usage(Exception):
    pass


def _loopback(url, what):
    parts = urlsplit(url)
    if parts.scheme != "http" or parts.hostname not in ("127.0.0.1", "localhost", "::1"):
        raise Usage(f"{what} must be an http:// loopback URL")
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


def cell(gate):
    """What get_cell_status would show, for building plans: poses, active pose, workspace, tier."""
    status = _get(gate, "/v1/bob/status")
    poses = {k: v for k, v in (status.get("named_poses") or {}).items()
             if isinstance(v, dict) and isinstance(v.get("tcp_xyz_m"), list)}
    try:
        env = _get(gate, "/v1/console/state").get("envelope") or {}
    except (OSError, ValueError, http.client.HTTPException):
        env = {}
    return {"poses": poses, "active_pose": status.get("active_pose"),
            "trust": status.get("trust_level_name"), "workspace": env.get("workspace"),
            "tools": env.get("allowed_tools")}


def xyz(text, what):
    try:
        v = [float(x) for x in text.split(",")]
    except ValueError:
        raise Usage(f"{what} must be three numbers in metres, like 0,0,0.03")
    if len(v) != 3:
        raise Usage(f"{what} must be three numbers in metres, like 0,0,0.03")
    return v


def build_plan(args, gate):
    """Turns the propose_motion inputs into an IntentPlan dict."""
    if args.steps:
        raw = sys.stdin.read() if args.steps == "-" else open(args.steps, encoding="utf-8").read()
        plan = json.loads(raw)
        if isinstance(plan, list):
            plan = {"goal": "steps", "steps": plan}
    elif args.pose:
        poses = cell(gate)["poses"]
        names = [n.strip() for n in args.pose.split(",") if n.strip()]
        steps = []
        for name in names:
            if name not in poses:
                raise Usage(f"unknown pose {name!r}; known: {', '.join(sorted(poses))}")
            steps.append({"name": name, "tool": "arm.reach", "target_xyz_m": list(poses[name]["tcp_xyz_m"])})
        plan = {"goal": "pose_" + "_".join(names), "steps": steps}
    elif args.relative_m:
        c = cell(gate)
        base = c["poses"].get(c["active_pose"] or "")
        if base is None:
            raise Usage(f"the active pose ({c['active_pose']!r}) is not a named pose; use --target-m")
        d = xyz(args.relative_m, "--relative-m")
        target = [round(b + x, 4) for b, x in zip(base["tcp_xyz_m"], d)]
        plan = {"goal": "nudge", "steps": [{"name": "nudge", "tool": "arm.reach", "target_xyz_m": target}]}
    else:
        plan = {"goal": "reach", "steps": [{"name": "reach", "tool": "arm.reach",
                                            "target_xyz_m": xyz(args.target_m, "--target-m")}]}
    if args.goal:
        plan["goal"] = args.goal
    return plan


def validate(plan):
    plan = robot.validate_plan(plan)
    bad = sorted({s["tool"] for s in plan["steps"]} - PLAN_TOOLS)
    if bad:
        raise robot.PlanError(f"tools not allowed from here: {', '.join(bad)} "
                              f"(allowed: {', '.join(sorted(PLAN_TOOLS))})")
    return plan


def preflight_line(dry):
    """The plugin's verdict line: verdict, clearance, planHash, steps."""
    if not isinstance(dry, dict):
        return "Pre-flight: not run."
    verdict = "ALLOW" if dry.get("approved") is True else "DENY"
    parts = [f"Pre-flight {verdict}"]
    m = dry.get("min_cbf_margin_m")
    if isinstance(m, (int, float)) and not isinstance(m, bool):
        parts.append(f"clearance {m * 1000:.0f} mm")
    if isinstance(dry.get("plan_hash"), str):
        parts.append(f"planHash {dry['plan_hash'][:8]}")
    if dry.get("checked_steps") is not None:
        n = dry.get("checked_steps")
        parts.append(f"{n} step{'' if n == 1 else 's'}")
    failures = dry.get("failures") if isinstance(dry.get("failures"), list) else []
    line = " · ".join(parts)
    if verdict == "DENY" and failures:
        line += f"\n  DENY: {failures[0]}"
    return line


def report(out):
    """2-4 lines in the plugin's words, from a robot.py outcome."""
    status = out.get("status", "unknown")
    lines = [preflight_line(out.get("dry_run"))]
    if status == "aborted":
        lines[0] = f"Pre-flight not run: {out.get('reason')}."
    prompt = out.get("prompt") if isinstance(out.get("prompt"), dict) else None
    if prompt and status not in ("not_approved",):
        if prompt.get("decision") == "allow":
            lines.append(f"Glasses APPROVED ({prompt.get('gesture') or 'approve'}).")
        else:
            r = prompt.get("reason", "")
            lines.append(f"Glasses DENIED ({DENY_WORDS.get(r, r)}).")
    ex = out.get("execute") if isinstance(out.get("execute"), dict) else None
    if ex is not None:
        hw = ex.get("executed_on_hardware")
        where = ("nothing moved on hardware" if out.get("mode_after") == "sim" and hw is not True
                 else f"CHECK THE GATE: mode {out.get('mode_after')}, executed_on_hardware {hw}")
        lines.append(f"{RESULT.get(status, status)}: {ex.get('completed_steps')}/{ex.get('total_steps')} steps, "
                     f"{where}.")
    elif status not in ("denied",):
        lines.append(f"{RESULT.get(status, status)}: {out.get('reason', '')}.")
    return lines


def submit(agent_host, plan):
    return _post_plan(agent_host, "/robot/plan", plan)


def _post_plan(agent_host, path, plan):
    """The one POST here: a plan to agent-host's /robot/plan or /duck/plan."""
    if path not in ("/robot/plan", "/duck/plan"):
        raise Usage(f"{path} is not an agent-host plan route")
    host, port = _loopback(agent_host, "--agent-host")
    conn = http.client.HTTPConnection(host, port, timeout=WAIT_S)
    try:
        conn.request("POST", path, body=json.dumps(plan).encode("utf-8"),
                     headers={"Content-Type": "application/json"})
        resp = conn.getresponse()
        return resp.status, json.loads(resp.read() or b"{}")
    finally:
        conn.close()


def preflight(gate, plan):
    """Dry-run only, through robot.py's gate client: zero actuation, no glasses."""
    client = robot.GateClient(gate)
    why = robot.check_gate(client.health(), client.bob_status())
    if why is not None:
        return None, why
    return client.dry_run(robot.plan_body(plan)), None


def duck_report(out):
    """2-3 lines for a duck.py outcome."""
    status = out.get("status", "unknown")
    lines = [f"Duck {out.get('tier', '?')} ({out.get('target', '?')}), no gate: "
             f"skill {out.get('skill', '?')}"
             + (f" · planHash {out['plan_hash'][:8]}" if isinstance(out.get("plan_hash"), str) else "")]
    prompt = out.get("prompt") if isinstance(out.get("prompt"), dict) else None
    if prompt:
        if prompt.get("decision") == "allow":
            lines.append(f"Glasses APPROVED ({prompt.get('gesture') or 'approve'}).")
        else:
            r = prompt.get("reason", "")
            lines.append(f"Glasses DENIED ({DENY_WORDS.get(r, r)}).")
    lines.append(f"{DUCK_RESULT.get(status, status)}: {out.get('reason', '')}.")
    if isinstance(out.get("skills"), list):
        lines.append("This duck's skills: " + (", ".join(str(x) for x in out["skills"]) or "none"))
    return lines


def _get_agent_host(agent_host, path):
    host, port = _loopback(agent_host, "--agent-host")
    conn = http.client.HTTPConnection(host, port, timeout=5)
    try:
        conn.request("GET", path, headers={"Accept": "application/json"})
        resp = conn.getresponse()
        return resp.status, json.loads(resp.read() or b"{}")
    finally:
        conn.close()


def submit_duck(agent_host, skill):
    return _post_plan(agent_host, "/duck/plan", {"skill": skill})


def duck_main(args):
    """--duck: duck.do_skill (--skill), duck.state (--cell-status), status.report."""
    if args.pose or args.relative_m or args.target_m or args.steps or args.preflight or args.goal:
        print("propose_motion: --duck takes --skill or --cell-status only "
              f"(tools: {', '.join(DUCK_TOOLS)})", file=sys.stderr)
        return 2
    if args.skill is not None:
        try:
            duck.validate_skill_plan({"skill": args.skill})
        except duck.PlanError as exc:
            print(f"propose_motion: plan refused before sending: {exc}", file=sys.stderr)
            return 2
    try:
        if args.cell_status:
            status, st = _get_agent_host(args.agent_host, "/state")
            info = st.get("duck") if status == 200 else None
            if not info:
                print("propose_motion: agent-host is running without --duck.", file=sys.stderr)
                return 2
            print(f"duck {info.get('tier')} · target {info.get('target')} · no gate · "
                  f"glasses {st.get('link')}")
            print("tools here: " + ", ".join(DUCK_TOOLS))
            return 0
        if args.check:
            print(json.dumps({"tool": "duck.do_skill", "plan": {"skill": args.skill}}, indent=2))
            return 0
        print(f"Duck card for skill '{args.skill}' is going to the glasses: "
              "double tap to approve, swipe down to deny.", flush=True)
        status, out = submit_duck(args.agent_host, args.skill)
    except Usage as exc:
        print(f"propose_motion: {exc}", file=sys.stderr)
        return 2
    except (OSError, ValueError, http.client.HTTPException) as exc:
        print(f"propose_motion: agent-host not reachable ({exc}). Try: python3 hosts/up.py status",
              file=sys.stderr)
        return 2
    if status == 404:
        print("propose_motion: agent-host is running without --duck.", file=sys.stderr)
        return 2
    if status != 200:
        print(f"propose_motion: agent-host said {status}: {out.get('error') or out}", file=sys.stderr)
        return 2
    print("\n".join(duck_report(out)))
    return 0 if out.get("status") == "done" else 1


def build_parser():
    p = argparse.ArgumentParser(description="propose_motion for the glasses (SIM, Motion Approval card).")
    src = p.add_mutually_exclusive_group(required=True)
    src.add_argument("--pose", help="named pose, or several comma-separated as waypoints (home, ready, inspect_mat, retract)")
    src.add_argument("--relative-m", help="dx,dy,dz in metres from the active pose")
    src.add_argument("--target-m", help="x,y,z in metres, robot base frame")
    src.add_argument("--steps", help="IntentPlan JSON file or a list of steps; - for stdin")
    src.add_argument("--cell-status", action="store_true", help="named poses, active pose, workspace, trust tier")
    src.add_argument("--skill", help="with --duck: one skill the duck lists (duck.do_skill)")
    p.add_argument("--duck", action="store_true",
                   help="the duck flow through agent-host /duck/plan: DUCK_TOOLS only, no gate")
    p.add_argument("--goal", help="short snake_case goal, shown on the card")
    p.add_argument("--preflight", action="store_true", help="dry-run only: verdict, clearance, planHash; no glasses")
    p.add_argument("--check", action="store_true", help="validate locally and print the plan; send nothing")
    p.add_argument("--agent-host", default=DEFAULT_AGENT_HOST)
    p.add_argument("--gate", default=DEFAULT_GATE)
    return p


def main(argv=None):
    args = build_parser().parse_args(argv)
    if args.duck:
        return duck_main(args)
    if args.skill:
        print("propose_motion: --skill is for the duck; add --duck", file=sys.stderr)
        return 2
    try:
        if args.cell_status:
            c = cell(args.gate)
            print(f"trust {c['trust']} · active pose {c['active_pose']}")
            for name, pose in sorted(c["poses"].items()):
                print(f"pose {name:12} {pose['tcp_xyz_m']}  {pose.get('label', '')}")
            if c["workspace"]:
                print(f"workspace (m) min {c['workspace'].get('min')} max {c['workspace'].get('max')}")
            print("tools here: " + ", ".join(sorted(PLAN_TOOLS)))
            return 0
        plan = validate(build_plan(args, args.gate))
    except Usage as exc:
        print(f"propose_motion: {exc}", file=sys.stderr)
        return 2
    except robot.PlanError as exc:
        print(f"propose_motion: plan refused before sending: {exc}", file=sys.stderr)
        return 2
    except (OSError, ValueError, http.client.HTTPException) as exc:
        print(f"propose_motion: {exc}", file=sys.stderr)
        return 2

    if args.check:
        print(json.dumps(plan, indent=2))
        return 0

    if args.preflight:
        try:
            dry, why = preflight(args.gate, plan)
        except (robot.GateError, ValueError) as exc:
            print(f"propose_motion: robot-gate: {exc}", file=sys.stderr)
            return 2
        if why is not None:
            print(f"Pre-flight not run: {why}.")
            return 1
        print(preflight_line(dry))
        if dry.get("approved") is True:
            print("Zero actuation. Send it without --preflight for the Motion Approval card on the glasses.")
        else:
            print("Zero actuation. DENY: stop and revise the plan; never work around the gate.")
        return 0 if dry.get("approved") is True else 1

    print(f"Motion Approval card for '{plan['goal']}' ({len(plan['steps'])} steps) is going to the glasses: "
          "double tap or nod+tap to approve, deny to refuse.", flush=True)
    try:
        status, out = submit(args.agent_host, plan)
    except Usage as exc:
        print(f"propose_motion: {exc}", file=sys.stderr)
        return 2
    except (OSError, http.client.HTTPException) as exc:
        print(f"propose_motion: agent-host not reachable ({exc}). Try: python3 hosts/up.py status",
              file=sys.stderr)
        return 2
    if status == 404:
        print("propose_motion: agent-host is running without --robot. Restart it with hosts/up.py.",
              file=sys.stderr)
        return 2
    if status != 200:
        print(f"propose_motion: agent-host said {status}: {out.get('message') or out}", file=sys.stderr)
        return 2
    print("\n".join(report(out)))
    return 0 if out.get("status") == "executed" else 1


if __name__ == "__main__":
    sys.exit(main())
