"""Tests for hosts/agent-host/demo_gates.py, the relay demo.sh puts in front of
robot-gate. The relay is what stops the automated demo from ever latching a
HOLD on the real gate, so these tests pin that down. Only loopback stub
gates are used; nothing here reaches robot-gate."""
import http.client
import json
import os
import sys
import threading
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "hosts", "agent-host"))
from demo_gates import GateRelay, StubGate  # noqa: E402

PLAN = {"goal": "g", "steps": [{"name": "a", "tool": "arm.reach", "target_xyz_m": [0.1, 0.0, 0.1]}]}


def call(port, method, path, body=None, headers=None):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    try:
        hdrs = dict(headers or {})
        data = None
        if body is not None:
            data = json.dumps(body).encode()
            hdrs["Content-Type"] = "application/json"
        conn.request(method, path, body=data, headers=hdrs)
        resp = conn.getresponse()
        return resp.status, json.loads(resp.read() or b"null")
    finally:
        conn.close()


class Base(unittest.TestCase):
    allow_hold = False
    delay = 0.0

    def setUp(self):
        self.stub = StubGate()
        self.relay = GateRelay(self.stub.url, allow_hold=self.allow_hold, execute_delay_s=self.delay)

    def tearDown(self):
        self.relay.close()
        self.stub.close()


class RelayWithoutHold(Base):
    def test_hold_is_refused_and_never_forwarded(self):
        status, body = call(self.relay.port, "POST", "/v1/hold", {"reason": "glasses_double_shake"})
        self.assertEqual(status, 403)
        self.assertEqual(body["code"], "relay_refused")
        self.assertEqual(self.stub.requests, [])
        self.assertFalse(self.stub.hold_latched)
        self.assertEqual(self.relay.refused(), [("POST", "/v1/hold")])
        self.assertEqual(self.relay.sent_order(), [])

    def test_admin_routes_are_refused_and_never_forwarded(self):
        for method, path in [("POST", "/v1/arm"), ("POST", "/v1/promote"), ("POST", "/v1/release"),
                             ("POST", "/v1/estop/clear"), ("PUT", "/v1/trust"), ("DELETE", "/v1/hold"),
                             ("GET", "/v1/release"), ("GET", "/v1/health/../arm")]:
            body = {} if method in ("POST", "PUT") else None
            status, _ = call(self.relay.port, method, path, body)
            self.assertEqual(status, 403, (method, path))
        self.assertEqual(self.stub.requests, [])

    def test_plan_routes_are_forwarded(self):
        self.assertEqual(call(self.relay.port, "GET", "/v1/health")[0], 200)
        self.assertEqual(call(self.relay.port, "GET", "/v1/bob/status")[0], 200)
        status, dry = call(self.relay.port, "POST", "/v1/plan/dry-run", PLAN)
        self.assertEqual(status, 200)
        self.assertTrue(dry["approved"])
        status, ex = call(self.relay.port, "POST", "/v1/plan/execute", PLAN)
        self.assertTrue(ex["succeeded"])
        self.assertEqual(ex["plan_hash"], dry["plan_hash"])
        self.assertEqual(self.stub.requests, [("GET", "/v1/health"), ("GET", "/v1/bob/status"),
                                              ("POST", "/v1/plan/dry-run"), ("POST", "/v1/plan/execute")])

    def test_auth_and_token_headers_never_reach_the_gate(self):
        call(self.relay.port, "POST", "/v1/plan/dry-run", PLAN,
             headers={"Authorization": "Bearer x", "X-Graft-Clear-Token": "y", "Origin": "http://evil"})
        seen = self.stub.headers_seen[-1]
        for h in ("authorization", "x-graft-clear-token", "origin"):
            self.assertNotIn(h, seen)

    def test_only_loopback_upstream(self):
        with self.assertRaises(ValueError):
            GateRelay("http://192.168.1.5:8785")


class RelayWithHold(Base):
    allow_hold = True
    delay = 1.0

    def test_hold_beats_a_held_execute_and_the_stub_refuses_it(self):
        call(self.relay.port, "POST", "/v1/plan/dry-run", PLAN)
        out = {}
        t = threading.Thread(target=lambda: out.setdefault(
            "ex", call(self.relay.port, "POST", "/v1/plan/execute", PLAN)))
        t.start()
        time.sleep(0.3)  # the execute is held in the relay
        status, hold = call(self.relay.port, "POST", "/v1/hold", {"reason": "glasses_double_shake"})
        self.assertEqual(status, 200)
        self.assertIs(hold["hold_latched"], True)
        self.assertIs(hold["is_hardware_estop"], False)
        t.join(5)
        self.assertFalse(out["ex"][1]["succeeded"])
        self.assertEqual(out["ex"][1]["step_records"][0]["decision"], "DENY")
        order = self.relay.sent_order()
        self.assertLess(order.index(("POST", "/v1/hold")), order.index(("POST", "/v1/plan/execute")))
        self.assertEqual(self.stub.hold_reasons, ["glasses_double_shake"])
        self.assertTrue(self.stub.health()["estop_latched"])

    def test_execute_of_an_unapproved_plan_is_refused(self):
        _, ex = call(self.relay.port, "POST", "/v1/plan/execute", PLAN)
        self.assertFalse(ex["succeeded"])
        self.assertIn("not dry-run approved", ex["error"])


class RealHoldNeedsAPerson(unittest.TestCase):
    """--with-real-hold must stop unless a person types HOLD at a terminal.
    Bridge is replaced so that, if the check ever failed, the run stops before
    anything starts; nothing here reaches robot-gate."""

    def setUp(self):
        import io
        from unittest import mock
        import demo_e2e
        self.demo = demo_e2e
        self.started = []
        self.patches = [
            mock.patch.object(demo_e2e, "Bridge", side_effect=self._refuse),
            mock.patch.object(demo_e2e, "GateRelay", side_effect=self._refuse),
            mock.patch.object(demo_e2e, "StubGate", side_effect=self._refuse),
            mock.patch.object(sys, "stdin", io.StringIO("HOLD\n")),  # not a TTY
            mock.patch.object(sys, "stdout", io.StringIO()),
            mock.patch.object(sys, "stderr", io.StringIO()),
        ]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in reversed(self.patches):
            p.stop()

    def _refuse(self, *a, **kw):
        self.started.append(a)
        raise RuntimeError("the demo started without a person confirming")

    def test_no_tty_stops_before_anything_starts(self):
        self.assertEqual(self.demo.main(["--with-real-hold"]), 2)
        self.assertEqual(self.started, [])

    def test_there_is_no_flag_that_skips_the_confirmation(self):
        with self.assertRaises(SystemExit):
            self.demo.main(["--with-real-hold", "--yes-real-hold"])
        self.assertEqual(self.started, [])


if __name__ == "__main__":
    unittest.main()
