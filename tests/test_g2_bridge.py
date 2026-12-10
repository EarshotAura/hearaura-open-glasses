"""Even Realities G2 adapter (hosts/even-g2/g2_bridge.py) against a fake gateway.

The fake speaks the men-g2-ble-gateway interface (GET /api/status,
POST /api/display, WebSocket /ws with glasses.touch and connection.state).
No Bluetooth and no real glasses: the first hardware run replaces it.
"""
import base64
import hashlib
import http.client
import json
import logging
import os
import queue
import socket
import struct
import sys
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "hosts", "even-g2"))
sys.path.insert(0, os.path.join(ROOT, "hosts", "agent-host"))
sys.path.insert(0, os.path.join(ROOT, "hosts", "python"))

import agent_host  # noqa: E402
import g2_bridge  # noqa: E402
import send  # noqa: E402

logging.getLogger("g2-bridge").setLevel(logging.WARNING)
logging.getLogger("agent-host").setLevel(logging.WARNING)

WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"


class FakeGateway:
    """Enough of men-g2-ble-gateway for the adapter: status, display, /ws."""

    def __init__(self, api_key=None):
        self.api_key = api_key
        self.ready = True
        self.texts = []          # every text sent to /api/display ("" = clear)
        self.ws_clients = []
        self.lock = threading.Lock()
        self.seq = 0
        gw = self

        class H(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *a):
                pass

            def _auth(self):
                if gw.api_key and self.headers.get("X-API-Key") != gw.api_key:
                    self._json(401, {"accepted": False, "error": "api key"})
                    return False
                return True

            def _json(self, status, obj):
                body = json.dumps(obj).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                if not self._auth():
                    return
                if self.path == "/api/status":
                    self._json(200, {"glasses": {"phase": "ready" if gw.ready else "recovering",
                                                 "ready": gw.ready}})
                elif self.path == "/ws":
                    key = self.headers["Sec-WebSocket-Key"]
                    accept = base64.b64encode(hashlib.sha1((key + WS_GUID).encode()).digest()).decode()
                    self.send_response(101)
                    self.send_header("Upgrade", "websocket")
                    self.send_header("Connection", "Upgrade")
                    self.send_header("Sec-WebSocket-Accept", accept)
                    self.end_headers()
                    self.wfile.flush()
                    q = queue.Queue()
                    with gw.lock:
                        gw.ws_clients.append(q)
                    try:
                        while True:
                            msg = q.get()
                            if msg is None:
                                self.wfile.write(bytes([0x88, 0]))
                                break
                            data = json.dumps(msg).encode()
                            head = bytes([0x81])
                            head += bytes([len(data)]) if len(data) < 126 else bytes([126]) + struct.pack(">H", len(data))
                            self.wfile.write(head + data)
                            self.wfile.flush()
                    except OSError:
                        pass
                    finally:
                        with gw.lock:
                            if q in gw.ws_clients:
                                gw.ws_clients.remove(q)
                    self.close_connection = True
                else:
                    self._json(404, {})

            def do_POST(self):
                if not self._auth():
                    return
                n = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(n) or b"{}")
                if self.path == "/api/display":
                    with gw.lock:
                        gw.texts.append("" if body.get("clear") else body.get("text", ""))
                    self._json(200, {"accepted": True})
                else:
                    self._json(404, {})

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.server.daemon_threads = True
        self.server.handle_error = lambda *a: None
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def push(self, kind, data):
        with self.lock:
            self.seq += 1
            msg = {"seq": self.seq, "kind": kind, "timestamp": "", "data": data}
            for q in list(self.ws_clients):
                q.put(msg)

    def touch(self, gesture, source=1):
        self.push("glasses.touch", {"gesture": gesture, "source": source})

    def last_text(self):
        with self.lock:
            return self.texts[-1] if self.texts else None

    def close(self):
        with self.lock:
            for q in self.ws_clients:
                q.put(None)
        self.server.shutdown()
        self.server.server_close()


def wait_for(cond, timeout=5.0, step=0.02):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(step)
    return False


class Stack:
    """fake gateway <- g2_bridge <- agent-host (real core, server and bridge reader)."""

    def __init__(self, api_key=None, robot=False):
        self.gw = FakeGateway(api_key)
        # agent-host first, so the bridge knows its port.
        self.core = agent_host.AgentHost()
        self.ah = agent_host.make_server(self.core, port=0)
        threading.Thread(target=self.ah.serve_forever, daemon=True).start()
        ah_url = f"http://127.0.0.1:{self.ah.server_address[1]}"
        self.bridge = g2_bridge.G2Bridge(g2_bridge.Gateway(self.gw.url, api_key), ah_url)
        self.bsrv = g2_bridge.Server(0, self.bridge)
        threading.Thread(target=self.bsrv.serve_forever, daemon=True).start()
        self.bridge.start()
        burl = f"http://127.0.0.1:{self.bsrv.server_address[1]}"
        self.core.output = agent_host.BridgeOutput(burl)
        self.stop = threading.Event()
        threading.Thread(target=agent_host.run_bridge_input, args=(self.core, burl, self.stop),
                         daemon=True).start()

    def live(self):
        return wait_for(lambda: self.core.state()["sensors_fresh"], timeout=6)

    def submit_async(self, req):
        box = {}

        def run():
            p = self.core.submit(req)
            box["p"] = p
            self.core.wait(p, 20)
            while not p.done:
                self.core.wait(p, 0.2)
        threading.Thread(target=run, daemon=True).start()
        wait_for(lambda: "p" in box)
        return box

    def close(self):
        self.stop.set()
        self.bridge.stop.set()
        self.gw.close()
        for s in (self.bsrv, self.ah):
            s.shutdown()
            s.server_close()


def pager_req(cmd="touch pager-two.txt", ttl=30):
    return agent_host.validate_prompt({
        "source": "claude-pager", "session_id": "s-abc123", "agent_label": "abc123",
        "title": "BASH abc123", "lines": [cmd, "cwd:pager-test"], "answers": "approve_deny",
        "ttl_s": ttl, "robot": False})


class ScreenRender(unittest.TestCase):
    def setUp(self):
        self.t = [100.0]
        self.s = g2_bridge.Screen(clock=lambda: self.t[0])

    def card(self, slot, rows, ttl_code=0, kinds=(1, 2, 3, 4, 5, 6, 7)):
        for f in agent_host.card_frames(slot, rows, ttl_code, set(kinds)):
            self.s.apply(f)

    def test_prompt_card_gets_the_answer_hint(self):
        self.card(4, ["BASH abc123", "touch x", "cwd:p", "TERMINAL ALSO LIVE"], 2)
        text = self.s.render()
        self.assertIn("touch x", text)
        self.assertIn(g2_bridge.APPROVE_HINT, text)
        self.assertNotIn(g2_bridge.HOLD_HINT, text)

    def test_robot_card_gets_hold_hint(self):
        self.card(5, ["ROBOT", "pick block", "2 steps", "SIM no hardware"], 2)
        text = self.s.render()
        self.assertIn(g2_bridge.APPROVE_HINT, text)
        self.assertIn(g2_bridge.HOLD_HINT, text)
        self.assertIn("not an E-stop", text)

    def test_result_card_is_not_answerable(self):
        self.card(5, ["SIM DONE", "2/2 steps"], 1)
        self.assertIsNone(self.s.prompt_slot())
        self.assertNotIn(g2_bridge.APPROVE_HINT, self.s.render())

    def test_clear_and_ttl(self):
        self.card(4, ["A", "b", "c", "TERMINAL ALSO LIVE"], 1)  # 6 s
        self.s.apply(agent_host.card_clear_frame(4))
        self.assertEqual(self.s.render(), "")
        self.card(3, ["STATUS", "ok"], 1)
        self.t[0] += 5.9
        self.assertIn("STATUS", self.s.render())
        self.t[0] += 0.2
        self.assertEqual(self.s.render(), "")

    def test_alert_on_top_and_expires(self):
        self.card(4, ["BASH a", "ls", "cwd:p", "TERMINAL ALSO LIVE"], 2)
        for f in agent_host.alert_frames("HOLD SENT", 3, {1, 2, 3, 4, 5, 6, 7}):
            self.s.apply(f)
        lines = self.s.render().split("\n")
        self.assertEqual(lines[0], "!! HOLD SENT")
        self.t[0] += 8.1
        self.assertNotIn("HOLD SENT", self.s.render())

    def test_multi_frame_payload_and_ascii(self):
        long_text = "x" * 400 + " café"
        for f in send.frames(send.NOTE, long_text, room=100):
            self.s.apply(f)
        text = self.s.render()
        self.assertTrue(text.startswith("x" * 400))
        self.assertTrue(text.endswith("caf?"))

    def test_text_never_exceeds_gateway_limit(self):
        self.card(3, ["T"] + ["y" * 21] * 3)
        for f in send.frames(send.NOTE, "z" * 3000, room=240):
            self.s.apply(f)
        self.assertLessEqual(len(self.s.render().encode()), g2_bridge.GATEWAY_TEXT_MAX)


class Source(unittest.TestCase):
    def test_never_talks_to_the_gate(self):
        import re
        text = open(os.path.join(ROOT, "hosts", "even-g2", "g2_bridge.py")).read()
        self.assertNotIn("/v1/", text)
        self.assertNotIn("8785", text)
        self.assertEqual(re.findall(r"clear[-_ ]?token|graft[-_ ]?clear|live_hardware", text, re.I), [])


class Mapping(unittest.TestCase):
    def test_loopback_only(self):
        with self.assertRaises(ValueError):
            g2_bridge.Gateway("http://192.168.1.20:8775")
        with self.assertRaises(ValueError):
            g2_bridge.G2Bridge(g2_bridge.Gateway("http://127.0.0.1:8775"), "http://10.0.0.2:8773")

    def test_about_says_no_motion_and_its_inputs_parse(self):
        self.assertIs(g2_bridge.ABOUT["motion"], False)
        events, inputs = send.parse_about_inputs(g2_bridge.ABOUT)
        self.assertEqual(inputs, {"double", "swipe"})
        self.assertEqual(events, {send.EVENT_INPUT})

    def test_every_mapped_label_parses(self):
        for verb, modifier in g2_bridge.GESTURES.values():
            pid = 0 if verb == "HOLD" else 7
            dec = send.decode_event(send.encode_event(send.EVENT_INPUT, f"{verb} {pid} 3 {modifier}"))
            self.assertIsNotNone(dec, (verb, modifier))
        self.assertNotIn("single_tap", g2_bridge.GESTURES)


class EndToEnd(unittest.TestCase):
    def setUp(self):
        self.st = Stack(api_key="k-test")
        self.addCleanup(self.st.close)
        self.assertTrue(self.st.live(), "agent-host never saw the G2 link live")

    def test_state_reports_heartbeat_liveness(self):
        st = self.st.core.state()
        self.assertEqual(st["transport"], "g2")
        self.assertEqual(st["liveness"], "heartbeat")
        self.assertEqual(st["prompt_mode"], "card4")

    def test_double_tap_approves_after_one_second(self):
        box = self.st.submit_async(pager_req())
        p = box["p"]
        self.assertTrue(wait_for(lambda: "touch pager-two.txt" in (self.st.gw.last_text() or "")))
        self.assertIn(g2_bridge.APPROVE_HINT, self.st.gw.last_text())
        self.st.gw.touch("double_tap")          # too early: under 1 s on screen
        time.sleep(0.4)
        self.assertFalse(p.done, p.result)
        time.sleep(0.8)
        self.st.gw.touch("single_tap", source=2)  # ignored on purpose
        time.sleep(0.3)
        self.assertFalse(p.done, p.result)
        self.st.gw.touch("double_tap", source=2)  # R1 ring
        self.assertTrue(wait_for(lambda: p.done))
        self.assertEqual((p.result["decision"], p.result["gesture"]), ("allow", "double_tap"))
        self.assertTrue(wait_for(lambda: "touch pager-two.txt" not in (self.st.gw.last_text() or "")))

    def test_injected_touches_never_answer(self):
        box = self.st.submit_async(pager_req())
        self.assertTrue(wait_for(lambda: "pager-two" in (self.st.gw.last_text() or "")))
        time.sleep(1.1)
        for source in ("http", None, True, "1"):
            self.st.gw.touch("double_tap", source=source)
            self.st.gw.touch("swipe_down", source=source)
        time.sleep(0.5)
        self.assertFalse(box["p"].done, box["p"].result)
        self.assertGreaterEqual(self.st.bridge.counts["refused_injected"], 8)
        self.st.gw.touch("double_tap", source=1)
        self.assertTrue(wait_for(lambda: box["p"].done))
        self.assertEqual(box["p"].result["decision"], "allow")

    def test_swipe_down_denies(self):
        box = self.st.submit_async(pager_req("touch pager-three.txt"))
        self.assertTrue(wait_for(lambda: "pager-three" in (self.st.gw.last_text() or "")))
        self.st.gw.touch("swipe_down")
        self.assertTrue(wait_for(lambda: box["p"].done))
        self.assertEqual((box["p"].result["decision"], box["p"].result["reason"]), ("deny", "denied"))

    def test_swipe_up_outside_a_robot_session_does_nothing(self):
        box = self.st.submit_async(pager_req())
        self.assertTrue(wait_for(lambda: "pager-two" in (self.st.gw.last_text() or "")))
        self.st.gw.touch("swipe_up")
        time.sleep(0.5)
        self.assertFalse(box["p"].done)
        self.assertEqual(self.st.core.holds_requested, [])

    def test_link_loss_denies_a_shown_prompt(self):
        box = self.st.submit_async(pager_req())
        self.assertTrue(wait_for(lambda: "pager-two" in (self.st.gw.last_text() or "")))
        self.st.gw.push("connection.state", {"phase": "recovering"})
        self.assertTrue(wait_for(lambda: box["p"].done))
        self.assertEqual(box["p"].result["decision"], "deny")
        self.assertIn(box["p"].result["reason"], ("link_lost", "stale_sensors"))

    def test_leaving_our_page_ends_the_prompt(self):
        box = self.st.submit_async(pager_req())
        self.assertTrue(wait_for(lambda: "pager-two" in (self.st.gw.last_text() or "")))
        self.st.gw.touch("foreground_exit")
        self.assertTrue(wait_for(lambda: box["p"].done))
        self.assertEqual(box["p"].result["decision"], "deny")
        self.st.gw.touch("foreground_enter")
        self.assertTrue(self.st.live())

    def test_not_live_means_terminal_decides(self):
        self.st.gw.push("connection.state", {"phase": "recovering"})
        self.assertTrue(wait_for(lambda: not self.st.core.state()["sensors_fresh"]))
        p = self.st.core.submit(pager_req())
        self.assertEqual(p.result["decision"], "no_decision")


class RobotApprove(unittest.TestCase):
    def test_double_tap_approves_a_robot_proposal_in_slot_5(self):
        st = Stack()
        self.addCleanup(st.close)
        self.assertTrue(st.live())
        plan_hash = "ab" * 32
        req = agent_host.validate_prompt({
            "source": "robot", "session_id": "run-1", "agent_label": plan_hash[:8],
            "title": f"SIM MOVE? {plan_hash[:8]}", "lines": ["pick red block", "steps 2"],
            "answers": "approve_deny", "ttl_s": 30, "robot": True, "plan_hash": plan_hash})
        box = st.submit_async(req)
        self.assertTrue(wait_for(lambda: "pick red block" in (st.gw.last_text() or "")))
        text = st.gw.last_text()
        self.assertIn("SIM no hardware", text)
        self.assertIn(g2_bridge.HOLD_HINT, text)
        time.sleep(1.1)
        st.gw.touch("double_tap", source=3)
        self.assertTrue(wait_for(lambda: box["p"].done))
        self.assertEqual(box["p"].result["decision"], "allow")


class RobotHold(unittest.TestCase):
    """swipe up is a HOLD request only while a robot move is in flight."""

    def test_swipe_up_during_a_move_requests_hold(self):
        st = Stack()
        self.addCleanup(st.close)
        self.assertTrue(st.live())
        sent = []
        st.core.hold_sink = lambda reason: (sent.append(reason), {"hold_latched": True})[1]
        st.core.set_robot_state("executing")
        self.assertTrue(st.core.state()["move_in_flight"])
        time.sleep(0.2)
        st.gw.touch("swipe_up")
        self.assertTrue(wait_for(lambda: sent))
        self.assertTrue(wait_for(lambda: "HOLD SENT" in (st.gw.last_text() or "")
                                 or "CONFIRMED BY GATE" in (st.gw.last_text() or "")))


class GatewayAuth(unittest.TestCase):
    def test_wrong_key_never_goes_live(self):
        gw = FakeGateway(api_key="right")
        self.addCleanup(gw.close)
        bridge = g2_bridge.G2Bridge(g2_bridge.Gateway(gw.url, "wrong"))
        bridge.start()
        self.addCleanup(bridge.stop.set)
        time.sleep(1.5)
        self.assertFalse(bridge.live)


if __name__ == "__main__":
    unittest.main()
