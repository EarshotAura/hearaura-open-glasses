"""Phone approval and full auto through agent-host (OG-1), against a STUB gate only.

The rule under test: on any gate that is not SIM at L0, a real move, arming
and full auto are decided on the phone with a signed RCAN AUTHORIZE and Face
ID. The glasses hold no key. A wearer's approve gesture is an observation for
the phone (an unsigned PENDANT_APPROVAL_SIGNAL at GET /phone/signals), never
an approval, and agent-host never POSTs /v1/plan/execute for such a gate.
HOLD always goes to /v1/hold, and during full auto it ends the lease.

No test reaches the real gate on 127.0.0.1:8785, the bridge or BLE hardware.
StubGate (tests/test_robot.py) also checks on the way out that it never saw
a route outside the allowlist, an auth header or a body field outside the
plan schema.

Run: python3 -m unittest discover -s tests -p 'test_*.py'
"""
import ast
import http.client
import json
import logging
import os
import sys
import threading
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "..", "hosts", "agent-host"))
sys.path.insert(0, os.path.join(HERE, "..", "hosts", "python"))
sys.path.insert(0, os.path.join(HERE, "..", "hosts", "even-g2"))
import agent_host  # noqa: E402
import g2_bridge  # noqa: E402
import robot  # noqa: E402
import send  # noqa: E402
import trust  # noqa: E402
from test_agent_host import HASH, KINDS_05, Rig  # noqa: E402
from test_robot import Base, StubGate, good_health, good_status, plan  # noqa: E402

AGENT_HOST_DIR = os.path.join(HERE, "..", "hosts", "agent-host")
G2_DIR = os.path.join(HERE, "..", "hosts", "even-g2")
EXECUTE = ("POST", "/v1/plan/execute")

# Gate states that are not SIM at L0. Every one must go to the phone.
LIVE_GATES = {
    "armed L1": ({"mode": "armed"}, {"trust_level": 1, "trust_level_name": "L1_ATOMIC_ASSIST",
                                     "hardware_eligible": True}),
    "live L2": ({"mode": "live"}, {"trust_level": 2, "trust_level_name": "L2_SUPERVISED_CHAIN",
                                   "hardware_eligible": True}),
    "sim L1": ({}, {"trust_level": 1, "trust_level_name": "L1_ATOMIC_ASSIST"}),
    "armed L3": ({"mode": "armed"}, {"trust_level": 3, "trust_level_name": "L3_AUTONOMOUS_FROZEN",
                                     "hardware_eligible": True}),
}


def full_auto_on(left=3125, age=3.2, lease="lease-1", authority="auth-msg-1"):
    return {"full_auto_on": True, "offered": False, "offer_blockers": [], "lease_id": lease,
            "authority": authority, "principal_id": "approver-kid", "time_left_s": left,
            "heartbeat_age_s": age, "heartbeat_timeout_s": 30, "tier": "L3_AUTONOMOUS_FROZEN",
            "display_line": "FULL AUTO ON"}


class Captured(logging.Handler):
    def __init__(self):
        super().__init__()
        self.lines = []

    def emit(self, record):
        self.lines.append(json.loads(record.getMessage()))


class PhoneBase(Base):
    """A live gate (armed, L1) with AUTHORIZE support, and the decision log captured."""

    gate = "armed L1"

    def setUp(self):
        super().setUp()
        self.plugin.phone_wait_s = 3.0
        self.plugin.phone_poll_s = 0.02
        h, st = LIVE_GATES[self.gate]
        self.stub.health.update(h)
        self.stub.status.update(st)
        self.stub.pending_auth = True
        self.log = Captured()
        agent_host.decisions.addHandler(self.log)
        agent_host.decisions.setLevel(logging.INFO)
        self.addCleanup(agent_host.decisions.removeHandler, self.log)

    def approve_receipt(self, mid="authz-0001", event="hitl.authorize", decision="ALLOW"):
        pid = self.stub.pending["message_id"]
        self.stub.receipts.append({"event": event, "decision": decision, "hash": "c0ffee",
                                   "details": {"pending_message_id": pid, "authority": mid,
                                               "principal": "approver-kid"}})
        self.stub.pending = None

    def signals(self):
        return list(self.r.host.signals)


class PhoneCard(PhoneBase):
    def test_card_rows_match_the_phone_card(self):
        self.start()
        v = self.card()
        h8 = v.req["plan_hash"][:8]
        self.assertEqual(v.req["source"], "robot-phone")
        self.assertEqual(v.req["ttl_s"], 30)
        self.assertEqual(v.req["pending_auth_message_id"], self.stub.pending["message_id"])
        self.assertIn(f"LIVE MOVE? {h8}\nALLOW 42mm 30/50%\ntap_block by gemma-p~\nAPPROVE ON PHONE",
                      self.drawn(6))
        self.assertEqual(self.r.host.live_hold, {"phone_card"})
        self.r.host.cancel(v)
        out = self.finish()
        card = out["card"]
        self.assertEqual({k: card[k] for k in ("verdict", "clearance_mm", "speed_cap_pct", "torque_cap_pct",
                                               "model_id", "gate_mode")},
                         {"verdict": "ALLOW", "clearance_mm": 42, "speed_cap_pct": 30, "torque_cap_pct": 50,
                          "model_id": "gemma-pi-lan", "gate_mode": "armed"})
        self.assertEqual(self.r.host.live_hold, set())

    def test_phone_card_pure(self):
        dry = {"approved": True, "plan_hash": HASH, "min_cbf_margin_m": 0.0123,
               "pending_auth": {"message_id": "m-1", "model_id": "qwen", "expires_at_ms": 5,
                                "original_command": {"parameters": {"margin_m": 0.05, "speed_cap_pct": 60,
                                                                    "torque_cap_pct": 75,
                                                                    "trust_tier": "L2_SUPERVISED_CHAIN"}}}}
        card, rows = robot.phone_card(dry, "pick", 1, "live")
        self.assertEqual(rows, [f"LIVE MOVE? {HASH[:8]}", "ALLOW 50mm 60/75%", "pick by qwen"])
        self.assertEqual(card["pending_auth_message_id"], "m-1")
        for row in rows:
            self.assertLessEqual(len(row), agent_host.LINE_MAX)


class ApproveIsAnObservation(PhoneBase):
    def test_approve_goes_to_the_phone_and_logs_the_authorize_id(self):
        self.start()
        v = self.card()
        pid = self.stub.pending["message_id"]
        self.approve(v)
        self.until(lambda: self.signals())
        sig, = self.signals()
        self.assertEqual({k: sig[k] for k in ("type", "schema_version", "approves_msg_id", "operator_intent",
                                              "sig", "observation_only", "plan_hash")},
                         {"type": "PENDANT_APPROVAL_SIGNAL", "schema_version": "1.0", "approves_msg_id": pid,
                          "operator_intent": "approve", "sig": None, "observation_only": True,
                          "plan_hash": v.req["plan_hash"]})
        self.approve_receipt("authz-0001")
        out = self.finish()
        self.assertEqual((out["status"], out["reason"]), ("sent_to_phone", "authorized"))
        self.assertEqual(out["prompt"]["decision"], "observed")
        self.assertEqual(out["phone"]["authorize_message_id"], "authz-0001")
        self.assertEqual(self.stub.posts(), [("POST", "/v1/plan/dry-run")], "only a dry run, ever")
        prompt_line = [d for d in self.log.lines if d.get("source") == "robot-phone" and "kind" not in d][0]
        self.assertEqual((prompt_line["decision"], prompt_line["reason"]), ("observed", "approve_observed"))
        self.assertEqual(prompt_line["pending_auth_message_id"], pid)
        outcome = [d for d in self.log.lines if d.get("kind") == "phone_outcome"][0]
        self.assertEqual((outcome["outcome"], outcome["authorize_message_id"], outcome["pending_auth_message_id"]),
                         ("authorized", "authz-0001", pid))
        self.assertTrue(any(t.startswith("PHONE APPROVED\n") and "AUTHORIZE authz-00" in t
                            for t in self.drawn(6)))

    def test_rejected_on_the_phone(self):
        self.start()
        self.approve(self.card())
        self.until(lambda: self.signals())
        self.approve_receipt("rej-0001", event="hitl.reject", decision="DENY")
        out = self.finish()
        self.assertEqual((out["reason"], out["phone"]["authorize_message_id"]), ("rejected", "rej-0001"))
        self.assertNotIn(EXECUTE, self.stub.calls())

    def test_no_answer_expires(self):
        self.start()
        self.approve(self.card())
        self.until(lambda: self.signals())
        self.stub.pending = None  # the gate dropped the expired item, no receipt
        out = self.finish()
        self.assertEqual((out["status"], out["reason"]), ("sent_to_phone", "expired"))
        self.assertIsNone(out["phone"]["authorize_message_id"])
        self.assertNotIn(EXECUTE, self.stub.calls())

    def test_deny_is_a_signal_and_moves_nothing(self):
        self.start()
        v = self.card()
        self.ev(f"DENY {v.prompt_id} {{seq}} swipe")
        out = self.finish()
        self.assertEqual(out["status"], "denied")
        self.assertEqual([s["operator_intent"] for s in self.signals()], ["deny"])
        self.assertEqual(self.stub.posts(), [("POST", "/v1/plan/dry-run")])

    def test_gate_deny_is_deny_only_and_sends_no_signal(self):
        self.stub.dry_approved = False
        self.stub.dry_failures = ["swept path hits the table edge"]
        self.start()
        v = self.card()
        self.assertEqual(v.req["answers"], "deny_only")
        self.approve(v)
        self.r.idle(15.0)
        out = self.finish()
        self.assertEqual(out["status"], "not_approved")
        self.assertEqual(self.signals(), [])
        self.assertEqual(self.stub.posts(), [("POST", "/v1/plan/dry-run")])

    def test_hold_with_the_phone_card_up_goes_to_the_gate(self):
        self.start()
        self.card()
        self.ev("HOLD 0 {seq} long")
        self.assertEqual([json.loads(b) for b in self.stub.bodies("/v1/hold")],
                         [{"reason": "glasses_long_press"}])
        # The card still holds slot 5, so the notice is an Alert overlay (no SIM label on a live gate).
        self.assertIn("HOLD (LIVE GATE) CONFIRMED BY GATE", self.drawn(5))
        self.assertIn("HOLD CONFIRMED", self.drawn(5))


class NeverExecutesForALiveGate(PhoneBase):
    """The gate test OG-1 asks for: no code path POSTs /v1/plan/execute for a live gate."""

    def _run(self, gate, act):
        self.stub.health, self.stub.status = good_health(), good_status()
        h, st = LIVE_GATES[gate]
        self.stub.health.update(h)
        self.stub.status.update(st)
        self.stub.receipts.clear()
        self.stub.hold_latched = False
        self.start()
        v = self.card()
        if act == "approve":
            self.approve(v)
            self.until(lambda: self.r.host.visible is None)
            self.approve_receipt()
        elif act == "deny":
            self.ev(f"DENY {v.prompt_id} {{seq}} tap")
        elif act == "ttl":
            self.r.idle(31.0)
        elif act == "hold":
            self.ev("HOLD 0 {seq} long")
            self.r.host.cancel(v)
        elif act == "link":
            self.r.host.on_link("down")
        out = self.finish()
        self.worker = None
        return out

    def test_every_live_gate_and_every_wearer_input(self):
        for gate in LIVE_GATES:
            for act in ("approve", "deny", "ttl", "hold", "link"):
                with self.subTest(gate=gate, act=act):
                    if act == "link" or self.r.host.link != "live":
                        self.r.host.on_link("live", "sim")
                        self.r.host.on_about({"kinds": KINDS_05})
                        self.r.idle(1.0)
                    out = self._run(gate, act)
                    self.assertEqual(out["flow"], "phone", out)
                    self.assertNotIn(EXECUTE, self.stub.calls())
        self.assertNotIn(EXECUTE, self.stub.calls())

    def test_full_auto_on_and_a_proposal(self):
        self.stub.full_auto = full_auto_on()
        self.plugin.poll_full_auto()
        out = self._run("armed L3", "approve")
        self.assertEqual(out["flow"], "phone")
        self.assertNotIn(EXECUTE, self.stub.calls())


class ExecuteCallSites(unittest.TestCase):
    """Structural half of the gate: the one execute call is in the SIM flow, after a fresh check."""

    def tree(self, name):
        with open(os.path.join(AGENT_HOST_DIR, name), encoding="utf-8") as f:
            return ast.parse(f.read())

    def test_only_run_sim_calls_execute_after_a_fresh_sim_check(self):
        tree = self.tree("robot.py")
        sites = []
        for fn in ast.walk(tree):
            if isinstance(fn, ast.FunctionDef):
                for node in ast.walk(fn):
                    if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                            and node.func.attr == "execute"):
                        sites.append((fn.name, node.lineno))
        self.assertEqual([s[0] for s in sites], ["_run_sim"], sites)
        run_sim = next(f for f in ast.walk(tree) if isinstance(f, ast.FunctionDef) and f.name == "_run_sim")
        prechecks = [n.lineno for n in ast.walk(run_sim) if isinstance(n, ast.Call)
                     and isinstance(n.func, ast.Attribute) and n.func.attr == "_precheck"]
        self.assertTrue(prechecks and min(prechecks) < sites[0][1], "a fresh SIM check runs before execute")
        callers = [f.name for f in ast.walk(tree) if isinstance(f, ast.FunctionDef)
                   for n in ast.walk(f) if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
                   and n.func.attr == "_run_sim"]
        self.assertEqual(callers, ["_run"])

    def test_execute_constant_used_only_by_the_client(self):
        tree = self.tree("robot.py")
        users = {f.name for f in ast.walk(tree) if isinstance(f, ast.FunctionDef)
                 for n in ast.walk(f) if isinstance(n, ast.Name) and n.id == "EXECUTE"}
        self.assertEqual(users, {"execute"})

    def test_agent_host_and_g2_bridge_never_name_a_gate_route(self):
        for path in (os.path.join(AGENT_HOST_DIR, "agent_host.py"), os.path.join(G2_DIR, "g2_bridge.py")):
            with open(path, encoding="utf-8") as f:
                text = f.read()
            self.assertNotIn("/v1/", text, path)
            self.assertNotIn("8785", text.replace('"--gate", default="http://127.0.0.1:8785"', ""), path)


class CoreNeverApprovesAPhoneCard(unittest.TestCase):
    def req(self, **kw):
        body = {"source": "robot-phone", "session_id": "s", "agent_label": HASH[:8],
                "title": f"LIVE MOVE? {HASH[:8]}", "lines": ["ALLOW 42mm 30/50%", "pick"],
                "answers": "approve_deny", "ttl_s": 30, "robot": True, "plan_hash": HASH,
                "phone_intent": "approve", "pending_auth_message_id": "pa-1"}
        body.update(kw)
        return agent_host.validate_prompt(body)

    def test_nod_and_tap_end_as_observed(self):
        r = Rig()
        p = r.host.submit(self.req())
        r.idle(1.2)
        r.event(f"APPROVE {p.prompt_id} 1 nod", kind=3)
        r.event(f"APPROVE {p.prompt_id} 2 tap")
        self.assertTrue(p.done)
        self.assertEqual((p.result["decision"], p.result["reason"]), ("observed", "approve_observed"))
        self.assertEqual(r.host.signals[0]["operator_intent"], "approve")
        self.assertEqual(r.host.signals[0]["approves_msg_id"], "pa-1")

    def test_a_forced_allow_still_reads_observed(self):
        r = Rig()
        p = r.host.submit(self.req())
        with r.host._lock:
            r.host._end(p, "allow", "approved", r.clock.t)
        self.assertEqual(p.result["decision"], "observed")

    def test_validation(self):
        self.assertEqual(self.req()["phone_intent"], "approve")
        bad = [dict(phone_intent=None), dict(phone_intent="approve_move"),
               dict(phone_intent="request_full_auto"), dict(phone_intent="request_full_auto", lease_minutes=241),
               dict(robot=False), dict(pending_auth_message_id="x" * 65)]
        for kw in bad:
            with self.subTest(kw), self.assertRaises(agent_host.RequestError):
                self.req(**kw)
        with self.assertRaises(agent_host.RequestError):
            agent_host.validate_prompt({"source": "claude-pager", "session_id": "s", "agent_label": "a",
                                        "title": "RUN? a", "lines": ["x"], "answers": "approve_deny",
                                        "ttl_s": 30, "phone_intent": "approve"})
        self.assertEqual(agent_host.footer("robot-phone", 0), "APPROVE ON PHONE")
        self.assertEqual(agent_host.footer("robot-phone", 2), "ON PHONE 2 more")
        with self.assertRaises(agent_host.RequestError):
            agent_host.validate_notify({"source": "robot-phone", "session_id": "s", "kind": "alert",
                                        "title": "MOVED", "lines": []})


class FullAuto(PhoneBase):
    def test_not_offered_shows_why_and_asks_nothing(self):
        out = self.plugin.request_full_auto(60)
        self.assertEqual(out["status"], "not_offered")
        self.assertTrue(any(t.startswith("FULL AUTO NOT OFFERED") for t in self.drawn(5)))
        self.assertEqual(self.signals(), [])
        self.assertEqual(self.stub.posts(), [])

    def _request(self, minutes=60):
        self.stub.full_auto = {"full_auto_on": False, "offered": True, "offer_blockers": []}

        def run():
            self.outcome = self.plugin.request_full_auto(minutes)

        self.worker = threading.Thread(target=run, daemon=True)
        self.worker.start()
        return self.card()

    def test_request_card_then_phone_signal_only(self):
        v = self._request(90)
        self.assertEqual(v.req["phone_intent"], "request_full_auto")
        self.assertIn("FULL AUTO? 90 min\nfrozen skills only\nphone = dead-man\nAPPROVE ON PHONE",
                      self.drawn(6))
        self.approve(v)
        out = self.finish()
        self.assertEqual((out["status"], out["lease_minutes"]), ("sent_to_phone", 90))
        sig, = self.signals()
        self.assertEqual((sig["operator_intent"], sig["lease_minutes"], sig["approves_msg_id"], sig["sig"]),
                         ("request_full_auto", 90, None, None))
        self.assertIn("FULL AUTO: CONFIRM\nFace ID on the phone\nnot on yet", self.drawn(6))
        self.assertEqual(self.stub.posts(), [], "the glasses never start full auto themselves")

    def test_deny_sends_no_request(self):
        v = self._request()
        self.ev(f"DENY {v.prompt_id} {{seq}} tap")
        out = self.finish()
        self.assertEqual(out["status"], "denied")
        self.assertEqual([s["operator_intent"] for s in self.signals()], ["deny"])

    def test_state_on_the_glasses_and_hold_ends_the_lease(self):
        self.stub.full_auto = full_auto_on()
        self.plugin.poll_full_auto()
        self.assertIn("FULL AUTO ON\n52 min left\nphone 3s/30s\nHOLD ends it", self.drawn(6))
        card = [f for f in self.r.out.frames if f[0] == send.CARD and b"FULL AUTO ON" in f][-1]
        self.assertEqual(card[1], agent_host.SLOT_FULL_AUTO)
        self.assertEqual(self.r.host.live_hold, {"full_auto"})
        self.assertEqual(self.r.host.state()["full_auto"]["time_left_s"], 3125)
        on = [d for d in self.log.lines if d.get("kind") == "full_auto"]
        self.assertEqual([(d["event"], d["authorize_message_id"]) for d in on], [("on", "auth-msg-1")])
        self.stub.full_auto = full_auto_on(left=95, age=12.0)
        self.plugin.poll_full_auto()
        self.assertIn("FULL AUTO ON\n95 s left\nphone 12s/30s\nHOLD ends it", self.drawn(6))
        # No move in flight here: during full auto a HOLD still goes to the gate.
        self.ev("HOLD 0 {seq} swipe")
        self.assertEqual([json.loads(b) for b in self.stub.bodies("/v1/hold")], [{"reason": "glasses_swipe_up"}])
        self.plugin.poll_full_auto()
        self.assertEqual(self.r.host.live_hold, set())
        self.assertIn("FULL AUTO OFF\nSOFTWARE_HOLD\nre-enter: Face ID\non the phone", self.drawn(6))
        off = [d for d in self.log.lines if d.get("kind") == "full_auto"][-1]
        self.assertEqual((off["event"], off["lease_id"]), ("off", "lease-1"))
        self.assertEqual(self.stub.posts(), [("POST", "/v1/hold")])

    def test_double_shake_during_full_auto(self):
        self.stub.full_auto = full_auto_on()
        self.plugin.poll_full_auto()
        self.r.double_shake()
        self.assertEqual([json.loads(b) for b in self.stub.bodies("/v1/hold")],
                         [{"reason": "glasses_double_shake"}])

    def test_gate_unreachable_keeps_hold_armed(self):
        self.stub.full_auto = full_auto_on()
        self.plugin.poll_full_auto()
        self.stub.reply_401.add("/v1/autonomy/full-auto")
        self.assertEqual(self.plugin.poll_full_auto(), {"error": "unauthorized"})
        self.assertEqual(self.r.host.live_hold, {"full_auto"})
        self.assertIn("FULL AUTO ?\ngate unreachable\nred E-stop if needed", self.drawn(6))

    def test_watch_thread_polls_get_only(self):
        stop = threading.Event()
        t = threading.Thread(target=self.plugin.watch_full_auto, args=(stop, 0.01), daemon=True)
        t.start()
        self.until(lambda: self.stub.calls().count(("GET", "/v1/autonomy/full-auto")) >= 3)
        stop.set()
        t.join(5)
        self.assertEqual(self.stub.posts(), [])


class Http(unittest.TestCase):
    def serve(self, core, plugin=None):
        srv = agent_host.make_server(core, port=0, robot=plugin)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        return srv.server_address[1]

    def call(self, port, method, path, body=None):
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
        try:
            raw = None if body is None else json.dumps(body).encode()
            conn.request(method, path, body=raw, headers={"Content-Type": "application/json"} if raw else {})
            r = conn.getresponse()
            return r.status, json.loads(r.read() or b"null")
        finally:
            conn.close()

    def test_phone_signals_route(self):
        r = Rig()
        p = r.host.submit(CoreNeverApprovesAPhoneCard.req(None))
        r.idle(1.2)
        r.event(f"APPROVE {p.prompt_id} 1 nod", kind=3)
        r.event(f"APPROVE {p.prompt_id} 2 tap")
        port = self.serve(r.host)
        status, body = self.call(port, "GET", "/phone/signals?after=0")
        self.assertEqual(status, 200)
        self.assertEqual([s["operator_intent"] for s in body["signals"]], ["approve"])
        self.assertEqual(self.call(port, "GET", f"/phone/signals?after={body['next']}")[1]["signals"], [])
        self.assertEqual(self.call(port, "GET", "/phone/signals?after=x")[0], 400)

    def test_full_auto_route_needs_the_plugin_and_a_valid_length(self):
        port = self.serve(agent_host.AgentHost())
        self.assertEqual(self.call(port, "POST", "/robot/full-auto", {"lease_minutes": 60})[0], 404)
        stub = StubGate()
        self.addCleanup(stub.close)
        core = agent_host.AgentHost()
        plugin = robot.RobotPlugin(core, robot.GateClient(stub.url)).attach()
        port = self.serve(core, plugin)
        status, body = self.call(port, "POST", "/robot/full-auto", {"lease_minutes": 241})
        self.assertEqual((status, body["code"]), (422, "bad_field"))
        self.assertEqual(self.call(port, "POST", "/robot/full-auto", {"lease_minutes": 60}),
                         (200, {"status": "aborted", "reason": "not_live"}))
        self.assertEqual(stub.calls(), [])


class G2(unittest.TestCase):
    def test_phone_card_hint_and_full_auto_hold_hint(self):
        s = g2_bridge.Screen(clock=lambda: 0.0)
        rows = "LIVE MOVE? 7f3a1c2e\nALLOW 42mm 30/50%\npick by gemma\nAPPROVE ON PHONE"
        s.apply(bytes([send.CARD, 5, send.UNKNOWN_BEARING, 0x08]) + rows.encode())
        self.assertEqual(s.prompt_slot(), 5)
        out = s.render()
        self.assertIn(g2_bridge.PHONE_HINT, out)
        self.assertNotIn(g2_bridge.APPROVE_HINT, out)
        s2 = g2_bridge.Screen(clock=lambda: 0.0)
        s2.apply(bytes([send.CARD, 7, send.UNKNOWN_BEARING, 0x08])
                 + b"FULL AUTO ON\n52 min left\nphone 3s/30s\nHOLD ends it")
        out2 = s2.render()
        self.assertIn("FULL AUTO ON", out2)
        self.assertIn(g2_bridge.HOLD_HINT, out2)

    def test_queued_footers_still_count_as_prompts(self):
        for footer in ("ON PHONE 2 more", "SIM no hw 1 more", "TERMINAL LIVE 3 more"):
            s = g2_bridge.Screen(clock=lambda: 0.0)
            s.apply(bytes([send.CARD, 5, send.UNKNOWN_BEARING, 0x08]) + f"T\na\nb\n{footer}".encode())
            self.assertEqual(s.prompt_slot(), 5, footer)


class TrustLog(unittest.TestCase):
    def test_glasses_runs_skip_phone_outcomes_and_full_auto_lines(self):
        import tempfile
        with tempfile.NamedTemporaryFile("w", suffix=".log", delete=False) as f:
            for d in ({"robot": True, "decision": "allow"}, {"robot": True, "decision": "deny"},
                      {"robot": True, "decision": "observed"},
                      {"kind": "phone_outcome", "robot": True, "decision": "allow"},
                      {"kind": "full_auto", "event": "on"}):
                f.write(json.dumps(d) + "\n")
        self.addCleanup(os.unlink, f.name)
        self.assertEqual(trust.glasses_runs(f.name), (1, 2))


if __name__ == "__main__":
    unittest.main()
