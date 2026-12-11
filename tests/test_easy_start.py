"""hosts/up.py, hosts/agent-host/propose_motion.py and hosts/agent-host/trust.py."""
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

import propose_motion  # noqa: E402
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


HEALTH_OK = {"ok": True, "mode": "sim", "estop_latched": False, "version": "0.7.3",
             "watchdog": {"is_hardware_estop": False}}
STATUS_OK = {"named_poses": POSES, "active_pose": "home", "trust_level": 0, "trust_level_name": "L0_OBSERVE",
             "hardware_eligible": False, "hold_latched": False, "is_hardware_estop": False, "last_move": None}
DRY_OK = {"approved": True, "plan_hash": "ab" * 32, "checked_steps": 3, "min_cbf_margin_m": 0.042, "failures": []}


class Propose(unittest.TestCase):
    def setUp(self):
        self.gate = Fake({("GET", "/v1/bob/status"): (200, STATUS_OK),
                          ("GET", "/v1/health"): (200, HEALTH_OK),
                          ("POST", "/v1/plan/dry-run"): (200, DRY_OK),
                          ("GET", "/v1/console/state"): (200, {"envelope": {
                              "workspace": {"min": [-0.2, -0.3, -0.3], "max": [0.3, 0.3, 0.25]}}})})
        self.ah = Fake({("POST", "/robot/plan"): (200, {
            "status": "executed", "reason": "succeeded", "plan_hash": "ab" * 32, "dry_run": DRY_OK,
            "prompt": {"decision": "allow", "gesture": "double_tap"}, "mode_after": "sim",
            "execute": {"succeeded": True, "completed_steps": 3, "total_steps": 3}})})
        self.addCleanup(self.gate.close)
        self.addCleanup(self.ah.close)
        self.common = ["--gate", self.gate.url, "--agent-host", self.ah.url]

    def posts(self, fake):
        return [s for s in fake.seen if s[0] == "POST"]

    def test_pose_waypoints_report_in_plugin_words(self):
        code, out, _ = run(propose_motion.main, ["--pose", "home,ready,home", "--goal", "demo"] + self.common)
        self.assertEqual(code, 0, out)
        self.assertIn("Pre-flight ALLOW · clearance 42 mm · planHash abababab · 3 steps", out)
        self.assertIn("Glasses APPROVED (double_tap)", out)
        self.assertIn("executed in SIM: 3/3 steps, nothing moved on hardware", out)
        (_, path, body), = self.posts(self.ah)
        plan = json.loads(body)
        self.assertEqual([s["name"] for s in plan["steps"]], ["home", "ready", "home"])
        self.assertEqual(self.posts(self.gate), [])  # the plan goes through agent-host only

    def test_relative_m_nudges_from_the_active_pose(self):
        code, out, _ = run(propose_motion.main, ["--relative-m", "0,0,0.02", "--check"] + self.common)
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out)["steps"][0]["target_xyz_m"], [0.08, 0.0, 0.18])

    def test_preflight_is_a_dry_run_only(self):
        code, out, _ = run(propose_motion.main, ["--pose", "ready", "--preflight"] + self.common)
        self.assertEqual(code, 0, out)
        self.assertIn("Pre-flight ALLOW", out)
        self.assertIn("Zero actuation", out)
        self.assertEqual([p for _, p, _ in self.posts(self.gate)], ["/v1/plan/dry-run"])
        self.assertEqual(self.ah.seen, [])

    def test_preflight_deny_says_stop_and_revise(self):
        self.gate.routes[("POST", "/v1/plan/dry-run")] = (200, dict(
            DRY_OK, approved=False, min_cbf_margin_m=-0.16, failures=["step[0] violates workspace bounds"]))
        code, out, _ = run(propose_motion.main, ["--target-m", "0.5,0,0.1", "--preflight"] + self.common)
        self.assertEqual(code, 1)
        self.assertIn("Pre-flight DENY · clearance -160 mm", out)
        self.assertIn("DENY: step[0] violates workspace bounds", out)
        self.assertIn("stop and revise", out)

    def test_preflight_refuses_a_gate_above_l0(self):
        self.gate.routes[("GET", "/v1/bob/status")] = (200, dict(STATUS_OK, trust_level=1))
        code, out, _ = run(propose_motion.main, ["--pose", "ready", "--preflight"] + self.common)
        self.assertEqual(code, 1)
        self.assertIn("Pre-flight not run", out)
        self.assertEqual(self.posts(self.gate), [])

    def test_glasses_deny_and_gate_deny_read_differently(self):
        self.ah.routes[("POST", "/robot/plan")] = (200, {"status": "denied", "reason": "denied", "dry_run": DRY_OK,
                                                         "prompt": {"decision": "deny", "reason": "ttl"}})
        code, out, _ = run(propose_motion.main, ["--pose", "home"] + self.common)
        self.assertEqual(code, 1)
        self.assertIn("Glasses DENIED (timed out on the glasses)", out)
        self.ah.routes[("POST", "/robot/plan")] = (200, {"status": "not_approved", "reason": "bounds",
                                                         "dry_run": dict(DRY_OK, approved=False)})
        code, out, _ = run(propose_motion.main, ["--pose", "home"] + self.common)
        self.assertEqual(code, 1)
        self.assertIn("pre-flight DENY: stop and revise", out)

    def test_host_and_estop_tools_are_refused_before_sending(self):
        for tool in ("host.package.install", "arm.estop.clear", "host.service.restart"):
            with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
                json.dump([{"name": "a", "tool": tool, "target_xyz_m": [0.1, 0.0, 0.1]}], f)
            self.addCleanup(os.unlink, f.name)
            code, _, err = run(propose_motion.main, ["--steps", f.name] + self.common)
            self.assertEqual(code, 2, tool)
            self.assertIn("not allowed", err)
        self.assertEqual(self.posts(self.ah), [])

    def test_unknown_pose_and_extra_fields_refused(self):
        code, _, err = run(propose_motion.main, ["--pose", "home,kitchen"] + self.common)
        self.assertEqual(code, 2)
        self.assertIn("unknown pose", err)
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
            json.dump({"goal": "x", "live": True, "steps": [{"name": "a", "tool": "arm.reach",
                                                             "target_xyz_m": [0.1, 0, 0.1]}]}, f)
        self.addCleanup(os.unlink, f.name)
        code, _, err = run(propose_motion.main, ["--steps", f.name] + self.common)
        self.assertEqual(code, 2)
        self.assertIn("never sends", err)

    def test_without_robot_flag_says_so(self):
        self.ah.routes.pop(("POST", "/robot/plan"))
        code, _, err = run(propose_motion.main, ["--pose", "home"] + self.common)
        self.assertEqual(code, 2)
        self.assertIn("without --robot", err)

    def test_cell_status_reads_only(self):
        code, out, _ = run(propose_motion.main, ["--cell-status"] + self.common)
        self.assertEqual(code, 0)
        self.assertIn("trust L0_OBSERVE · active pose home", out)
        self.assertEqual(self.posts(self.gate), [])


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
    def test_install_writes_claude_and_gemini_commands(self):
        import tomllib
        with tempfile.TemporaryDirectory() as d:
            code, out, _ = run(up.main, ["install-command", d])
            self.assertEqual(code, 0)
            for name in ("operate", "preflight", "diagnose"):
                md = open(os.path.join(d, ".claude", "commands", f"glasses-{name}.md")).read()
                self.assertNotIn("{{OG_ROOT}}", md)
                self.assertIn("$ARGUMENTS", md)
                with open(os.path.join(d, ".gemini", "commands", "glasses", f"{name}.toml"), "rb") as f:
                    t = tomllib.load(f)
                self.assertIn("{{args}}", t["prompt"])
                self.assertNotIn("$ARGUMENTS", t["prompt"])
                self.assertTrue(t["description"])
            op = open(os.path.join(d, ".claude", "commands", "glasses-operate.md")).read()
            self.assertIn(os.path.join(up.ROOT, "hosts", "agent-host", "propose_motion.py"), op)
            for phrase in ("0 PL/SIL", "ISO 13850", "--preflight", "DENY"):
                self.assertIn(phrase, op)

    def test_duck_flag_is_practice_only_and_never_with_robot(self):
        for mode in ("sim", "g2"):
            args = up.build_parser().parse_args([mode, "--duck"])
            argv = up.agent_host_argv(args, 8765, "d.jsonl", robot=True)
            with self.subTest(mode):
                self.assertIn("--duck", argv)
                self.assertNotIn("--robot", argv)
                self.assertFalse([a for a in argv if a.startswith("--duck-")])
        args = up.build_parser().parse_args(["sim"])
        self.assertFalse(args.duck)
        argv = up.agent_host_argv(args, 8765, "d.jsonl", robot=True)
        self.assertNotIn("--duck", argv)
        self.assertIn("--robot", argv)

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
        for rel in ("hosts/up.py", "hosts/agent-host/propose_motion.py", "hosts/agent-host/trust.py"):
            text = open(os.path.join(ROOT, rel), encoding="utf-8").read()
            with self.subTest(rel):
                self.assertEqual(self.FORBIDDEN.findall(text), [])
                posts = len(re.findall(r'"POST"', text))
                # propose_motion.py posts once, to agent-host's /robot/plan (its dry-run goes
                # through robot.py's allowlisted GateClient); the others never post.
                self.assertEqual(posts, 1 if rel.endswith("propose_motion.py") else 0)

    def test_the_grep_can_fail(self):
        for sample in ('"/v1/trust/promote"', '"/v1/hold"', '{"confirm_hardware_estop": true}', "record-run"):
            self.assertTrue(self.FORBIDDEN.search(sample), sample)


if __name__ == "__main__":
    unittest.main()
