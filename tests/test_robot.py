"""robot.py, the agent-host robot plugin (W6), against a STUB gate only.

Every test here talks to StubGate, a loopback HTTP server on a free port
that mimics the robot-gate routes robot.py may use. No test reaches the
real gate on 127.0.0.1:8785, the bridge or BLE hardware. Every test also
checks, on the way out, that the stub never saw a route outside the
allowlist, an auth or token header, or a body field outside the plan schema.

The core rules run on test_agent_host's fake-clock Rig; robot.py's proposal
runs on a worker thread while the test plays the wearer.

Run: python3 -m unittest discover -s tests -p 'test_*.py'
"""
import hashlib
import http.client
import uuid
import json
import os
import re
import socket
import sys
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "..", "hosts", "agent-host"))
sys.path.insert(0, os.path.join(HERE, "..", "hosts", "python"))
import agent_host  # noqa: E402
import robot  # noqa: E402
from test_agent_host import KINDS_05, Rig  # noqa: E402

AGENT_HOST_DIR = os.path.join(HERE, "..", "hosts", "agent-host")
ALLOWED = {("GET", "/v1/health"), ("GET", "/v1/bob/status"), ("POST", "/v1/plan/dry-run"),
           ("POST", "/v1/plan/execute"), ("POST", "/v1/hold"), ("GET", "/v1/pending"),
           ("GET", "/v1/autonomy/full-auto"), ("GET", "/v1/audit/receipts")}
RECEIPTS_QUERY = "?event_prefix=hitl.&limit=50"
PLAN_FIELDS = {"goal", "steps", "name", "tool", "target_xyz_m", "force_n", "velocity_mps",
               "postcondition", "max_retries", "gripper_width_mm", "min_load_ratio",
               "tcp_tolerance_mm", "max_contact_force_n", "camera_object_detected"}
POSTS = {"/v1/plan/dry-run", "/v1/plan/execute", "/v1/hold"}


def good_health():
    return {"ok": True, "mode": "sim", "estop_latched": False, "version": "0.7.3",
            "watchdog": {"is_hardware_estop": False, "configured": False}}


def good_status():
    return {"trust_level": 0, "trust_level_name": "L0_OBSERVE", "hardware_eligible": False,
            "hold_latched": False, "is_hardware_estop": False,
            "last_move": {"executed_on_hardware": False}}


def plan():
    return {"goal": "tap_block", "steps": [
        {"name": "above", "tool": "arm.move_bounded", "target_xyz_m": [0.20, 0.0, 0.15]},
        {"name": "down", "target_xyz_m": [0.20, 0.0, 0.10], "velocity_mps": 0.05,
         "postcondition": {"tcp_tolerance_mm": 5}},
    ]}


def keys(obj):
    if isinstance(obj, dict):
        for k, v in obj.items():
            yield k
            yield from keys(v)
    elif isinstance(obj, list):
        for v in obj:
            yield from keys(v)


class StubGate:
    """Loopback stand-in for robot-gate: records every request it sees.

    dry-run approves by default and keeps an approved map keyed by the hash of
    the canonical body, like the real gate; execute refuses any plan whose
    hash is not in that map, or any step once a HOLD is latched.
    """

    def __init__(self, out=None):
        self.out = out
        self.health = good_health()
        self.status = good_status()
        self.dry_approved = True
        self.dry_failures = []
        self.execute_reply = None  # dict to merge into the execute reply
        self.execute_gate = None  # threading.Event the execute handler waits on
        self.hold_reply_latched = True
        self.reply_401 = set()
        self.approved = set()
        self.hold_latched = False
        self.requests = []
        self.lock = threading.Lock()
        # robot-gate with AUTHORIZE support (the 2FA build): dry-run holds a PENDING_AUTH.
        self.pending_auth = False
        self.wall_ms = 1765400000000
        self.pending = None  # the PENDING_AUTH GET /v1/pending reports
        self.receipts = []  # GET /v1/audit/receipts rows
        self.full_auto = {"full_auto_on": False, "offered": False, "offer_blockers": [
            "the cell is at L0_OBSERVE; full auto is offered only from L2_SUPERVISED_CHAIN"]}
        stub = self

        class H(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *a):
                pass

            def _reply(self, status, obj):
                data = json.dumps(obj).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                stub._record(self, b"")
                stub._serve(self, "GET", None)

            def do_POST(self):
                n = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(n)
                stub._record(self, raw)
                stub._serve(self, "POST", raw)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.server.daemon_threads = True
        self.url = "http://127.0.0.1:%d" % self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        if self.execute_gate is not None:
            self.execute_gate.set()
        self.server.shutdown()
        self.server.server_close()

    def _record(self, h, raw):
        with self.lock:
            self.requests.append({
                "method": h.command, "path": h.path, "body": raw,
                "headers": {k.lower(): v for k, v in h.headers.items()},
                "frames_before": len(self.out.frames) if self.out is not None else None,
            })

    @staticmethod
    def hash_of(raw):
        canon = json.dumps(json.loads(raw), sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(canon.encode()).hexdigest()

    def _serve(self, h, method, raw):
        path, _, query = h.path.partition("?")
        if path in self.reply_401:
            h._reply(401, {"detail": "token required"})
            return
        if (method, path) == ("GET", "/v1/health"):
            h._reply(200, self.health)
        elif (method, path) == ("GET", "/v1/bob/status"):
            h._reply(200, dict(self.status, hold_latched=self.hold_latched or self.status["hold_latched"]))
        elif (method, path) == ("POST", "/v1/plan/dry-run"):
            body = json.loads(raw)
            ph = self.hash_of(raw)
            if self.dry_approved:
                self.approved.add(ph)
            rep = {"approved": self.dry_approved, "plan_hash": ph, "embodiment": "so-arm101",
                   "checked_steps": len(body["steps"]), "swept_samples_checked": 40,
                   "failures": list(self.dry_failures), "min_cbf_margin_m": 0.042,
                   "mujoco_status": "not_configured", "ts_utc": "2026-12-10T00:00:00Z"}
            if self.pending_auth and self.dry_approved:
                tier = self.status.get("trust_level_name")
                pa = {"message_type": 10, "message_id": str(uuid.uuid4()), "model_id": "gemma-pi-lan",
                      "expires_at_ms": self.wall_ms + 30000, "requires_auth_from_role": 3,
                      "original_command": {"action": "plan.execute", "parameters": {
                          "tool_args": {"plan_hash": ph, "trust_tier": tier},
                          "verdict": "ALLOW", "min_cbf_margin_m": 0.042, "trust_tier": tier}}}
                self.pending = pa
                rep.update(pending_auth=pa, tool_name="plan.execute", model_id="gemma-pi-lan",
                           expires_at_ms=pa["expires_at_ms"], plan_kind="intent",
                           canonical_plan_bytes="")
            h._reply(200, rep)
        elif (method, path) == ("POST", "/v1/plan/execute"):
            if self.execute_gate is not None:
                self.execute_gate.wait(10)
            body = json.loads(raw)
            ph = self.hash_of(raw)
            n = len(body["steps"])
            if ph not in self.approved:
                rep = {"succeeded": False, "plan_hash": ph, "goal": body["goal"], "completed_steps": 0,
                       "total_steps": n, "step_records": [],
                       "error": "plan was not dry-run approved or changed after dry-run",
                       "recovery_hint": ""}
            elif self.hold_latched:
                rep = {"succeeded": False, "plan_hash": ph, "goal": body["goal"], "completed_steps": 0,
                       "total_steps": n, "step_records": [{"step_name": "above", "attempts": 1,
                                                           "decision": "DENY",
                                                           "postcondition_passed": False,
                                                           "postcondition_code": "GATE_DENIED"}],
                       "error": None, "recovery_hint": ""}
            else:
                rep = {"succeeded": True, "plan_hash": ph, "goal": body["goal"], "completed_steps": n,
                       "total_steps": n, "step_records": [], "error": None, "recovery_hint": ""}
            rep.update(self.execute_reply or {})
            h._reply(200, rep)
        elif (method, path) == ("GET", "/v1/pending"):
            h._reply(200, {"pending": None if self.pending is None else {"pending_auth": self.pending}})
        elif (method, path) == ("GET", "/v1/audit/receipts"):
            h._reply(200, {"schema": "graft-audit-receipts/0.1", "receipts": list(self.receipts)})
        elif (method, path) == ("GET", "/v1/autonomy/full-auto"):
            h._reply(200, self.full_auto)
        elif (method, path) == ("POST", "/v1/hold"):
            self.hold_latched = self.hold_latched or self.hold_reply_latched
            if self.full_auto.get("full_auto_on"):
                # The real gate ends the lease on any HOLD (full_auto.on_hold).
                self.full_auto = {"full_auto_on": False, "offered": False, "offer_blockers": ["hold"],
                                  "last_end": {"code": "SOFTWARE_HOLD", "reason": "HOLD: glasses"}}
            h._reply(200, {"hold_latched": self.hold_reply_latched, "is_hardware_estop": False,
                           "latch_kind": "software_boundary_latch", "mode": "sim"})
        else:
            h._reply(404, {"detail": "not found"})

    # ----- what the tests read -----

    def calls(self):
        with self.lock:
            return [(r["method"], r["path"].partition("?")[0]) for r in self.requests]

    def bodies(self, path):
        with self.lock:
            return [r["body"] for r in self.requests if r["path"].partition("?")[0] == path]

    def posts(self):
        return [c for c in self.calls() if c[0] == "POST"]

    def assert_clean(self, tc):
        with self.lock:
            reqs = list(self.requests)
        for r in reqs:
            path, _, query = r["path"].partition("?")
            tc.assertIn((r["method"], path), ALLOWED, "a route outside the allowlist was sent")
            tc.assertEqual(query, RECEIPTS_QUERY[1:] if path == "/v1/audit/receipts" else "")
            hdr = r["headers"]
            for bad in ("authorization", "x-graft-clear-token", "cookie", "origin"):
                tc.assertNotIn(bad, hdr)
            tc.assertFalse(any("token" in k or "clear" in k for k in hdr), hdr)
            if r["method"] == "POST":
                tc.assertEqual(hdr.get("content-type"), "application/json")
                body = json.loads(r["body"])
                allowed = {"reason"} if r["path"] == "/v1/hold" else PLAN_FIELDS
                tc.assertLessEqual(set(keys(body)), allowed, "a body field outside the schema was sent")
            else:
                tc.assertEqual(r["body"], b"")


class Base(unittest.TestCase):
    """A live Rig, a stub gate and the plugin attached as the hold sink."""

    kinds = KINDS_05
    live = True

    def setUp(self):
        self.r = Rig(kinds=self.kinds, live=self.live)
        self.stub = StubGate(self.r.out)
        self.client = robot.GateClient(self.stub.url)
        # The card waits at most 5 s of real time, so a bug that reaches the
        # card fails the test instead of hanging it.
        self.plugin = robot.RobotPlugin(self.r.host, self.client, wall_clock=lambda: 1765400000.0,
                                        max_wait_s=5.0).attach()
        self.seq = 100
        self.worker = None
        self.outcome = None

    def tearDown(self):
        if self.worker is not None:
            if self.stub.execute_gate is not None:
                self.stub.execute_gate.set()
            v = self.r.host.visible
            if v is not None:
                self.r.host.cancel(v)
            self.worker.join(10)
        self.stub.close()
        self.stub.assert_clean(self)

    def start(self, p=None):
        p = plan() if p is None else p

        def run():
            self.outcome = self.plugin.propose(p)

        self.worker = threading.Thread(target=run, daemon=True)
        self.worker.start()
        return p

    def until(self, pred, timeout=5.0):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if pred():
                return
            time.sleep(0.01)
        raise AssertionError("condition not reached")

    def card(self):
        self.until(lambda: self.r.host.visible is not None and self.r.host.visible.req["robot"])
        return self.r.host.visible

    def ev(self, label, kind=2):
        self.seq += 1
        self.r.event(label.replace("{seq}", str(self.seq)), kind=kind)

    def approve(self, v):
        self.r.idle(1.2)
        self.ev(f"APPROVE {v.prompt_id} {{seq}} nod", kind=3)
        self.ev(f"APPROVE {v.prompt_id} {{seq}} tap")

    def finish(self):
        self.worker.join(10)
        self.assertFalse(self.worker.is_alive())
        return self.outcome

    def drawn(self, kind=None):
        return self.r.out.texts(kind)


class Precheck(Base):
    def test_good_gate_passes(self):
        self.assertIsNone(robot.check_gate(good_health(), good_status()))

    def test_latched_or_not_ok_gate_stops_before_any_post(self):
        bad = {
            "not ok": ("health", "ok", False),
            "estop latched": ("health", "estop_latched", True),
            "no estop field": ("health", "estop_latched", None),
            "hold latched": ("status", "hold_latched", True),
        }
        for name, (which, k, v) in bad.items():
            with self.subTest(name):
                self.stub.health, self.stub.status = good_health(), good_status()
                getattr(self.stub, which)[k] = v
                if v is None:
                    del getattr(self.stub, which)[k]
                before = len(self.stub.requests)
                out = self.plugin.propose(plan())
                self.assertEqual(out["status"], "aborted", out)
                calls = self.stub.calls()[before:]
                self.assertEqual(calls, [("GET", "/v1/health"), ("GET", "/v1/bob/status")])
                self.assertEqual(self.r.host.robot_state, "idle")
                self.assertTrue(any(t.startswith("SIM GATE CHECK FAIL") for t in self.drawn(5)))
        self.assertEqual(self.stub.posts(), [])

    def test_any_gate_but_sim_l0_goes_to_the_phone_and_never_executes(self):
        """Not SIM at L0: only a dry run (nothing moves). An older gate with no
        PENDING_AUTH gets no card at all, and execute is never posted."""
        bad = {
            "mode armed": ("health", "mode", "armed"),
            "mode live": ("health", "mode", "live"),
            "hw estop watchdog": ("health", "watchdog", {"is_hardware_estop": True}),
            "trust L1": ("status", "trust_level", 1),
            "trust L3": ("status", "trust_level", 3),
            "trust true": ("status", "trust_level", True),
            "trust name": ("status", "trust_level_name", "L1_ATOMIC"),
            "hardware eligible": ("status", "hardware_eligible", True),
            "hw estop": ("status", "is_hardware_estop", True),
            "last move on hw": ("status", "last_move", {"executed_on_hardware": True}),
            "bob live": ("status", "live", True),
            "estop present": ("status", "hardware_estop_present", True),
            "health live": ("health", "live", True),
        }
        for name, (which, k, v) in bad.items():
            with self.subTest(name):
                self.stub.health, self.stub.status = good_health(), good_status()
                getattr(self.stub, which)[k] = v
                before = len(self.stub.requests)
                out = self.plugin.propose(plan())
                self.assertEqual((out["status"], out["reason"]), ("aborted", "no_pending_auth"), out)
                calls = self.stub.calls()[before:]
                self.assertEqual(calls, [("GET", "/v1/health"), ("GET", "/v1/bob/status"),
                                         ("POST", "/v1/plan/dry-run")])
                self.assertEqual(self.r.host.robot_state, "idle")
                self.assertEqual(self.r.host.live_hold, set())
                self.assertIn("PHONE APPROVAL N/A | gate has no AUTHORIZE", self.drawn(5))
        self.assertNotIn(("POST", "/v1/plan/execute"), self.stub.calls())

    def test_glasses_not_live_makes_no_gate_call(self):
        self.r.host.on_link("down")
        out = self.plugin.propose(plan())
        self.assertEqual(out, {"status": "aborted", "reason": "not_live"})
        self.assertEqual(self.stub.calls(), [])

    def test_unreachable_gate_aborts(self):
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
        s.close()
        plugin = robot.RobotPlugin(self.r.host, robot.GateClient(f"http://127.0.0.1:{port}"))
        out = plugin.propose(plan())
        self.assertEqual(out, {"status": "aborted", "reason": "unreachable"})

    def test_401_stops_and_never_looks_for_a_token(self):
        self.stub.reply_401.add("/v1/plan/dry-run")
        out = self.plugin.propose(plan())
        self.assertEqual(out, {"status": "error", "reason": "unauthorized"})
        self.assertEqual(self.stub.posts(), [("POST", "/v1/plan/dry-run")], "one try, no retry")

    def test_gate_record_for_state(self):
        self.stub.status["trust_level"] = 2
        self.plugin.propose(plan())
        g = self.r.host.state()["gate"]
        self.assertEqual(g, {"mode": "sim", "trust_level": 2, "estop_latched": False,
                             "checked_ms": 1765400000000})


class Flow(Base):
    def test_approved_move_runs_dry_run_then_execute_with_the_same_bytes(self):
        self.start()
        v = self.card()
        self.assertEqual(self.r.host.robot_state, "card_shown")
        h8 = v.req["plan_hash"][:8]
        self.assertIn(f"SIM MOVE? {h8}\nok:true m:0.042\nsteps 2\nSIM no hardware", self.drawn(6))
        self.assertEqual(self.stub.posts(), [("POST", "/v1/plan/dry-run")], "nothing moves before approval")
        self.approve(v)
        out = self.finish()
        self.assertEqual(out["status"], "executed", out)
        self.assertEqual(out["mode_after"], "sim")
        self.assertEqual(self.stub.calls(), [
            ("GET", "/v1/health"), ("GET", "/v1/bob/status"), ("POST", "/v1/plan/dry-run"),
            ("GET", "/v1/health"), ("GET", "/v1/bob/status"), ("POST", "/v1/plan/execute"),
            ("GET", "/v1/health"),
        ])
        dry, = self.stub.bodies("/v1/plan/dry-run")
        ex, = self.stub.bodies("/v1/plan/execute")
        self.assertEqual(dry, ex)
        self.assertEqual(out["execute"]["plan_hash"], v.req["plan_hash"])
        self.assertTrue(any(t.startswith(f"SIM DONE {h8}\n2/2 steps") for t in self.drawn(6)))
        self.assertEqual(self.r.host.robot_state, "idle")

    def test_kind8_card_layout(self):
        self.r.host.on_about({"kinds": KINDS_05 + [8]})
        self.start()
        v = self.card()
        self.assertEqual(v.mode, "kind8")
        h8 = v.req["plan_hash"][:8]
        self.assertIn(f"SIM MOVE? {h8}\nok:true m:0.042\nsteps 2\nSIM no hardware", self.drawn(8))

    def test_wearer_deny_moves_nothing(self):
        self.start()
        v = self.card()
        self.ev(f"DENY {v.prompt_id} {{seq}} tap")
        out = self.finish()
        self.assertEqual(out["status"], "denied")
        self.assertNotIn(("POST", "/v1/plan/execute"), self.stub.calls())

    def test_ttl_moves_nothing(self):
        self.start()
        self.card()
        self.r.idle(31.0)
        out = self.finish()
        self.assertEqual((out["status"], out["reason"]), ("denied", "ttl"))
        self.assertNotIn(("POST", "/v1/plan/execute"), self.stub.calls())

    def test_gate_dry_run_deny_moves_nothing_even_if_the_wearer_nods(self):
        self.stub.dry_approved = False
        self.stub.dry_failures = ["swept path hits the table edge"]
        self.start()
        v = self.card()
        self.assertEqual(v.req["answers"], "deny_only")
        self.assertEqual(v.req["ttl_s"], 15)
        self.assertEqual(v.req["lines"], ["ok:false m:0.042", "swept path hits the~"])
        self.approve(v)
        self.r.nod()
        self.r.idle(15.0)
        out = self.finish()
        self.assertEqual(out["status"], "not_approved")
        self.assertEqual(out["prompt"]["decision"], "deny")
        self.assertEqual(self.stub.posts(), [("POST", "/v1/plan/dry-run")])

    def test_execute_step_deny_is_reported_once(self):
        self.stub.execute_reply = {"succeeded": False, "completed_steps": 0, "step_records": [
            {"step_name": "above", "attempts": 1, "decision": "DENY", "postcondition_passed": False,
             "postcondition_code": "GATE_DENIED"}]}
        self.start()
        self.approve(self.card())
        out = self.finish()
        self.assertEqual(out["status"], "failed")
        self.assertEqual(self.stub.calls().count(("POST", "/v1/plan/execute")), 1, "never retried")
        self.assertTrue(any(t.startswith("SIM FAIL") and "gate DENY" in t for t in self.drawn(6)))

    def test_gate_change_while_card_is_up_stops_before_execute(self):
        self.start()
        v = self.card()
        self.stub.status["trust_level"] = 1
        self.stub.status["trust_level_name"] = "L1_ATOMIC"
        self.approve(v)
        out = self.finish()
        self.assertEqual(out["status"], "aborted")
        self.assertNotIn(("POST", "/v1/plan/execute"), self.stub.calls())

    def test_mode_change_after_execute_is_alerted(self):
        self.stub.execute_gate = threading.Event()
        self.start()
        self.approve(self.card())
        self.until(lambda: ("POST", "/v1/plan/execute") in self.stub.calls())
        self.stub.health["mode"] = "armed"
        self.stub.execute_gate.set()
        out = self.finish()
        self.assertEqual(out["mode_after"], "armed")
        self.assertIn("SIM GATE MODE CHANGED | mode armed", self.drawn(5))

    def test_one_proposal_at_a_time(self):
        self.start()
        self.card()
        self.assertEqual(self.plugin.propose(plan())["status"], "busy")
        self.assertEqual(self.stub.calls().count(("POST", "/v1/plan/dry-run")), 1)


class Binding(Base):
    """The approval binds to the plan the gate checked; an edited step never runs."""

    def test_caller_edit_after_approval_is_not_sent(self):
        p = self.start()
        v = self.card()
        p["steps"][1]["target_xyz_m"][2] += 0.01  # 1 cm, after the dry-run
        p["steps"].append({"target_xyz_m": [0.3, 0.3, 0.0]})
        self.approve(v)
        out = self.finish()
        self.assertEqual(out["status"], "executed")
        dry, = self.stub.bodies("/v1/plan/dry-run")
        ex, = self.stub.bodies("/v1/plan/execute")
        self.assertEqual(ex, dry)
        self.assertEqual(json.loads(ex)["steps"][1]["target_xyz_m"], [0.20, 0.0, 0.10])

    def test_gate_refusal_of_an_unapproved_plan_is_reported(self):
        self.start()
        v = self.card()
        self.stub.approved.clear()  # for example, the gate restarted
        self.approve(v)
        out = self.finish()
        self.assertEqual(out["status"], "failed")
        self.assertIn("plan was not dry-run", out["execute"]["error"])
        self.assertTrue(any(t.startswith("SIM FAIL") for t in self.drawn(6)))

    def test_reply_for_another_hash_is_a_mismatch(self):
        self.stub.execute_reply = {"plan_hash": "0" * 64}
        self.start()
        self.approve(self.card())
        out = self.finish()
        self.assertEqual((out["status"], out["reason"]), ("failed", "hash_mismatch"))
        self.assertTrue(any(t.startswith("SIM HASH MISMATCH") for t in self.drawn(5)))

    def test_edited_step_gets_a_new_hash_at_the_gate(self):
        a = robot.plan_body(plan())
        p = plan()
        p["steps"][1]["target_xyz_m"][2] += 0.01
        self.assertNotEqual(StubGate.hash_of(a), StubGate.hash_of(robot.plan_body(p)))
        self.assertEqual(a, robot.plan_body(plan()), "the same plan always gives the same bytes")


class Hold(Base):
    def _in_flight(self):
        self.stub.execute_gate = threading.Event()
        self.start()
        self.approve(self.card())
        self.until(lambda: self.r.host.state()["move_in_flight"])
        self.until(lambda: ("POST", "/v1/plan/execute") in self.stub.calls())

    def test_hold_request_goes_before_the_alert(self):
        self._in_flight()
        self.ev("HOLD 0 {seq} long")
        holds = [r for r in self.stub.requests if r["path"] == "/v1/hold"]
        self.assertEqual(len(holds), 1)
        self.assertEqual(json.loads(holds[0]["body"]), {"reason": "glasses_long_press"})
        before = holds[0]["frames_before"]
        alerts = [i for i, f in enumerate(self.r.out.frames) if f[0] == 5 and b"HOLD" in f]
        self.assertTrue(alerts and min(alerts) >= before, "HOLD goes out before any HOLD alert")
        self.assertEqual(self.drawn(5)[-2:], ["HOLD SENT", "HOLD CONFIRMED"])
        self.assertIn("SIM HOLD\nCONFIRMED BY GATE\nsoftware hold,\nnot an E-stop", self.drawn(6))
        self.stub.execute_gate.set()
        out = self.finish()
        self.assertEqual(out["status"], "failed")  # the latched gate refused the steps

    def test_double_shake_during_move(self):
        self._in_flight()
        self.r.double_shake()
        self.assertEqual([json.loads(b) for b in self.stub.bodies("/v1/hold")],
                         [{"reason": "glasses_double_shake"}])

    def test_unlatched_reply_is_not_confirmed(self):
        self.stub.hold_reply_latched = False
        self._in_flight()
        self.ev("HOLD 0 {seq} triple")
        self.assertEqual(len(self.stub.bodies("/v1/hold")), 1)
        self.assertNotIn("HOLD CONFIRMED", self.drawn(5))
        self.assertIn("SIM HOLD\nNOT CONFIRMED\ncheck the gate\nnot an E-stop", self.drawn(6))

    def test_hold_with_the_card_up_sends_nothing(self):
        self.start()
        self.card()
        self.ev("HOLD 0 {seq} long")
        self.r.double_shake()
        self.assertEqual(self.stub.bodies("/v1/hold"), [])
        # The robot card holds slot 5 in this Card-fallback rig, so the
        # notice is an Alert and the card that can still be approved stays.
        self.assertIn("SIM HOLD NO MOVE IN FLIGHT", self.drawn(5))
        self.assertEqual(self.drawn(6)[-1].splitlines()[-1], "SIM no hardware")

    def test_link_loss_during_move_sends_hold(self):
        self._in_flight()
        self.r.host.on_link("down")
        self.assertEqual([json.loads(b) for b in self.stub.bodies("/v1/hold")],
                         [{"reason": "glasses_link_lost"}])

    def test_hold_reason_allowlist(self):
        with self.assertRaises(robot.GateError):
            self.client.hold("operator says so")
        self.assertEqual(self.stub.calls(), [])


class Forbidden(Base):
    def test_client_refuses_every_other_route_before_any_socket(self):
        for method, path in [("POST", "/v1/arm"), ("POST", "/v1/arm/confirm"), ("POST", "/v1/promote"),
                             ("POST", "/v1/release"), ("POST", "/v1/estop/clear"),
                             ("POST", "/v1/trust/level"), ("POST", "/v1/bob/live"),
                             ("GET", "/v1/hold"), ("POST", "/v1/health"), ("GET", "/v1/plan/execute")]:
            with self.subTest(f"{method} {path}"):
                with self.assertRaises(robot.GateError) as cm:
                    self.client._request(method, path, b"{}" if method == "POST" else None)
                self.assertEqual(cm.exception.code, "route_refused")
        self.assertEqual(self.stub.calls(), [])

    def test_plan_fields_outside_the_schema_are_refused(self):
        bad = [
            dict(plan(), live_hardware=True),
            dict(plan(), confirm_hardware_estop=True),
            dict(plan(), execute_if_approved=True),
            dict(plan(), live=True),
            {"goal": "g", "steps": [{"target_xyz_m": [0, 0, 0], "live_hardware": True}]},
            {"goal": "g", "steps": [{"target_xyz_m": [0, 0, 0], "postcondition": {"live": True}}]},
            {"goal": "g", "steps": []},
            {"goal": "g", "steps": [{"target_xyz_m": [0, 0]}]},
            {"goal": "g", "steps": [{"target_xyz_m": [0, 0, float("nan")]}]},
            {"goal": "g", "steps": [{"target_xyz_m": [0, 0, 0], "tool": "../arm"}]},
            {"goal": "g", "steps": [{"target_xyz_m": [0, 0, 0], "velocity_mps": -1}]},
        ]
        for p in bad:
            with self.subTest(p):
                with self.assertRaises(robot.PlanError):
                    self.plugin.propose(p)
        self.assertEqual(self.stub.calls(), [])
        self.assertEqual(self.r.host.robot_state, "idle")

    def test_gate_url_is_loopback_only(self):
        self.assertEqual((robot.GateClient().host, robot.GateClient().port), ("127.0.0.1", 8785))
        for url in ("http://10.0.0.5:8785", "https://127.0.0.1:8785", "http://example.com:8785",
                    "http://127.0.0.1:8785/v1/arm"):
            with self.subTest(url), self.assertRaises(ValueError):
                robot.GateClient(url)


class Source(unittest.TestCase):
    """Grep tests: the source never reads the clear token or sends a forbidden route or flag."""

    FORBIDDEN = re.compile(
        r"graft[-_ ]?clear|clear[-_ ]?token|xdg_runtime|authorization|bearer|"
        r"live_hardware|confirm_hardware_estop|execute_if_approved|"
        r"/v1/(arm|promote|release|estop|trust|bob/live)|"
        r"os\.environ|getenv|\bopen\(|pathlib|expanduser",
        re.IGNORECASE)

    def sources(self):
        out = {}
        for name in ("robot.py", "agent_host.py"):
            with open(os.path.join(AGENT_HOST_DIR, name), encoding="utf-8") as f:
                out[name] = f.read()
        return out

    def test_no_clear_token_or_forbidden_route_or_flag(self):
        for name, text in self.sources().items():
            with self.subTest(name):
                self.assertEqual(self.FORBIDDEN.findall(text), [], name)

    def test_every_gate_route_in_robot_py_is_on_the_allowlist(self):
        text = self.sources()["robot.py"]
        routes = set(re.findall(r"""["'](/v1/[^"']*)["']""", text))
        self.assertEqual(routes, {p for _, p in ALLOWED})
        self.assertEqual(robot.ALLOWED_ROUTES, frozenset(ALLOWED))
        self.assertNotIn("/v1/", self.sources()["agent_host.py"])

    def test_the_grep_can_fail(self):
        for sample in ('open("graft-clear.token")', 'headers["X-Graft-Clear-Token"] = t',
                       '{"live_hardware": True}', 'conn.request("POST", "/v1/release")',
                       "os.environ['GRAFT_CLEAR_TOKEN']"):
            self.assertTrue(self.FORBIDDEN.search(sample), sample)


class HttpRoute(unittest.TestCase):
    def serve(self, plugin):
        core = plugin.core if plugin else agent_host.AgentHost()
        srv = agent_host.make_server(core, port=0, robot=plugin)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        return srv.server_address[1]

    def post(self, port, body):
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
        try:
            conn.request("POST", agent_host.ROBOT_PATH, body=json.dumps(body).encode(),
                         headers={"Content-Type": "application/json"})
            r = conn.getresponse()
            return r.status, json.loads(r.read() or b"null")
        finally:
            conn.close()

    def test_route_exists_only_with_the_plugin(self):
        port = self.serve(None)
        self.assertEqual(self.post(port, plan())[0], 404)

    def test_route_runs_the_plugin_and_refuses_bad_plans(self):
        stub = StubGate()
        self.addCleanup(stub.close)
        core = agent_host.AgentHost()  # link down: not live
        plugin = robot.RobotPlugin(core, robot.GateClient(stub.url)).attach()
        port = self.serve(plugin)
        self.assertEqual(self.post(port, plan()), (200, {"status": "aborted", "reason": "not_live"}))
        status, body = self.post(port, dict(plan(), live_hardware=True))
        self.assertEqual((status, body["code"]), (422, "bad_plan"))
        self.assertEqual(stub.calls(), [])
        self.assertIs(core.hold_sink.__self__, plugin)

    def test_cli_flags(self):
        args = agent_host.build_parser().parse_args([])
        self.assertFalse(args.robot)
        self.assertEqual(args.gate, "http://127.0.0.1:8785")


if __name__ == "__main__":
    unittest.main()
