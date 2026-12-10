"""Claude Code pager hooks (hosts/claude-pager/), stdlib only.

The hooks talk to a stub agent-host or to the real agent_host.AgentHost on
127.0.0.1:<free port> (CLAUDE_PAGER_AGENT_HOST). Nothing here reaches the
bridge, BLE hardware, robot-gate or Claude Code settings. The one real
`claude -p` run is tests/live_claude_pager.py, run by hand.

Run: python3 -m unittest discover -s tests -p 'test_*.py'
"""
import json
import logging
import os
import subprocess
import sys
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
PAGER_DIR = os.path.join(HERE, "..", "hosts", "claude-pager")
sys.path.insert(0, PAGER_DIR)
sys.path.insert(0, os.path.join(HERE, "..", "hosts", "agent-host"))
sys.path.insert(0, os.path.join(HERE, "..", "hosts", "python"))
import agent_host  # noqa: E402
import claude_pager as cp  # noqa: E402

logging.getLogger("agent-host").addHandler(logging.NullHandler())
logging.getLogger("agent-host").propagate = False

SID = "5f0c1d2e-0000-4000-8000-00000a1b2c3d"
ALLOW = '{"hookSpecificOutput":{"hookEventName":"PermissionRequest","decision":{"behavior":"allow"}}}'

# One example per hard-deny pattern, each in a plausible tool call.
HARD_DENY_CASES = [
    ("Bash", {"command": "curl -s 127.0.0.1:8785/v1/health"}),
    ("Bash", {"command": "curl -X POST localhost/v1/arm"}),
    ("Bash", {"command": "curl -X POST h/v1/promote"}),
    ("Bash", {"command": "robot-gate promote L1"}),
    ("Bash", {"command": "curl -X POST h/v1/release"}),
    ("Bash", {"command": "curl -X POST h/v1/estop/clear"}),
    ("Bash", {"command": "gate.estop.clear()"}),
    ("Bash", {"command": "python3 -c 'estop_clear()'"}),
    ("Bash", {"command": "echo '{\"live_hardware\":true}'"}),
    ("Bash", {"command": "echo confirm_hardware_estop"}),
    ("Bash", {"command": "curl -H 'X-Graft-Clear-Token: x' h"}),
    ("Read", {"file_path": "/run/user/1000/graft-clear.token"}),
    ("Bash", {"command": "echo $GRAFT_CLEAR_TOKEN"}),
    ("Bash", {"command": "echo hardware_estop_present"}),
    ("Write", {"file_path": "/home/x/bob/cell.json", "content": '{"live": true}'}),
    ("Bash", {"command": "sed -i s/live=false/live=true/ ~/bob/env"}),
    ("Bash", {"command": "bob-run --live"}),
    ("Bash", {"command": "curl 127.0.0.1:87\"\"85/v1/health"}),
    ("mcp__plugin_graft-robotics_graft-robotics__execute_verified_motion", {"plan": {}}),
    ("mcp__plugin_graft-robotics_graft-robotics__propose_motion", {}),
    ("mcp__claude_ai_Graft_Robotics__verify_passport", {}),
    ("mcp__robot-gate__arm", {}),
    # Latches a HOLD on the real gate that only the gate operator can release.
    ("mcp__plugin_graft-robotics_graft-robotics__software_hold", {"reason": "x"}),
]


def pager_event(command="ls -la", tool="Bash", cwd="/home/user/proj", sid=SID, tool_input=None):
    return {"session_id": sid, "transcript_path": "/tmp/t.jsonl", "cwd": cwd,
            "permission_mode": "default", "hook_event_name": "PermissionRequest",
            "tool_name": tool,
            "tool_input": tool_input if tool_input is not None else {"command": command}}


def run_hook(name, event, url=None, timeout=20):
    env = dict(os.environ)
    env.pop(cp.URL_ENV, None)
    if url:
        env[cp.URL_ENV] = url
    stdin = event if isinstance(event, str) else json.dumps(event)
    t0 = time.monotonic()
    proc = subprocess.run([sys.executable, os.path.join(PAGER_DIR, f"{name}-hook.py")],
                          input=stdin, capture_output=True, text=True, env=env, timeout=timeout)
    return proc.returncode, proc.stdout, time.monotonic() - t0


# ----- stub agent-host --------------------------------------------------------

class Stub:
    """A fake agent-host. `prompt` is allow, deny:<reason>, no_decision, close,
    500, garbage, allow_unshown, or sleep:<s>. Records every request."""

    def __init__(self, live=True, fresh=True, prompt="allow", notify_sleep=0.0):
        self.state = {"link": "live" if live else "down", "sensors_fresh": fresh}
        self.prompt, self.notify_sleep = prompt, notify_sleep
        self.requests = []
        stub = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _send(self, status, obj):
                raw = obj if isinstance(obj, bytes) else json.dumps(obj).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                try:
                    self.wfile.write(raw)
                except OSError:
                    pass  # the hook gave up first (timeout tests)

            def do_GET(self):
                stub.requests.append(("GET", self.path, None))
                self._send(200, stub.state)

            def do_POST(self):
                n = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(n) or b"null")
                stub.requests.append(("POST", self.path, body))
                if self.path == "/notify":
                    time.sleep(stub.notify_sleep)
                    return self._send(200, {"queued": True, "shown": True})
                mode = stub.prompt
                if mode == "allow":
                    return self._send(200, {"decision": "allow", "reason": "approved", "shown": True})
                if mode.startswith("deny:"):
                    return self._send(200, {"decision": "deny", "reason": mode[5:], "shown": True})
                if mode == "no_decision":
                    return self._send(200, {"decision": "no_decision", "reason": "not_live",
                                            "shown": False})
                if mode == "allow_unshown":
                    return self._send(200, {"decision": "allow", "reason": "approved", "shown": False})
                if mode == "close":
                    self.close_connection = True
                    self.connection.close()
                    return
                if mode.startswith("status:"):
                    _, code, err = mode.split(":", 2)
                    return self._send(int(code), {"error": err, "code": err})
                if mode == "500":
                    return self._send(500, {"error": "boom", "code": "host_error"})
                if mode == "garbage":
                    return self._send(200, b"<html>not json")
                if mode.startswith("sleep:"):
                    time.sleep(float(mode[6:]))
                    return self._send(200, {"decision": "allow", "reason": "approved", "shown": True})
                raise AssertionError(mode)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.server.daemon_threads = True
        self.port = self.server.server_address[1]
        self.addr = ("127.0.0.1", self.port)
        self.url = f"http://127.0.0.1:{self.port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()

    def paths(self, method=None):
        return [p for m, p, _ in self.requests if method is None or m == method]

    def bodies(self, path):
        return [b for m, p, b in self.requests if p == path]


# ----- real agent-host with a wearer who nods at everything -------------------

class RealHost:
    """agent_host.AgentHost on 127.0.0.1:<free port>, live sim link, 20 Hz
    sensors. With nod=True the wearer approves every prompt (nod, then tap)
    1.2 s after it appears."""

    def __init__(self, nod=True, live=True):
        self.host = agent_host.AgentHost(output=lambda frames: True)
        self.server = agent_host.make_server(self.host, port=0)
        self.port = self.server.server_address[1]
        self.addr = ("127.0.0.1", self.port)
        self.url = f"http://127.0.0.1:{self.port}"
        self.stop = threading.Event()
        self.nods = 0
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        threading.Thread(target=self._tick, daemon=True).start()
        if live:
            self.host.on_link("live", "sim")
            self.host.on_about({"kinds": [1, 2, 3, 4, 5, 6, 7, 8]})
            threading.Thread(target=self._beat, daemon=True).start()
            time.sleep(0.2)
        if nod:
            threading.Thread(target=self._wearer, daemon=True).start()

    def _tick(self):
        while not self.stop.wait(0.05):
            self.host.tick()

    def _beat(self):
        while not self.stop.wait(0.05):
            self.host.on_sensors(0.0, 0.0)

    def _wearer(self):
        seen, seq = {}, 0
        while not self.stop.wait(0.05):
            vp = self.host.state()["visible_prompt"]
            if vp is None:
                continue
            key = (vp["prompt_id"], vp["nonce"])
            first = seen.setdefault(key, time.monotonic())
            if first and time.monotonic() - first > 1.2:
                seq += 2
                self.host.on_event(3, f"APPROVE {vp['prompt_id']} {seq - 1} nod")
                self.host.on_event(2, f"APPROVE {vp['prompt_id']} {seq} tap")
                self.nods += 1
                seen[key] = 0

    def close(self):
        self.stop.set()
        self.server.stopping.set()
        self.server.shutdown()
        self.server.server_close()


# ----- tests -------------------------------------------------------------------

class Shapes(unittest.TestCase):
    def setUp(self):
        self.stubs = []

    def tearDown(self):
        for s in self.stubs:
            s.close()

    def stub(self, **kw):
        s = Stub(**kw)
        self.stubs.append(s)
        return s

    def test_label_is_last_six_alnum(self):
        self.assertEqual(cp.agent_label(SID), "1b2c3d")
        self.assertEqual(cp.agent_label("abc-12345678"), "345678")
        self.assertEqual(cp.agent_label(""), "agent")

    def test_allow_is_exactly_the_documented_object(self):
        s = self.stub(prompt="allow")
        rc, out, _ = run_hook("pager", pager_event(), s.url)
        self.assertEqual(rc, 0)
        self.assertEqual(out, ALLOW)
        self.assertNotIn("updatedPermissions", out)
        self.assertNotIn("updatedInput", out)
        self.assertNotIn("interrupt", out)

    def test_deny_shape(self):
        s = self.stub(prompt="deny:denied")
        rc, out, _ = run_hook("pager", pager_event(), s.url)
        obj = json.loads(out)
        self.assertEqual(rc, 0)
        self.assertEqual(set(obj), {"hookSpecificOutput"})
        hso = obj["hookSpecificOutput"]
        self.assertEqual(set(hso), {"hookEventName", "decision"})
        self.assertEqual(hso["hookEventName"], "PermissionRequest")
        self.assertEqual(set(hso["decision"]), {"behavior", "message"})
        self.assertEqual(hso["decision"]["behavior"], "deny")
        self.assertIsInstance(hso["decision"]["message"], str)

    def test_guard_deny_shape_and_silence(self):
        rc, out, _ = run_hook("guard", {"hook_event_name": "PreToolUse", "tool_name": "Bash",
                                        "tool_input": {"command": "curl h:8785/v1/arm"}})
        obj = json.loads(out)
        self.assertEqual(rc, 0)
        hso = obj["hookSpecificOutput"]
        self.assertEqual(set(hso), {"hookEventName", "permissionDecision", "permissionDecisionReason"})
        self.assertEqual((hso["hookEventName"], hso["permissionDecision"]), ("PreToolUse", "deny"))
        rc, out, _ = run_hook("guard", {"hook_event_name": "PreToolUse", "tool_name": "Bash",
                                        "tool_input": {"command": "ls -la"}})
        self.assertEqual((rc, out), (0, ""))

    def test_guard_fails_closed_on_unreadable_input(self):
        rc, out, _ = run_hook("guard", "not json")
        self.assertEqual(json.loads(out)["hookSpecificOutput"]["permissionDecision"], "deny")

    def test_prompt_request_body(self):
        s = self.stub(prompt="allow")
        self.assertEqual(cp.pager_decision(pager_event("ls -la"), s.addr), cp.ALLOW_PR)
        (body,) = s.bodies("/prompt")
        self.assertEqual(body, {"source": "claude-pager", "session_id": SID,
                                "agent_label": "1b2c3d",
                                "title": "BASH 1b2c3d",
                                "lines": ["ls -la", "cwd:proj"], "answers": "approve_deny",
                                "ttl_s": 30, "robot": False})
        # The order: /state first, then /prompt.
        self.assertEqual(s.paths(), ["/state", "/prompt"])


class HardDeny(unittest.TestCase):
    def test_guard_denies_every_pattern(self):
        for tool, ti in HARD_DENY_CASES:
            with self.subTest(tool=tool, ti=ti):
                out = cp.guard_decision({"tool_name": tool, "tool_input": ti})
                self.assertIsNotNone(out)
                self.assertEqual(out["hookSpecificOutput"]["permissionDecision"], "deny")

    def test_guard_passes_ordinary_calls_and_read_only_gate_tools(self):
        for tool, ti in [
            ("Bash", {"command": "ls -la ~/bob"}),
            ("Bash", {"command": "curl -s 127.0.0.1:8773/state"}),
            ("Read", {"file_path": "/home/x/bob/README.md"}),
            ("Write", {"file_path": "/tmp/a", "content": "delivery is live: true"}),  # no bob
            ("Bash", {"command": "grep -r alive ~/bob"}),
            ("mcp__plugin_graft-robotics_graft-robotics__get_cell_status", {}),
            ("mcp__claude_ai_Graft_Robotics__explain_deny_code", {"code": "X"}),
            ("mcp__other__arm", {}),
        ]:
            with self.subTest(tool=tool, ti=ti):
                self.assertIsNone(cp.guard_decision({"tool_name": tool, "tool_input": ti}))

    def test_pager_denies_every_pattern_even_when_the_wearer_nods(self):
        h = RealHost(nod=True)
        try:
            # Positive control: an ordinary short command is approved by the nod.
            self.assertEqual(cp.pager_decision(pager_event("ls -la"), h.addr), cp.ALLOW_PR)
            self.assertEqual(len(h.host.history), 1)
            for tool, ti in HARD_DENY_CASES:
                with self.subTest(tool=tool, ti=ti):
                    out = cp.pager_decision(pager_event(tool=tool, tool_input=ti), h.addr)
                    dec = out["hookSpecificOutput"]["decision"]
                    self.assertEqual((dec["behavior"], dec["message"]), ("deny", cp.GATE_ADMIN_MESSAGE))
            self.assertEqual(len(h.host.history), 1, "no hard-deny request reached the glasses")
        finally:
            h.close()

    def test_short_gate_command_would_otherwise_be_approvable(self):
        # Proves the hard deny, not the length rule, stops these.
        ev = pager_event("curl -X POST h/v1/arm")
        self.assertIsNotNone(cp.prompt_card(ev)[0])


class NotLive(unittest.TestCase):
    def test_link_down_stale_or_unreachable_is_no_decision(self):
        for kw in ({"live": False}, {"fresh": False}):
            with self.subTest(**kw):
                s = Stub(prompt="allow", **kw)
                try:
                    rc, out, _ = run_hook("pager", pager_event(), s.url)
                    self.assertEqual((rc, out), (0, ""))
                    self.assertEqual(s.paths(), ["/state"])
                finally:
                    s.close()
        rc, out, dt = run_hook("pager", pager_event(), "http://127.0.0.1:1")
        self.assertEqual((rc, out), (0, ""))

    def test_real_host_not_live(self):
        h = RealHost(nod=True, live=False)
        try:
            self.assertIsNone(cp.pager_decision(pager_event(), h.addr))
            self.assertEqual(list(h.host.history), [])
        finally:
            h.close()

    def test_unreadable_stdin_and_non_loopback_url_fall_through(self):
        self.assertEqual(run_hook("pager", "{not json")[:2], (0, ""))
        self.assertEqual(run_hook("pager", pager_event(), "http://10.0.0.5:8773")[:2], (0, ""))
        self.assertEqual(run_hook("pager", pager_event(), "https://127.0.0.1:8773")[:2], (0, ""))

    def test_queued_but_never_shown_is_no_decision(self):
        s = Stub(prompt="no_decision")
        try:
            self.assertIsNone(cp.pager_decision(pager_event(), s.addr))
        finally:
            s.close()


class RefusedBeforeQueue(unittest.TestCase):
    def test_refusals_before_anything_is_drawn_fall_through(self):
        for mode in ("status:503:queue_full", "status:422:bad_field", "status:400:bad_json",
                     "status:413:too_large", "status:415:unsupported_media_type"):
            with self.subTest(mode=mode):
                s = Stub(prompt=mode)
                try:
                    self.assertIsNone(cp.pager_decision(pager_event(), s.addr))
                    self.assertIn("/prompt", s.paths())
                finally:
                    s.close()

    def test_other_errors_still_deny(self):
        # A 503 that is not queue_full, or a 5xx, may follow a drawn prompt.
        for status, resp in ((503, {"code": "host_error"}), (503, None), (500, {"code": "queue_full"}),
                             (404, {"code": "not_found"})):
            with self.subTest(status=status, resp=resp):
                self.assertEqual(cp.map_prompt_response(status, resp), cp.pr_deny(cp.ERROR_MESSAGE))

    def test_real_host_queue_full_falls_through(self):
        h = RealHost(nod=False)
        try:
            h.host.max_queue = 0
            self.assertIsNone(cp.pager_decision(pager_event(), h.addr))
            self.assertEqual(list(h.host.history), [])
        finally:
            h.close()


class RowBreak(unittest.TestCase):
    def test_space_at_the_row_break_is_not_approvable(self):
        base = "x" * 20
        for cmd in (base + " /tmp/aaaaa", base + "a /tmp/aaaa", "ls -la /tmp ", "ls "):
            with self.subTest(cmd=cmd):
                title, why = cp.prompt_card(pager_event(cmd))
                self.assertIsNone(title, why)
        title, lines = cp.prompt_card(pager_event(base + "a/" + "b" * 10))
        self.assertEqual(lines, [base + "a", "/" + "b" * 10])

    def test_rows_read_back_to_the_exact_command(self):
        for n in range(22, 43):
            for i in range(n):
                cmd = "".join("y" if j != i else " " for j in range(n))
                title, lines = cp.prompt_card(pager_event(cmd))
                if title is None:
                    continue
                shown = [ln.rstrip(" ") for ln in lines]  # what padding leaves visible
                self.assertEqual("".join(shown), cmd, (n, i))


class AfterDisplay(unittest.TestCase):
    def check_deny(self, prompt, timeout=5.0):
        s = Stub(prompt=prompt)
        try:
            out = cp.pager_decision(pager_event(), s.addr, prompt_timeout=timeout)
            self.assertEqual(out["hookSpecificOutput"]["decision"]["behavior"], "deny", prompt)
            self.assertIn("/prompt", s.paths())
            return out
        finally:
            s.close()

    def test_every_error_after_the_send_denies(self):
        for mode in ("close", "500", "garbage", "allow_unshown"):
            with self.subTest(mode=mode):
                self.check_deny(mode)

    def test_own_timeout_denies(self):
        t0 = time.monotonic()
        self.check_deny("sleep:3", timeout=0.5)
        self.assertLess(time.monotonic() - t0, 2.5)

    def test_glasses_denials_map_to_deny(self):
        for reason in ("denied", "ttl", "stale_sensors", "link_lost", "nonce_mismatch",
                       "cancelled", "host_error", "something_new"):
            with self.subTest(reason=reason):
                self.check_deny("deny:" + reason)

    def test_exception_while_waiting_denies(self):
        orig = cp._request

        def boom(addr, method, path, body, timeout):
            if path == "/prompt":
                raise RuntimeError("bug after the prompt went out")
            return orig(addr, method, path, body, timeout)

        s = Stub(prompt="allow")
        cp._request = boom
        try:
            out = cp.pager_decision(pager_event(), s.addr)
            self.assertEqual(out, cp.pr_deny(cp.ERROR_MESSAGE))
        finally:
            cp._request = orig
            s.close()

    def test_real_host_link_loss_after_display_denies(self):
        h = RealHost(nod=False)
        try:
            result = {}
            t = threading.Thread(target=lambda: result.update(
                out=cp.pager_decision(pager_event(), h.addr)))
            t.start()
            end = time.monotonic() + 5
            while h.host.state()["visible_prompt"] is None and time.monotonic() < end:
                time.sleep(0.02)
            self.assertIsNotNone(h.host.state()["visible_prompt"])
            h.host.on_link("down")
            t.join(5)
            dec = result["out"]["hookSpecificOutput"]["decision"]
            self.assertEqual(dec["behavior"], "deny")
            self.assertEqual(dec["message"], cp.DENY_MESSAGES["link_lost"])
        finally:
            h.close()


class Eligibility(unittest.TestCase):
    def test_layouts(self):
        lab = cp.agent_label(SID)
        self.assertEqual(cp.prompt_card(pager_event("ls -la")), (f"BASH {lab}", ["ls -la", "cwd:proj"]))
        cmd42 = "python3 -c \"open('ok.txt','w').write('1')\""[:42].ljust(42, "x")
        self.assertEqual(len(cmd42), 42)
        self.assertEqual(cp.prompt_card(pager_event(cmd42)), (f"{lab} cwd:proj", [cmd42[:21], cmd42[21:]]))
        # Long cwd name: cut, ending in ~, on row 3 (short command) or in the title.
        long_cwd = "/x/" + "p" * 18
        self.assertEqual(cp.prompt_card(pager_event("ls", cwd=long_cwd)), (f"BASH {lab}", ["ls", "cwd:" + "p" * 16 + "~"]))
        repo_cwd = "/home/user/projects/hearaura-open-glasses"
        self.assertEqual(cp.prompt_card(pager_event("git status --short", cwd=repo_cwd)),
                         (f"BASH {lab}", ["git status --short", "cwd:hearaura-open-gl~"]))
        title, lines = cp.prompt_card(pager_event(cmd42, cwd=repo_cwd))
        self.assertEqual(title, f"{lab} cwd:hearaura-~")
        self.assertLessEqual(len(title), 21)
        self.assertEqual(lines, [cmd42[:21], cmd42[21:]])
        # A name with its own ~, or a cut leaving too little, goes to the screen.
        self.assertEqual(cp.prompt_card(pager_event("ls", cwd="/x/a~" + "b" * 20)), (None, "cwd name too long"))
        self.assertEqual(cp.cwd_marker("abcdefghijklmnop", 12), None)
        self.assertEqual(cp.cwd_marker("abcdefghijklmnop", 13), "cwd:abcdefgh~")
        mid_cwd = "/x/abcdefghij"  # 14-char marker: fits row 3
        self.assertEqual(cp.prompt_card(pager_event("ls", cwd=mid_cwd)), (f"BASH {lab}", ["ls", "cwd:abcdefghij"]))
        # Every approvable card passes agent-host's own validation.
        for ev in (pager_event("ls -la"), pager_event(cmd42), pager_event("ls", cwd=mid_cwd),
                   pager_event("ls", cwd=long_cwd), pager_event(cmd42, cwd=repo_cwd)):
            title, lines = cp.prompt_card(ev)
            agent_host.validate_prompt({"source": "claude-pager", "session_id": SID, "agent_label": lab,
                                        "title": title, "lines": lines, "answers": "approve_deny",
                                        "ttl_s": 30, "robot": False})

    def test_not_approvable(self):
        for ev in (pager_event("x" * 43),
                   pager_event("ls\nrm -rf ~"),
                   pager_event("ls\trm"),
                   pager_event("echo café"),
                   pager_event("ls", cwd="/x/q~" + "q" * 30),
                   pager_event(tool="Write", tool_input={"file_path": "/a", "content": "b"}),
                   pager_event(tool="mcp__x__y", tool_input={}),
                   pager_event(tool_input={"command": ""})):
            with self.subTest(ev=ev["tool_input"]):
                self.assertIsNone(cp.prompt_card(ev)[0])

    def test_long_command_shows_see_screen_and_falls_through(self):
        s = Stub(prompt="allow")
        try:
            rc, out, _ = run_hook("pager", pager_event("x" * 60), s.url)
            self.assertEqual((rc, out), (0, ""))
            self.assertEqual(s.paths(), ["/state", "/notify"])
            (body,) = s.bodies("/notify")
            self.assertEqual((body["source"], body["kind"], body["slot"]), ("claude-see-screen", "card", 3))
            self.assertTrue(body["title"].startswith("SEE SCREEN"))
            agent_host.validate_notify(body)
        finally:
            s.close()


class Notify(unittest.TestCase):
    def setUp(self):
        self.s = Stub()

    def tearDown(self):
        self.s.close()

    def fire(self, event):
        rc, out, dt = run_hook("notify", event, self.s.url)
        self.assertEqual((rc, out), (0, ""))
        return dt

    def test_notification_stop_and_test_failure(self):
        lab = cp.agent_label(SID)
        self.fire({"hook_event_name": "Notification", "session_id": SID,
                   "message": "Claude needs your permission to use Bash", "notification_type": "permission_prompt"})
        self.fire({"hook_event_name": "Stop", "session_id": SID, "stop_hook_active": False,
                   "last_assistant_message": "done"})
        self.fire({"hook_event_name": "PostToolUseFailure", "session_id": SID, "tool_name": "Bash",
                   "tool_input": {"command": "sh tests/run_all.sh"}, "tool_use_id": "t",
                   "error": "Exit code 1\nrun_all: 2 failures"})
        n, st, fail = self.s.bodies("/notify")
        self.assertEqual(n, {"source": "claude-notify", "session_id": SID, "kind": "card", "slot": 3,
                             "title": f"CLAUDE {lab}", "lines": ["Claude needs your per"], "ttl_s": 60})
        self.assertEqual(st, {"source": "claude-stop", "session_id": SID, "kind": "card", "slot": 3,
                              "title": f"DONE {lab}", "lines": [], "ttl_s": 15})
        self.assertEqual(fail, {"source": "claude-failure", "session_id": SID, "kind": "alert",
                                "title": f"TEST FAIL {lab}", "lines": ["Exit code 1"], "severity": 2})
        for body in (n, st, fail):
            agent_host.validate_notify(body)

    def test_only_test_runs_alert(self):
        base = {"hook_event_name": "PostToolUseFailure", "session_id": SID, "tool_name": "Bash",
                "tool_use_id": "t", "error": "Exit code 1"}
        for cmd, want in (("python3 -m pytest -q", True), ("cargo test", True), ("npm run test", True),
                          ("python3 -m unittest discover", True), ("ls /nope", False),
                          ("cat latest.log", False), ("grep contest x", False)):
            with self.subTest(cmd=cmd):
                body = cp.notify_body(dict(base, tool_input={"command": cmd}))
                self.assertEqual(body is not None, want)
        self.assertIsNone(cp.notify_body(dict(base, tool_input={"command": "pytest"}, is_interrupt=True)))
        self.assertIsNone(cp.notify_body(dict(base, tool_name="Write", tool_input={"command": "pytest"})))

    def test_never_blocks_on_a_hung_host(self):
        s = Stub(notify_sleep=5.0)
        try:
            rc, out, dt = run_hook("notify", {"hook_event_name": "Stop", "session_id": SID}, s.url)
            self.assertEqual((rc, out), (0, ""))
            self.assertLess(dt, 2.0)
        finally:
            s.close()
        self.assertEqual(run_hook("notify", "garbage", self.s.url)[:2], (0, ""))


class Settings(unittest.TestCase):
    def test_example_settings(self):
        with open(os.path.join(PAGER_DIR, "settings.example.json")) as f:
            hooks = json.load(f)["hooks"]
        self.assertEqual(set(hooks), {"PreToolUse", "PermissionRequest", "Notification", "Stop",
                                      "PostToolUseFailure"})
        (pr,) = hooks["PermissionRequest"]
        self.assertEqual(pr["matcher"], "Bash")
        self.assertGreater(pr["hooks"][0]["timeout"], cp.PROMPT_TIMEOUT_S)
        self.assertGreater(cp.PROMPT_TIMEOUT_S, 120 + 10)
        (pre,) = hooks["PreToolUse"]
        self.assertNotIn("matcher", pre)  # every tool
        self.assertEqual(pre["hooks"][0]["onFailure"], "block")
        for event, entries in hooks.items():
            for h in entries[0]["hooks"]:
                script = h["command"].split()[-1]
                self.assertTrue(script.startswith("/ABSOLUTE/PATH/"), script)
                self.assertTrue(os.path.exists(os.path.join(PAGER_DIR, os.path.basename(script))))


if __name__ == "__main__":
    unittest.main()
