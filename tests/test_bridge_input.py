"""Draft 0.6 input back-channel in hosts/sim/bridge.py (stdlib only).

GET /input (SSE) and POST /input (only with --sim, per-run token, JSON only,
refused while real BLE glasses are connected). The bridge runs in-process on
127.0.0.1 with port 0; nothing here touches BLE hardware or a robot.

Run: python3 -m unittest discover -s tests -p 'test_*.py'
"""
import asyncio
import base64
import contextlib
import http.client
import io
import json
import os
import shutil
import socket
import struct
import subprocess
import sys
import threading
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "hosts", "sim"))
sys.path.insert(0, os.path.join(HERE, "..", "hosts", "python"))
import bridge  # noqa: E402
import gestures  # noqa: E402
import send  # noqa: E402

TOKEN = "test-token-0123456789abcdefABCDEF"


class FakeBle:
    """Stands in for BleForwarder.status() only."""

    def __init__(self, connected):
        self.connected = connected

    def status(self):
        return {
            "ble_connected": self.connected,
            "ble_device": "fake" if self.connected else None,
            "about": {"link": 1, "kinds": [1, 2, 3, 4, 5, 6, 7]} if self.connected else None,
        }

    def send_frames(self, frames):
        return False


def sensors_b64(yaw=0.0, pitch=0.0, roll=0.0, voice=None, length=8):
    vb = 0x7FFF if voice is None else int(round(voice * 100))
    raw = struct.pack("<hhhh", int(round(yaw * 100)), int(round(pitch * 100)), int(round(roll * 100)), vb)
    raw += b"\xff\x7f\x00\x00" if length >= 12 else b""
    raw += b"\x00\x00\x80\x00" if length >= 16 else b""
    return base64.b64encode(raw[:length]).decode("ascii")


class QuietHandler(bridge.BridgeHandler):
    def log_message(self, fmt, *args):
        pass


class Bridge:
    def __init__(self, sim_token=TOKEN, ble=None):
        self.server = bridge.BridgeServer(
            ("127.0.0.1", 0), QuietHandler, hub=bridge.EventHub(),
            default_about=bridge.default_sim_about(), ble=ble, sim_token=sim_token,
        )
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def close(self):
        self.server.stop_event.set()
        self.server.shutdown()
        self.server.server_close()

    def request(self, method, path, body=None, headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            conn.request(method, path, body=body, headers=headers or {})
            res = conn.getresponse()
            return res.status, dict(res.getheaders()), res.read()
        finally:
            conn.close()

    def post_input(self, obj, token=TOKEN, ctype="application/json"):
        headers = {}
        if token is not None:
            headers["X-Sim-Token"] = token
        if ctype is not None:
            headers["Content-Type"] = ctype
        body = obj if isinstance(obj, (bytes, str)) else json.dumps(obj)
        status, _, raw = self.request("POST", "/input", body=body, headers=headers)
        return status, json.loads(raw.decode("utf-8")) if raw else None


class SseReader:
    """Reads named SSE events from GET /input on a background thread."""

    def __init__(self, port):
        self.sock = socket.create_connection(("127.0.0.1", port), timeout=5)
        self.sock.sendall(b"GET /input HTTP/1.1\r\nHost: 127.0.0.1\r\nAccept: text/event-stream\r\n\r\n")
        self.events = []
        self.headers = b""
        self._lock = threading.Lock()
        self._thread = threading.Thread(target=self._read, daemon=True)
        self._thread.start()

    def _read(self):
        buf = b""
        try:
            while True:
                chunk = self.sock.recv(4096)
                if not chunk:
                    return
                buf += chunk
                if not self.headers and b"\r\n\r\n" in buf:
                    self.headers, buf = buf.split(b"\r\n\r\n", 1)
                while self.headers and b"\n\n" in buf:
                    block, buf = buf.split(b"\n\n", 1)
                    name, data = "message", None
                    for line in block.decode("utf-8").split("\n"):
                        if line.startswith("event: "):
                            name = line[7:]
                        elif line.startswith("data: "):
                            data = json.loads(line[6:])
                    if data is not None:
                        with self._lock:
                            self.events.append((name, data, time.monotonic()))
        except OSError:
            return

    def wait(self, count, timeout=3.0):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            with self._lock:
                if len(self.events) >= count:
                    return list(self.events)
            time.sleep(0.01)
        with self._lock:
            return list(self.events)

    def names(self):
        with self._lock:
            return [e[0] for e in self.events]

    def close(self):
        try:
            self.sock.close()
        except OSError:
            pass


class BridgeCase(unittest.TestCase):
    sim_token = TOKEN
    ble = None

    def setUp(self):
        self.b = Bridge(sim_token=self.sim_token, ble=self.ble)
        self.addCleanup(self.b.close)

    def sse(self):
        r = SseReader(self.b.port)
        self.addCleanup(r.close)
        r.wait(2)  # the link and about snapshot
        return r


class PostRefusals(BridgeCase):
    def test_post_without_token_is_403_and_emits_nothing(self):
        r = self.sse()
        before = len(r.names())
        status, body = self.b.post_input({"type": "sensors", "raw_b64": sensors_b64()}, token=None)
        self.assertEqual(status, 403)
        self.assertFalse(body["ok"])
        status, _ = self.b.post_input({"type": "sensors", "raw_b64": sensors_b64()}, token=TOKEN[:-1] + "x")
        self.assertEqual(status, 403)
        status, _ = self.b.post_input({"type": "sensors", "raw_b64": sensors_b64()}, token="")
        self.assertEqual(status, 403)
        time.sleep(0.2)
        self.assertEqual(len(r.names()), before)

    def test_text_plain_post_is_415(self):
        r = self.sse()
        before = len(r.names())
        body = json.dumps({"type": "event", "event_kind": 2, "label": "HOLD 0 0 long"})
        for ctype in ("text/plain", "text/plain;charset=UTF-8", "application/x-www-form-urlencoded", None):
            status, _ = self.b.post_input(body, ctype=ctype)
            self.assertEqual(status, 415, ctype)
        time.sleep(0.2)
        self.assertEqual(len(r.names()), before)

    def test_bad_bodies_are_400(self):
        cases = [
            b"not json",
            {"type": "sensors", "raw_b64": "!!!"},
            {"type": "sensors", "raw_b64": sensors_b64(length=8)[:-4]},
            {"type": "sensors", "raw_b64": base64.b64encode(b"\x00" * 10).decode()},
            {"type": "sensors"},
            {"type": "event", "event_kind": 256, "label": "HOLD 0 0 long"},
            {"type": "event", "event_kind": True, "label": "HOLD 0 0 long"},
            {"type": "event", "event_kind": 2, "label": "x" * 49},
            {"type": "event", "event_kind": 2},
            {"type": "frame", "hex": "01000000"},
            [],
        ]
        for c in cases:
            status, _ = self.b.post_input(c)
            self.assertEqual(status, 400, c)

    def test_unread_body_of_a_refused_post_is_never_run_as_a_request(self):
        smuggled = b"GET /health HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n"
        for headers in (b"Content-Type: text/plain\r\nX-Sim-Token: " + TOKEN.encode() + b"\r\n",
                        b"Content-Type: application/json\r\n"):
            sock = socket.create_connection(("127.0.0.1", self.b.port), timeout=5)
            try:
                sock.sendall(b"POST /input HTTP/1.1\r\nHost: 127.0.0.1\r\n" + headers
                             + b"Content-Length: " + str(len(smuggled)).encode() + b"\r\n\r\n" + smuggled)
                got = b""
                while True:
                    chunk = sock.recv(4096)
                    if not chunk:
                        break
                    got += chunk
            finally:
                sock.close()
            self.assertEqual(got.count(b"HTTP/1.1 "), 1, got)
            self.assertIn(b"Connection: close", got)

    def test_oversized_body_is_413(self):
        status, _ = self.b.post_input(b"{" + b" " * 5000 + b"}")
        self.assertEqual(status, 413)


class NoSimFlag(BridgeCase):
    sim_token = None

    def test_post_input_does_not_exist_without_sim(self):
        r = self.sse()
        status, _ = self.b.post_input({"type": "sensors", "raw_b64": sensors_b64()})
        self.assertEqual(status, 404)
        time.sleep(0.2)
        self.assertEqual(r.names(), ["link", "about"])
        _, _, raw = self.b.request("GET", "/health")
        self.assertFalse(json.loads(raw)["input"]["sim_post"])


class BleModeIgnoresPost(BridgeCase):
    """--ble with real glasses connected: POST /input is refused, nothing is re-emitted."""
    ble = FakeBle(connected=True)

    def test_post_is_409_and_emits_nothing(self):
        r = self.sse()
        events = r.wait(2)
        self.assertEqual(events[0][0], "link")
        self.assertEqual(events[0][1]["state"], "live")
        self.assertEqual(events[0][1]["transport"], "ble")
        before = len(r.names())
        status, body = self.b.post_input({"type": "sensors", "raw_b64": sensors_b64()})
        self.assertEqual(status, 409)
        self.assertFalse(body["ok"])
        status, _ = self.b.post_input({"type": "event", "event_kind": 2, "label": "APPROVE 1 0 tap"})
        self.assertEqual(status, 409)
        time.sleep(0.2)
        self.assertEqual(len(r.names()), before)
        _, _, raw = self.b.request("GET", "/health")
        self.assertFalse(json.loads(raw)["input"]["sim_post"])

    def test_quiet_sim_never_reports_the_ble_link_down(self):
        self.b.server._sim_live = True
        self.b.server._sim_last_input = time.monotonic() - 10
        r = self.sse()
        before = len(r.names())
        self.assertTrue(self.b.server.check_sim_link())
        time.sleep(0.2)
        self.assertEqual(len(r.names()), before)


class BleModeNoSim(BridgeCase):
    sim_token = None
    ble = FakeBle(connected=True)

    def test_post_is_404(self):
        status, _ = self.b.post_input({"type": "sensors", "raw_b64": sensors_b64()})
        self.assertEqual(status, 404)


class AcceptedInput(BridgeCase):
    def test_sensors_and_event_reach_the_stream(self):
        r = self.sse()
        events = r.wait(2)
        self.assertEqual([e[0] for e in events], ["link", "about"])
        self.assertEqual(events[0][1]["state"], "down")
        self.assertEqual(events[0][1]["transport"], "sim")
        self.assertEqual(events[1][1]["about"]["firmware"], "0.5.0-sim")

        status, body = self.b.post_input({"type": "sensors", "raw_b64": sensors_b64(12.34, -5.5, 1.0, 20.0, length=12)})
        self.assertEqual((status, body), (200, {"ok": True}))
        status, _ = self.b.post_input({"type": "event", "event_kind": 2, "label": "APPROVE 7 3 tap"})
        self.assertEqual(status, 200)
        events = r.wait(6)
        names = [e[0] for e in events]
        self.assertEqual(names, ["link", "about", "link", "about", "sensors", "event"])
        self.assertEqual(events[2][1]["state"], "live")
        self.assertEqual(events[2][1]["transport"], "sim")
        s = events[4][1]
        self.assertEqual((s["yaw_cd"], s["pitch_cd"], s["roll_cd"], s["voice_bearing_cd"], s["len"]),
                         (1234, -550, 100, 2000, 12))
        self.assertIsInstance(s["t_ms"], int)
        self.assertAlmostEqual(s["t_ms"], time.time() * 1000, delta=5000)
        self.assertEqual(len(base64.b64decode(s["raw_b64"])), 12)
        e = events[5][1]
        self.assertEqual((e["event_kind"], e["label"]), (2, "APPROVE 7 3 tap"))
        parsed = send.decode_event(bytes([e["event_kind"]]) + e["label"].encode())
        self.assertIsNotNone(parsed)

    def test_content_type_with_charset_is_accepted(self):
        status, _ = self.b.post_input({"type": "sensors", "raw_b64": sensors_b64(length=16)},
                                      ctype="application/json; charset=utf-8")
        self.assertEqual(status, 200)

    def test_sim_link_goes_down_when_the_heartbeat_stops(self):
        self.b.post_input({"type": "sensors", "raw_b64": sensors_b64()})
        r = self.sse()
        self.assertEqual(r.wait(2)[0][1]["state"], "live")
        srv = self.b.server
        self.assertFalse(srv.check_sim_link(now=time.monotonic()))
        self.assertTrue(srv.check_sim_link(now=time.monotonic() + bridge.SIM_LINK_TIMEOUT_S + 0.1))
        events = r.wait(3)
        self.assertEqual(events[-1][0], "link")
        self.assertEqual(events[-1][1]["state"], "down")
        self.assertFalse(srv.check_sim_link(now=time.monotonic() + 60), "down is reported once")

    def test_idle_but_connected_sim_is_never_stale(self):
        """A 10 Hz heartbeat for 3 s: every gap on the stream stays well under
        agent-host's stale limit, max(1000, 3 * 1000 / rate), and the link never drops."""
        r = self.sse()
        start = time.monotonic()
        n = 0
        while time.monotonic() - start < 3.0:
            status, _ = self.b.post_input({"type": "sensors", "raw_b64": sensors_b64(yaw=1.0)})
            self.assertEqual(status, 200)
            n += 1
            self.b.server.check_sim_link()
            time.sleep(max(0.0, start + n * 0.1 - time.monotonic()))
        events = r.wait(2 + 2 + n)
        sensors = [e for e in events if e[0] == "sensors"]
        self.assertEqual(len(sensors), n)
        t_ms = [e[1]["t_ms"] for e in sensors]
        gaps = [b - a for a, b in zip(t_ms, t_ms[1:])]
        rate = len(sensors) / 3.0
        limit = max(1000, 3 * 1000 / rate)
        self.assertLess(max(gaps), 300)
        self.assertLess(max(gaps), limit)
        downs = [e for e in events if e[0] == "link" and e[1]["state"] == "down"]
        self.assertEqual(len(downs), 1, "only the initial snapshot is down")


class TokenNeverServed(BridgeCase):
    def test_token_absent_from_every_page_and_health(self):
        for path in ("/", "/index.html", "/protocol.js", "/bridge.py", "/health"):
            status, _, raw = self.b.request("GET", path)
            self.assertEqual(status, 200, path)
            self.assertNotIn(TOKEN.encode(), raw, path)
        _, _, raw = self.b.request("GET", "/health")
        info = json.loads(raw)["input"]
        self.assertTrue(info["sim_post"])
        self.assertNotIn("token", json.dumps(info))

    def test_input_sends_no_cors_headers(self):
        status, headers, _ = self.b.request("OPTIONS", "/input", headers={
            "Origin": "http://evil.example", "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "content-type,x-sim-token"})
        self.assertNotIn("Access-Control-Allow-Origin", headers)
        self.assertNotIn("Access-Control-Allow-Headers", headers)
        status, headers, _ = self.b.request("POST", "/input", body="{}", headers={"Content-Type": "application/json"})
        self.assertEqual(status, 403)
        self.assertNotIn("Access-Control-Allow-Origin", headers)
        r = self.sse()
        self.assertNotIn(b"Access-Control-Allow-Origin", r.headers)
        # /frame keeps its open CORS for the existing CLI and composer.
        _, headers, _ = self.b.request("OPTIONS", "/frame")
        self.assertEqual(headers.get("Access-Control-Allow-Origin"), "*")


class BleNotifyReemit(unittest.TestCase):
    """--ble: Sensors and Events notifies are re-emitted as /input events.
    Uses a fake bleak client; real-BLE notify is unverified until a board exists."""

    def test_notifies_become_input_events(self):
        out = []
        fwd = object.__new__(bridge.BleForwarder)
        fwd._on_input = lambda name, data: out.append((name, data))

        class FakeClient:
            def __init__(self):
                self.handlers = {}

            async def start_notify(self, uuid, handler):
                if uuid == bridge.EVENTS:
                    raise RuntimeError("characteristic not found")  # 0.5.0 has no Events notify
                self.handlers[uuid] = handler

        client = FakeClient()
        with contextlib.redirect_stderr(io.StringIO()):
            asyncio.run(fwd._subscribe_inputs(client))
        self.assertEqual(set(client.handlers), {bridge.SENSORS})
        client.handlers[bridge.SENSORS](None, bytearray(base64.b64decode(sensors_b64(-3.0, 9.99, 0, None))))
        client.handlers[bridge.SENSORS](None, bytearray(b"\x01\x02"))  # short: ignored
        self.assertEqual(len(out), 1)
        name, data = out[0]
        self.assertEqual(name, "sensors")
        self.assertEqual((data["yaw_cd"], data["pitch_cd"], data["voice_bearing_cd"], data["len"]), (-300, 999, 0x7FFF, 8))

        ev = bridge.events_input_event(b"\x02HOLD 0 5 long", t_ms=1)
        self.assertEqual(ev, {"t_ms": 1, "event_kind": 2, "label": "HOLD 0 5 long"})


@unittest.skipUnless(shutil.which("node"), "node not found")
class SimulatorButtonsDriveTheDetector(unittest.TestCase):
    """The simulator's Nod/Shake/Tap/Hold posts, fed through the bridge's
    parser and gestures.detect, give the results the buttons promise."""

    @classmethod
    def setUpClass(cls):
        out = subprocess.run(["node", os.path.join(HERE, "check_sim_input.mjs"), "--traces"],
                             capture_output=True, check=True, timeout=60)
        cls.posts = json.loads(out.stdout)
        cls.samples, cls.events = [], []
        for p in cls.posts:
            body = {k: v for k, v in p.items() if k != "t_ms"}
            name, data = bridge.parse_input_request(body)
            t = p["t_ms"] / 1000.0
            if name == "sensors":
                cls.samples.append(gestures.sample_from_report(t, base64.b64decode(data["raw_b64"])))
            else:
                cls.events.append((t, data))

    def window(self, a, b):
        return [s for s in self.samples if a <= s[0] < b]

    def test_two_nods_approve(self):
        r = gestures.detect(self.window(0, 5), prompt_shown_at=0.5)
        self.assertEqual(r.action, "approve")
        self.assertEqual(r.gesture, "nod+nod")

    def test_one_nod_alone_does_not_approve(self):
        r = gestures.detect(self.window(0, 2.7), prompt_shown_at=0.5)
        self.assertEqual(len(r.nods), 1)
        self.assertIsNone(r.action)

    def test_two_shakes_hold_only_in_a_robot_session(self):
        w = self.window(5, 9)
        self.assertEqual(len(gestures.find_shakes(w)), 2)
        self.assertEqual(gestures.detect(w, robot_session=True).action, "hold")
        r = gestures.detect(w, robot_session=False)
        self.assertIsNone(r.action)
        self.assertTrue(r.hold_suppressed)

    def test_one_shake_is_not_a_hold(self):
        w = self.window(5, 6.8)
        self.assertEqual(len(gestures.find_shakes(w)), 1)
        self.assertIsNone(gestures.detect(w, robot_session=True).action)

    def test_idle_stretches_give_nothing(self):
        r = gestures.detect(self.window(0, 1.9) + self.window(11, 12), prompt_shown_at=0, robot_session=True)
        self.assertIsNone(r.action)
        self.assertEqual((len(r.nods), len(r.shakes)), (0, 0))

    def test_tap_and_hold_events_parse(self):
        parsed = [send.decode_event(bytes([d["event_kind"]]) + d["label"].encode()) for _, d in self.events]
        self.assertEqual(len(parsed), 2)
        self.assertTrue(all(p is not None for p in parsed), parsed)
        self.assertEqual([d["label"] for _, d in self.events], ["APPROVE 7 0 tap", "HOLD 0 1 long"])


if __name__ == "__main__":
    unittest.main()
