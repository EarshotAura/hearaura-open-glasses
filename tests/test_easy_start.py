"""hosts/up.py, hosts/agent-host/propose.py and hosts/agent-host/trust.py."""
import io
import json
import os
import re
import sys
import tempfile
import threading
import unittest
from contextlib import redirect_stderr, redirect_stdout
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "hosts"))
sys.path.insert(0, os.path.join(ROOT, "hosts", "agent-host"))
sys.path.insert(0, os.path.join(ROOT, "hosts", "python"))

import propose  # noqa: E402
import trust  # noqa: E402
import up  # noqa: E402

POSES = {"home": {"tcp_xyz_m": [0.08, 0.0, 0.16], "label": "Home"},
         "ready": {"tcp_xyz_m": [0.16, 0.0, 0.14], "label": "Ready"}}


class Fake(ThreadingHTTPServer):
    """A loopback server that records requests and answers from a table."""

    daemon_threads = True

    def __init__(self, routes):
        self.routes, self.seen = routes, []
        fake = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _answer(self, method):
                n = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(n) if n else b""
                fake.seen.append((method, self.path, body))
                status, obj = fake.routes.get((method, self.path), (404, {"error": "nf"}))
                data = json.dumps(obj).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                self._answer("GET")

            def do_POST(self):
                self._answer("POST")

        super().__init__(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.server_address[1]}"
        threading.Thread(target=self.serve_forever, daemon=True).start()

    def close(self):
        self.shutdown()
        self.server_close()


def run(fn, argv):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = fn(argv)
    return code, out.getvalue(), err.getvalue()


class Propose(unittest.TestCase):
    def setUp(self):
        self.gate = Fake({("GET", "/v1/bob/status"): (200, {"named_poses": POSES}),
                          ("GET", "/v1/console/state"): (200, {"envelope": {
                              "workspace": {"min": [-0.2, -0.3, -0.3], "max": [0.3, 0.3, 0.25]},
                              "allowed_tools": ["arm.reach", "host.package.install"]}})})
        self.ah = Fake({("POST", "/robot/plan"): (200, {"status": "executed", "reason": "succeeded"})})
        self.addCleanup(self.gate.close)
        self.addCleanup(self.ah.close)
        self.common = ["--gate", self.gate.url, "--agent-host", self.ah.url]

    def test_poses_become_a_plan_and_executed_exits_0(self):
        code, out, _ = run(propose.main, ["--poses", "home,ready,home", "--goal", "demo"] + self.common)
        self.assertEqual(code, 0, out)
        self.assertIn("executed", out)
        self.assertIn("Nothing moved on hardware", out)
        (_, path, body), = [s for s in self.ah.seen if s[0] == "POST"]
        plan = json.loads(body)
        self.assertEqual(path, "/robot/plan")
        self.assertEqual([s["name"] for s in plan["steps"]], ["home", "ready", "home"])
        self.assertEqual(plan["steps"][1]["target_xyz_m"], [0.16, 0.0, 0.14])

    def test_the_gate_only_ever_gets_gets(self):
        run(propose.main, ["--poses", "home"] + self.common)
        run(propose.main, ["--list-poses"] + self.common)
        self.assertTrue(self.gate.seen)
        self.assertEqual({m for m, _, _ in self.gate.seen}, {"GET"})

    def test_denied_exits_1(self):
        self.ah.routes[("POST", "/robot/plan")] = (200, {"status": "not_approved", "reason": "denied"})
        code, out, _ = run(propose.main, ["--poses", "home"] + self.common)
        self.assertEqual(code, 1)
        self.assertIn("Not approved", out)

    def test_host_and_estop_tools_are_refused_before_sending(self):
        for tool in ("host.package.install", "arm.estop.clear", "host.service.restart"):
            with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
                json.dump({"goal": "x", "steps": [{"name": "a", "tool": tool,
                                                    "target_xyz_m": [0.1, 0.0, 0.1]}]}, f)
            self.addCleanup(os.unlink, f.name)
            code, _, err = run(propose.main, ["--file", f.name] + self.common)
            self.assertEqual(code, 2, tool)
            self.assertIn("not allowed", err)
        self.assertEqual([s for s in self.ah.seen if s[0] == "POST"], [])

    def test_unknown_pose_and_extra_fields_refused(self):
        with self.assertRaises(SystemExit):
            run(propose.main, ["--poses", "home,kitchen"] + self.common)
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
            json.dump({"goal": "x", "live": True, "steps": [{"name": "a", "tool": "arm.reach",
                                                             "target_xyz_m": [0.1, 0, 0.1]}]}, f)
        self.addCleanup(os.unlink, f.name)
        code, _, err = run(propose.main, ["--file", f.name] + self.common)
        self.assertEqual(code, 2)
        self.assertIn("never sends", err)

    def test_without_robot_flag_says_so(self):
        self.ah.routes.pop(("POST", "/robot/plan"))
        code, _, err = run(propose.main, ["--poses", "home"] + self.common)
        self.assertEqual(code, 2)
        self.assertIn("without --robot", err)

    def test_check_sends_nothing(self):
        code, out, _ = run(propose.main, ["--poses", "home", "--check"] + self.common)
        self.assertEqual(code, 0)
        self.assertIn('"goal"', out)
        self.assertEqual(self.ah.seen, [])


def ladder(level=0, have=0, need=1, ready=False):
    return {"active": {"level": level, "label": f"L{level}", "clean_runs_at_level": have,
                       "runs_needed_to_graduate": need, "ready_for_promotion": ready,
                       "total_verified_runs": 5, "demotions": 1}}


HEALTH = {"mode": "sim", "version": "0.7.3", "estop_latched": False, "watchdog": {"reachable": False}}
STATUS = {"embodiment": "bob", "trust_level": 0, "trust_level_name": "L0_OBSERVE", "hold_latched": False}


class Trust(unittest.TestCase):
    def text(self, **kw):
        return "\n".join(trust.report(kw.get("health", HEALTH), kw.get("status", STATUS),
                                      kw.get("ladder", ladder()), kw.get("runs")))

    def test_l0_says_earn_runs_estop_and_console(self):
        t = self.text(runs=(2, 1))
        self.assertIn("0/1 clean runs", t)
        self.assertIn("Earn 1 more clean run at L0", t)
        self.assertIn("Log Clean Run", t)
        self.assertIn("hardwired E-stop", t)
        self.assertIn("Promote +1", t)
        self.assertIn("does not switch the gate to live", t)
        self.assertIn("2 robot plans approved, 1 not approved", t)
        self.assertIn("0 PL/SIL", t)

    def test_ready_skips_the_earn_step(self):
        t = self.text(ladder=ladder(0, 1, 1, True))
        self.assertNotIn("Earn", t)
        self.assertIn("Promote +1", t)

    def test_l2_needs_watchdog_and_frozen_skill(self):
        t = self.text(ladder=ladder(2, 5, 5, True), status=dict(STATUS, trust_level=2))
        self.assertIn("watchdog", t)
        self.assertIn("skills/*.yaml", t)

    def test_hold_latched_stops_everything_else(self):
        t = self.text(health=dict(HEALTH, estop_latched=True))
        self.assertIn("HOLD is latched", t)
        self.assertNotIn("Promote", t)

    def test_decision_log_counts_only_robot_prompts(self):
        with tempfile.NamedTemporaryFile("w", delete=False) as f:
            for d in ({"robot": True, "decision": "allow"}, {"robot": True, "decision": "deny"},
                      {"robot": False, "decision": "allow"}):
                f.write(json.dumps(d) + "\n")
            f.write("not json\n")
        self.addCleanup(os.unlink, f.name)
        self.assertEqual(trust.glasses_runs(f.name), (1, 1))
        self.assertIsNone(trust.glasses_runs(f.name + ".missing"))


class Up(unittest.TestCase):
    def test_install_command_writes_arm_with_repo_path(self):
        with tempfile.TemporaryDirectory() as d:
            code, out, _ = run(up.main, ["install-command", d])
            self.assertEqual(code, 0)
            text = open(os.path.join(d, ".claude", "commands", "arm.md")).read()
            self.assertIn(os.path.join(up.ROOT, "hosts", "agent-host", "propose.py"), text)
            self.assertNotIn("{{OG_ROOT}}", text)

    def test_g2_without_key_file_stops_early(self):
        with tempfile.TemporaryDirectory() as d:
            old = up.STATE
            up.STATE = d
            self.addCleanup(setattr, up, "STATE", old)
            if up.port_busy(up.AGENT_HOST[1]) or up.port_busy(up.G2_PORT):
                self.skipTest("agent-host or the G2 port is in use on this machine")
            code, out, _ = run(up.main, ["--gate", "http://127.0.0.1:9", "g2", "--gateway-key-file",
                                         os.path.join(d, "missing.key")])
            self.assertEqual(code, 1)
            self.assertIn("no gateway key", out)

    def test_refuses_when_agent_host_is_already_running(self):
        busy = up.port_busy(up.AGENT_HOST[1])
        if not busy:
            self.skipTest("nothing on :8773 here")
        code, out, _ = run(up.main, ["sim"])
        self.assertEqual(code, 1)
        self.assertIn("already running", out)


class Source(unittest.TestCase):
    """The new tools read the gate with GET only and never touch the gate's controls."""

    FORBIDDEN = re.compile(
        r"graft[-_ ]?clear|clear[-_ ]?token|confirm_hardware_estop|hardware_estop_verified|"
        r"physical_estop|/v1/(arm|promote|release|estop|trust|hold|plan|bob/live)|record-run",
        re.IGNORECASE)

    def test_no_gate_controls(self):
        for rel in ("hosts/up.py", "hosts/agent-host/propose.py", "hosts/agent-host/trust.py"):
            text = open(os.path.join(ROOT, rel), encoding="utf-8").read()
            with self.subTest(rel):
                self.assertEqual(self.FORBIDDEN.findall(text), [])
                posts = len(re.findall(r'"POST"', text))
                # propose.py posts once, to agent-host's /robot/plan; the others never post.
                self.assertEqual(posts, 1 if rel.endswith("propose.py") else 0)

    def test_the_grep_can_fail(self):
        for sample in ('"/v1/trust/promote"', '"/v1/hold"', '{"confirm_hardware_estop": true}', "record-run"):
            self.assertTrue(self.FORBIDDEN.search(sample), sample)


if __name__ == "__main__":
    unittest.main()
