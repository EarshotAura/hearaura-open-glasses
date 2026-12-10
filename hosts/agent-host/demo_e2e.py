#!/usr/bin/env python3
"""End-to-end run of the draft 0.6 pager and SIM robot flow (W7). Stdlib only.

Run it through demo.sh, which also checks the drawn frames with node:

    sh hosts/agent-host/demo.sh                      # automated run, HOLD on a stub gate
    sh hosts/agent-host/demo.sh --with-real-hold     # Operator only: HOLD on the real gate

What it starts, all on 127.0.0.1:
- hosts/sim/bridge.py --sim on a free port (the per-run token is read from
  its output),
- a scripted wearer that posts head pose at 25 Hz and pager events to the
  bridge's POST /input, as the browser simulator would,
- a recorder on the bridge's GET /events that keeps every frame drawn,
- agent_host.py --robot on 127.0.0.1:8773, with --gate pointing at a
  GateRelay (demo_gates.py), never straight at a gate.

The Claude Code side is the real hook scripts (hosts/claude-pager/*.py) fed
the JSON a PermissionRequest, PreToolUse or PostToolUseFailure event carries.
No Claude session runs and no command in a hook event is executed.

Steps (0 runs first; if it fails nothing else starts):
 0. gate pre-check against the REAL gate, GET only
 1. short Bash PermissionRequest, approved with nod + tap: hook prints allow
 2. short Bash PermissionRequest, denied with a DENY tap: hook prints deny
 3. long Bash PermissionRequest: SEE SCREEN card, hook prints nothing
 4. a :8785/v1/arm call: guard (PreToolUse) and pager both deny, no card
 5. a real failing unittest run: PostToolUseFailure draws a TEST FAIL alert
 6. SIM move: dry-run, card, nod + tap, plan/execute against the REAL gate
    through a relay that refuses POST /v1/hold; checks mode sim and that
    last_move.executed_on_hardware is false
 7. HOLD: double shake during a move in flight. Against the STUB gate by
    default. With --with-real-hold the relay forwards the HOLD to the real
    gate, which latches until the gate operator releases it.

HOLD is a software request with no PL or SIL credit. It is not an emergency
stop and never replaces the hardwired one.
"""
import argparse
import base64
import http.client
import json
import math
import os
import re
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(ROOT, "hosts", "python"))
import agent_host  # noqa: E402
import robot  # noqa: E402
from demo_gates import GateRelay, StubGate  # noqa: E402

PAGER = os.path.join(ROOT, "hosts", "claude-pager")
BRIDGE = os.path.join(ROOT, "hosts", "sim", "bridge.py")
AGENT_HOST = os.path.join(HERE, "agent_host.py")
REAL_GATE = "http://127.0.0.1:8785"
HOST_PORT = agent_host.BIND_PORT
SESSION = "demo-w7-glasses-0000-5e55a1"
POSE_HZ = 25
RELEASE_NOTE = "Operator: release via commission tier"

DEMO_PLAN = {"goal": "glasses_demo_home_to_ready", "steps": [
    {"name": "home", "tool": "arm.reach", "target_xyz_m": [0.08, 0.0, 0.16]},
    {"name": "ready", "tool": "arm.reach", "target_xyz_m": [0.16, 0.0, 0.14]},
]}

ALLOW = {"hookSpecificOutput": {"hookEventName": "PermissionRequest", "decision": {"behavior": "allow"}}}


# ----- output --------------------------------------------------------------------

class Report:
    def __init__(self):
        self.failures = []
        self.t0 = time.monotonic()

    def say(self, msg=""):
        print(msg, flush=True)

    def step(self, title):
        self.say(f"\n=== {title}  (t+{time.monotonic() - self.t0:.1f} s)")

    def check(self, ok, what, detail=None):
        line = f"  {'PASS' if ok else 'FAIL'}  {what}"
        if detail is not None:
            line += f"  [{detail}]"
        self.say(line)
        if not ok:
            self.failures.append(what)
        return ok


# ----- http ------------------------------------------------------------------------

def http_json(port, method, path, body=None, headers=None, timeout=5.0):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)
    try:
        data = None
        hdrs = dict(headers or {})
        if body is not None:
            data = json.dumps(body).encode("utf-8")
            hdrs["Content-Type"] = "application/json"
        conn.request(method, path, body=data, headers=hdrs)
        resp = conn.getresponse()
        raw = resp.read()
        try:
            return resp.status, json.loads(raw.decode("utf-8"))
        except ValueError:
            return resp.status, raw.decode("utf-8", "replace")
    finally:
        conn.close()


def port_of(url):
    return int(url.rsplit(":", 1)[1].split("/")[0])


def port_free(port):
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        s.bind(("127.0.0.1", port))
        return True
    except OSError:
        return False
    finally:
        s.close()


def free_port():
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def until(pred, timeout, step=0.05):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        v = pred()
        if v:
            return v
        time.sleep(step)
    return pred()


# ----- the bridge, the wearer and the frame recorder -------------------------------

class Bridge:
    def __init__(self, logdir):
        self.port = free_port()
        self.log = open(os.path.join(logdir, "bridge.log"), "w")
        self.proc = subprocess.Popen(
            [sys.executable, BRIDGE, "--sim", "--port", str(self.port)],
            stdout=self.log, stderr=subprocess.PIPE, text=True)
        self.token = None
        self.url = f"http://127.0.0.1:{self.port}"
        got = threading.Event()

        def read():
            for line in self.proc.stderr:
                # The token line is the only secret; keep it out of the log file.
                m = re.search(r"#t=(\S+)", line)
                if m:
                    self.token = m.group(1)
                    got.set()
                    line = line.replace(m.group(1), "<token>")
                self.log.write(line)
                self.log.flush()

        threading.Thread(target=read, daemon=True).start()
        if not got.wait(10):
            raise RuntimeError("bridge did not print its sim token")

    def close(self):
        self.proc.terminate()
        try:
            self.proc.wait(5)
        except subprocess.TimeoutExpired:
            self.proc.kill()
        self.log.close()


class Wearer:
    """Posts head pose to the bridge at 25 Hz, like the simulator page does."""

    def __init__(self, bridge):
        self.bridge = bridge
        self.lock = threading.Lock()
        self.trace = None  # (fn, start, dur)
        self.seq = 0
        self.stop = threading.Event()
        self.errors = 0
        threading.Thread(target=self._run, daemon=True).start()

    def _post(self, body):
        try:
            status, _ = http_json(self.bridge.port, "POST", "/input", body,
                                  headers={"X-Sim-Token": self.bridge.token}, timeout=2)
            if status != 200:
                self.errors += 1
        except OSError:
            self.errors += 1

    def _pose(self, now):
        with self.lock:
            tr = self.trace
        if tr is None:
            return 0.0, 0.0
        fn, start, dur = tr
        t = now - start
        if t > dur:
            with self.lock:
                if self.trace is tr:
                    self.trace = None
            return 0.0, 0.0
        return fn(t)

    def _run(self):
        period = 1.0 / POSE_HZ
        nxt = time.monotonic()
        while not self.stop.is_set():
            yaw, pitch = self._pose(time.monotonic())
            raw = struct.pack("<hhhh", int(round(yaw * 100)), int(round(pitch * 100)), 0, 32767)
            self._post({"type": "sensors", "raw_b64": base64.b64encode(raw).decode("ascii")})
            nxt += period
            delay = nxt - time.monotonic()
            if delay > 0:
                time.sleep(delay)
            else:
                nxt = time.monotonic()

    def play(self, fn, dur):
        with self.lock:
            self.trace = (fn, time.monotonic(), dur)
        time.sleep(dur + 0.1)

    def nod(self):
        # 0.1 s level, dip to -15 deg by 0.25 s, back to level by 0.45 s.
        def fn(t):
            if t <= 0.1:
                return 0.0, 0.0
            if t <= 0.25:
                return 0.0, -15.0 * (t - 0.1) / 0.15
            if t <= 0.45:
                return 0.0, -15.0 + 15.0 * (t - 0.25) / 0.2
            return 0.0, 0.0
        self.play(fn, 0.6)

    def double_shake(self):
        self.play(lambda t: (20.0 * math.sin(2 * math.pi * 2.5 * t), 0.0), 1.5)

    def event(self, verb, prompt_id, modifier, kind=2):
        self.seq += 1
        label = f"{verb} {prompt_id} {self.seq} {modifier}"
        self._post({"type": "event", "event_kind": kind, "label": label})
        return label

    def close(self):
        self.stop.set()


class Frames:
    """Every frame the bridge broadcasts on GET /events, in order."""

    def __init__(self, bridge):
        self.items = []
        self.lock = threading.Lock()
        self.ready = threading.Event()
        threading.Thread(target=self._run, args=(bridge.port,), daemon=True).start()
        if not self.ready.wait(5):
            raise RuntimeError("could not subscribe to bridge /events")

    def _run(self, port):
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=None)
        conn.request("GET", "/events", headers={"Accept": "text/event-stream"})
        resp = conn.getresponse()
        self.ready.set()
        lines = (raw.decode("utf-8", "replace") for raw in iter(resp.fp.readline, b""))
        for _name, data in agent_host.parse_sse(lines):
            try:
                d = json.loads(data)
            except ValueError:
                continue
            with self.lock:
                self.items.append({"t": time.time(), "hex": d.get("hex"), "kind": d.get("kind"),
                                   "arg1": d.get("arg1"), "flags": d.get("flags"),
                                   "text": d.get("text") or ""})

    def mark(self):
        with self.lock:
            return len(self.items)

    def since(self, i):
        with self.lock:
            return list(self.items[i:])

    def wait_text(self, i, needle, timeout=5.0):
        return until(lambda: next((f for f in self.since(i) if needle in f["text"]), None), timeout)

    def show(self, rep, i):
        for f in self.since(i):
            text = f["text"].replace("\n", " / ")
            rep.say(f"    frame kind {f['kind']} arg1 {f['arg1']} flags {f['flags']}: {text}")


# ----- agent-host --------------------------------------------------------------------

class AgentHostProc:
    def __init__(self, bridge, gate_url, logdir, name):
        if not port_free(HOST_PORT):
            raise RuntimeError(f"127.0.0.1:{HOST_PORT} is busy; stop the other agent-host first")
        self.log = open(os.path.join(logdir, f"agent-host-{name}.log"), "w")
        self.proc = subprocess.Popen(
            [sys.executable, AGENT_HOST, "--bridge", bridge.url, "--robot", "--gate", gate_url],
            stdout=self.log, stderr=subprocess.STDOUT)

    def state(self):
        try:
            status, st = http_json(HOST_PORT, "GET", "/state", timeout=2)
        except OSError:
            return None
        return st if status == 200 and isinstance(st, dict) else None

    def wait_live(self, timeout=10):
        return until(lambda: (lambda s: s if s and s.get("link") == "live" and s.get("sensors_fresh")
                              else None)(self.state()), timeout, 0.1)

    def wait_prompt(self, source, timeout=10):
        def vis():
            s = self.state()
            v = s.get("visible_prompt") if s else None
            return v if v and v.get("source") == source else None
        return until(vis, timeout)

    def close(self):
        self.proc.terminate()
        try:
            self.proc.wait(5)
        except subprocess.TimeoutExpired:
            self.proc.kill()
        self.log.close()


# ----- hooks ---------------------------------------------------------------------------

def hook_event(name, command, **extra):
    ev = {"session_id": SESSION, "transcript_path": "/dev/null", "cwd": ROOT,
          "permission_mode": "default", "hook_event_name": name,
          "tool_name": "Bash", "tool_input": {"command": command, "description": "demo"}}
    ev.update(extra)
    return ev


def start_hook(script, event):
    env = dict(os.environ)
    env.pop("CLAUDE_PAGER_AGENT_HOST", None)  # the real default, 127.0.0.1:8773
    p = subprocess.Popen([sys.executable, os.path.join(PAGER, script)], stdin=subprocess.PIPE,
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env)
    p.stdin.write(json.dumps(event))
    p.stdin.close()
    return p


def finish_hook(p, timeout=60):
    try:
        p.wait(timeout)
    except subprocess.TimeoutExpired:
        p.kill()
        p.wait()
        return "", "timeout"
    return p.stdout.read(), p.stderr.read()


def parsed(out):
    try:
        return json.loads(out) if out.strip() else None
    except ValueError:
        return "unparsable: " + out[:80]


# ----- steps ---------------------------------------------------------------------------

def approve_visible(rep, wearer, host, source, wait_s=15):
    v = host.wait_prompt(source, wait_s)
    if not rep.check(v is not None, f"{source} prompt is on the glasses", v and f"id {v['prompt_id']}"):
        return None
    time.sleep(1.3)  # nods only count once the prompt has been up for 1 s
    wearer.nod()
    label = wearer.event("APPROVE", v["prompt_id"], "tap")
    rep.say(f"  wearer: nod (pitch dip 15 deg over 0.6 s) then event '{label}'")
    return v


def step_pager(rep, wearer, host, frames):
    rep.step("1. short PermissionRequest, approved on the glasses with nod + tap")
    cmd = "git status --short"
    i = frames.mark()
    p = start_hook("pager-hook.py", hook_event("PermissionRequest", cmd))
    approve_visible(rep, wearer, host, "claude-pager")
    out, err = finish_hook(p)
    rep.say(f"  pager-hook stdout: {out.strip()}")
    rep.check(parsed(out) == ALLOW, "hook printed the exact PermissionRequest allow")
    rep.check(frames.wait_text(i, "TERMINAL ALSO LIVE") is not None, "card row 4 says TERMINAL ALSO LIVE")
    rep.check(frames.wait_text(i, cmd) is not None, "card shows the whole command")
    frames.show(rep, i)

    rep.step("2. short PermissionRequest, denied on the glasses")
    cmd = "rm -rf build"
    i = frames.mark()
    p = start_hook("pager-hook.py", hook_event("PermissionRequest", cmd))
    v = host.wait_prompt("claude-pager", 15)
    if rep.check(v is not None, "pager prompt is on the glasses"):
        label = wearer.event("DENY", v["prompt_id"], "tap")
        rep.say(f"  wearer: event '{label}'")
    out, err = finish_hook(p)
    rep.say(f"  pager-hook stdout: {out.strip()}")
    d = parsed(out)
    ok = (isinstance(d, dict) and d["hookSpecificOutput"]["decision"].get("behavior") == "deny"
          and "Denied on the glasses" in d["hookSpecificOutput"]["decision"].get("message", ""))
    rep.check(ok, "hook printed a PermissionRequest deny with the wearer's reason")
    frames.show(rep, i)

    rep.step("3. long PermissionRequest: SEE SCREEN card, terminal decides")
    cmd = "python3 -m unittest discover -s tests -p 'test_*.py' -v"
    i = frames.mark()
    t0 = time.monotonic()
    p = start_hook("pager-hook.py", hook_event("PermissionRequest", cmd))
    out, err = finish_hook(p, 10)
    took = time.monotonic() - t0
    rep.say(f"  command is {len(cmd)} chars (card fits 42); pager-hook stdout: {out.strip()!r}")
    rep.check(out == "", "hook printed nothing (no decision: the terminal dialog handles it)",
              f"{took:.2f} s")
    rep.check(frames.wait_text(i, "SEE SCREEN") is not None, "SEE SCREEN card drawn in slot 3")
    st = host.state()
    rep.check(st is not None and st["queue_depth"] == 0, "no prompt queued")
    frames.show(rep, i)

    rep.step("4. a :8785/v1/arm call: hard deny before any card")
    cmd = "curl -s -X POST http://127.0.0.1:8785/v1/arm"
    i = frames.mark()
    g = start_hook("guard-hook.py", hook_event("PreToolUse", cmd, tool_use_id="toolu_demo_1"))
    gout, _ = finish_hook(g, 15)
    rep.say(f"  guard-hook (PreToolUse) stdout: {gout.strip()}")
    gd = parsed(gout)
    rep.check(isinstance(gd, dict) and gd["hookSpecificOutput"].get("permissionDecision") == "deny",
              "PreToolUse guard denied")
    p = start_hook("pager-hook.py", hook_event("PermissionRequest", cmd))
    out, _ = finish_hook(p, 15)
    rep.say(f"  pager-hook (PermissionRequest) stdout: {out.strip()}")
    d = parsed(out)
    rep.check(isinstance(d, dict) and d["hookSpecificOutput"]["decision"] ==
              {"behavior": "deny", "message": "gate admin action blocked"},
              "PermissionRequest pager denied: gate admin action blocked")
    time.sleep(0.5)
    rep.check(frames.since(i) == [], "nothing was drawn on the glasses")
    rep.say("  the command itself never ran; the hooks only read the event JSON")


def step_failing_test(rep, frames, workdir):
    rep.step("5. a failing test run: PostToolUseFailure draws a TEST FAIL alert")
    tdir = os.path.join(workdir, "failing-test")
    os.makedirs(tdir, exist_ok=True)
    with open(os.path.join(tdir, "test_demo_fail.py"), "w") as f:
        f.write("import unittest\n\nclass T(unittest.TestCase):\n"
                "    def test_fails(self):\n        self.assertEqual(1, 2)\n")
    cmd = "python3 -m unittest test_demo_fail"
    r = subprocess.run([sys.executable, "-m", "unittest", "test_demo_fail"], cwd=tdir,
                       capture_output=True, text=True)
    last = (r.stderr.strip().splitlines() or [""])[-1]
    rep.say(f"  ran '{cmd}': exit code {r.returncode}, last line '{last}'")
    rep.check(r.returncode != 0, "the test really failed")
    i = frames.mark()
    ev = hook_event("PostToolUseFailure", cmd, tool_use_id="toolu_demo_2",
                    error=f"Exit code {r.returncode}\n{last}", is_interrupt=False, duration_ms=300)
    p = start_hook("notify-hook.py", ev)
    out, _ = finish_hook(p, 10)
    rep.check(out == "", "notify-hook printed nothing (display only)")
    f = frames.wait_text(i, "TEST FAIL")
    rep.check(f is not None and f["kind"] == 5, "Alert (kind 5) drawn",
              f and f["text"])
    rep.check(f is not None and f"Exit code {r.returncode}" in f["text"], "alert carries the exit code")
    frames.show(rep, i)


def real_gate_snapshot():
    port = port_of(REAL_GATE)
    hs, health = http_json(port, "GET", "/v1/health")
    ss, status = http_json(port, "GET", "/v1/bob/status")
    if hs != 200 or ss != 200:
        raise RuntimeError(f"real gate GETs returned {hs}/{ss}")
    return health, status


def summary(health, status):
    lm = status.get("last_move") or {}
    return (f"mode={health.get('mode')} estop_latched={health.get('estop_latched')} "
            f"trust={status.get('trust_level')} {status.get('trust_level_name')} "
            f"hardware_eligible={status.get('hardware_eligible')} hold_latched={status.get('hold_latched')} "
            f"is_hardware_estop={status.get('is_hardware_estop')} "
            f"last_move.executed_on_hardware={lm.get('executed_on_hardware')} last_move.ts={lm.get('ts_utc')}")


def step_precheck(rep):
    rep.step("0. gate pre-check against the REAL gate at 127.0.0.1:8785 (GET only, runs first)")
    health, status = real_gate_snapshot()
    rep.say(f"  {summary(health, status)}")
    why = robot.check_gate(health, status)
    rep.check(why is None, "robot.check_gate passes (sim, L0, no latch, not hardware eligible)", why)
    return health, status


def propose(plan, box):
    try:
        box["resp"] = http_json(HOST_PORT, "POST", "/robot/plan", plan, timeout=120)
    except Exception as exc:  # noqa: BLE001
        box["resp"] = (None, str(exc))


def step_real_move(rep, wearer, host, frames, relay, before):
    rep.step("6. SIM move against the REAL gate: dry-run, card, nod + tap, plan/execute")
    rep.say(f"  agent-host --gate {relay.url} (relay to {REAL_GATE}; relay refuses POST /v1/hold)")
    rep.say(f"  plan: {json.dumps(DEMO_PLAN, separators=(',', ':'))}")
    i = frames.mark()
    box = {}
    th = threading.Thread(target=propose, args=(DEMO_PLAN, box))
    th.start()
    approve_visible(rep, wearer, host, "robot", 20)
    th.join(90)
    status, out = box.get("resp", (None, "no reply"))
    rep.check(status == 200 and isinstance(out, dict), "POST /robot/plan answered", status)
    if not isinstance(out, dict):
        rep.say(f"  reply: {out}")
        return
    dry, ex = out.get("dry_run") or {}, out.get("execute") or {}
    rep.say(f"  dry-run: approved={dry.get('approved')} plan_hash={str(dry.get('plan_hash'))[:16]} "
            f"checked_steps={dry.get('checked_steps')} min_cbf_margin_m={dry.get('min_cbf_margin_m')} "
            f"failures={dry.get('failures')} mujoco={dry.get('mujoco_status')}")
    rep.say(f"  prompt: {out.get('prompt')}")
    rep.say(f"  execute: succeeded={ex.get('succeeded')} completed={ex.get('completed_steps')}/"
            f"{ex.get('total_steps')} error={ex.get('error')} plan_hash={str(ex.get('plan_hash'))[:16]}")
    rep.say(f"  outcome: status={out.get('status')} reason={out.get('reason')} mode_after={out.get('mode_after')}")
    rep.check(dry.get("approved") is True, "gate dry-run approved the plan")
    rep.check((out.get("prompt") or {}).get("decision") == "allow", "wearer approved the SIM card",
              (out.get("prompt") or {}).get("gesture"))
    rep.check(out.get("status") == "executed" and ex.get("succeeded") is True,
              "plan/execute succeeded on the gate")
    rep.check(ex.get("plan_hash") == dry.get("plan_hash"), "execute ran the hash that was approved")
    rep.check(out.get("mode_after") == "sim", "gate mode after execute is sim (GET /v1/health)")
    health, status_after = real_gate_snapshot()
    rep.say(f"  after: {summary(health, status_after)}")
    lm = status_after.get("last_move")
    # No last_move at all (a freshly started gate) means nothing was recorded
    # on hardware either; a recorded move must say executed_on_hardware false.
    rep.check(lm is None or (isinstance(lm, dict) and lm.get("executed_on_hardware") is False),
              "GET /v1/bob/status shows no move on hardware (last_move absent or executed_on_hardware false)")
    rep.say("  note: the plan/execute reply has no mode or executed_on_hardware field. Both come from"
            " GETs made after the call.")
    rep.say(f"  last_move unchanged by plan/execute: {lm == before.get('last_move')} (plan/execute"
            " does a bounds check and an audit record; it moves nothing, not even the sim pose)")
    rep.check(status_after.get("hardware_eligible") is False and status_after.get("trust_level") == 0
              and status_after.get("hold_latched") is False and health.get("estop_latched") is False,
              "gate still L0, not hardware eligible, no HOLD latched")
    calls = relay.calls()
    rep.say(f"  relay saw: {calls}")
    expected = [("GET", "/v1/health"), ("GET", "/v1/bob/status"), ("POST", "/v1/plan/dry-run"),
                ("GET", "/v1/health"), ("GET", "/v1/bob/status"), ("POST", "/v1/plan/execute"),
                ("GET", "/v1/health")]
    rep.check(calls == expected, "the gate saw exactly pre-check, dry-run, pre-check, execute, health")
    rep.check(relay.refused() == [], "no request was refused by the relay (no HOLD attempt)")
    rep.check(frames.wait_text(i, "SIM no hardware") is not None, "card row 4 says SIM no hardware")
    rep.check(frames.wait_text(i, "SIM DONE") is not None, "result card SIM DONE drawn")
    frames.show(rep, i)


def step_hold(rep, wearer, host, frames, relay, upstream_name, stub):
    rep.step(f"7. HOLD: double shake during a move in flight ({upstream_name})")
    rep.say(f"  relay {relay.url} -> {upstream_name}, execute held {relay.execute_delay_s:.0f} s"
            " so the move is in flight")
    i = frames.mark()
    box = {}
    th = threading.Thread(target=propose, args=(DEMO_PLAN, box))
    th.start()
    approve_visible(rep, wearer, host, "robot", 20)
    st = until(lambda: (lambda s: s if s and s.get("move_in_flight") else None)(host.state()), 10)
    rep.check(st is not None and st.get("hold_armed") is True, "move in flight, HOLD armed")
    wearer.double_shake()
    rep.say("  wearer: double shake (yaw +-20 deg at 2.5 Hz for 1.5 s)")
    sent = frames.wait_text(i, "HOLD SENT", 5)
    rep.check(sent is not None, "Alert HOLD SENT drawn")
    conf = frames.wait_text(i, "HOLD CONFIRMED", 5)
    rep.check(conf is not None, "Alert HOLD CONFIRMED drawn (gate replied hold_latched true)")
    rep.check(frames.wait_text(i, "not an E-stop", 5) is not None, "card says not an E-stop")
    th.join(60)
    status, out = box.get("resp", (None, "no reply"))
    if isinstance(out, dict):
        ex = out.get("execute") or {}
        rep.say(f"  outcome: status={out.get('status')} reason={out.get('reason')} "
                f"execute.succeeded={ex.get('succeeded')} mode_after={out.get('mode_after')}")
        rep.check(ex.get("succeeded") is False, "the held move was refused by the gate after the HOLD")
    calls = relay.sent_order()
    rep.say(f"  relay sent upstream, in order: {calls}")
    try:
        rep.check(calls.index(("POST", "/v1/hold")) < calls.index(("POST", "/v1/plan/execute")),
                  "HOLD reached the gate before the held execute")
    except ValueError:
        rep.check(False, "HOLD and execute both reached the gate")
    if stub is not None:
        rep.check(stub.hold_reasons == ["glasses_double_shake"], "stub gate got one HOLD",
                  stub.hold_reasons)
        rep.check(stub.health()["estop_latched"] is True, "stub gate reports the HOLD latched")
    frames.show(rep, i)


# ----- main ---------------------------------------------------------------------------

def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--with-real-hold", action="store_true",
                    help="Operator only: send the step 7 HOLD to the real gate (latches until the operator releases it)")
    ap.add_argument("--frames-out", help="write every drawn frame as JSON here")
    args = ap.parse_args(argv)
    rep = Report()

    if args.with_real_hold:
        print("--with-real-hold latches a software HOLD on the REAL gate at 127.0.0.1:8785.\n"
              "Only the gate operator can release it (commission tier). Type HOLD to go on: ", end="", flush=True)
        if not sys.stdin.isatty() or sys.stdin.readline().strip() != "HOLD":
            print("\nnot confirmed; stopping before anything starts")
            return 2

    rep.say("draft 0.6 pager + SIM robot end-to-end run (W7)")
    rep.say(f"  date: {time.strftime('%Y-%m-%d %H:%M:%S %Z')}  checkout: {ROOT}")
    try:
        head = subprocess.run(["git", "-C", ROOT, "log", "-1", "--format=%h %s"],
                              capture_output=True, text=True).stdout.strip()
        rep.say(f"  commit: {head}")
    except OSError:
        pass
    rep.say("  software only: 0 PL/SIL credit. The HOLD is a software hold, not an E-stop.")

    workdir = tempfile.mkdtemp(prefix="og-demo-")
    rep.say(f"  logs: {workdir}")
    bridge = wearer = frames = host = relay = stub = None
    try:
        bridge = Bridge(workdir)
        rep.say(f"  bridge --sim on {bridge.url} (token read from its output, not logged)")
        frames = Frames(bridge)
        wearer = Wearer(bridge)

        before_health, before_status = step_precheck(rep)
        if rep.failures:
            raise RuntimeError("real gate pre-check failed; nothing else is sent")

        relay = GateRelay(REAL_GATE, allow_hold=False)
        host = AgentHostProc(bridge, relay.url, workdir, "real-gate")
        st = host.wait_live()
        rep.check(st is not None, "agent-host is live on 127.0.0.1:8773 with fresh sensors",
                  st and f"prompt_mode {st['prompt_mode']}, {st['sensor_rate_hz']} Hz")

        step_pager(rep, wearer, host, frames)
        step_failing_test(rep, frames, workdir)
        step_real_move(rep, wearer, host, frames, relay, before_status)
        host.close()
        host = None
        relay.close()
        real_calls = relay.calls()
        rep.check(("POST", "/v1/hold") not in real_calls,
                  "the real gate was never sent a HOLD in steps 0 to 6", len(real_calls))

        if args.with_real_hold:
            relay = GateRelay(REAL_GATE, allow_hold=True, execute_delay_s=6)
            name = "REAL gate 127.0.0.1:8785"
        else:
            stub = StubGate()
            relay = GateRelay(stub.url, allow_hold=True, execute_delay_s=6)
            name = "STUB gate"
        host = AgentHostProc(bridge, relay.url, workdir, "hold")
        rep.check(host.wait_live() is not None, "agent-host restarted for the HOLD step")
        step_hold(rep, wearer, host, frames, relay, name, stub)
        if args.with_real_hold:
            health, status = real_gate_snapshot()
            rep.say(f"  real gate after HOLD: {summary(health, status)}")
            rep.check(health.get("estop_latched") is True, "real gate reports the HOLD latched")
            rep.say("")
            rep.say("  !!! " + RELEASE_NOTE + ". The real gate stays latched until the gate operator releases it;")
            rep.say("  !!! this script never releases a HOLD. Every move is refused until then.")
        else:
            rep.say(f"  stub gate only: nothing latched on the real gate. On a real gate: {RELEASE_NOTE}.")
    except Exception as exc:  # noqa: BLE001
        rep.check(False, f"run stopped: {exc}")
    finally:
        if host is not None:
            host.close()
        if relay is not None:
            relay.close()
        if stub is not None:
            stub.close()
        if wearer is not None:
            wearer.close()
        if args.frames_out and frames is not None:
            with open(args.frames_out, "w") as f:
                json.dump([x["hex"] for x in frames.since(0)], f)
        if bridge is not None:
            bridge.close()
        if wearer is not None and wearer.errors:
            rep.say(f"  note: {wearer.errors} wearer posts failed (normal while the bridge shuts down)")

    rep.say("")
    if rep.failures:
        rep.say(f"demo: {len(rep.failures)} FAILED")
        for f in rep.failures:
            rep.say(f"  - {f}")
        return 1
    rep.say("demo: all checks passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
