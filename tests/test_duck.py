"""duck.py core (W3): the verb allowlist, the three targets, duck sources,
slot 6 and the tier footer invariant.

No test here needs duckbatch, duck-studio, a real duck, a real lane or a real
token. The practice target runs hosts/agent-host/fake_duck.py; the mock
target talks to a fake JSON-RPC Unix socket made here; the lane target loads
tests/fake_lane_api.py and talks to a fake rendezvous on loopback. The token
file is a temp file holding a made-up string.

Run: python3 -m unittest discover -s tests -p 'test_*.py'
"""
import http.client
import json
import os
import re
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
AGENT_HOST_DIR = os.path.join(ROOT, "hosts", "agent-host")
sys.path.insert(0, HERE)
sys.path.insert(0, AGENT_HOST_DIR)
sys.path.insert(0, os.path.join(ROOT, "hosts", "python"))
import agent_host  # noqa: E402
import duck  # noqa: E402
import fake_duck  # noqa: E402
import fake_lane_api  # noqa: E402
from test_agent_host import KINDS_05, Rig  # noqa: E402

PEER = "peer-made-up-for-tests"

FORBIDDEN_VERBS = ["robot.relax", "robot.shutdown", "robot.rebootMotors", "robot.loadPolicy",
                   "policy.set", "robot.setSkill", "robot.removeSkill", "account.delete",
                   "map.wipe", "os.reboot", "system.update", "pad.pair", "robot.head",
                   "robot.sound", "robot.enable", "", None, 7]


def slot_texts(out, slot):
    """Card texts drawn in one slot, oldest first."""
    return [f[4:].decode("utf-8") for f in out.frames if f[0] == 6 and f[1] == slot]


class Recording(duck.DuckTarget):
    """A target that only records: any I/O at all shows up in `io`."""

    name = "practice"

    def __init__(self):
        self.io = []

    def _call(self, verb, params):
        self.io.append(("call", verb, params))
        return {"accepted": True}

    def _notify(self, verb, params):
        self.io.append(("notify", verb, params))
        return True


class DuckRig:
    """A live fake-clock Rig with duck.py attached on the in-repo fake duck."""

    def __init__(self, kinds=KINDS_05, live=True, target=None):
        self.r = Rig(kinds=kinds, live=live)
        self.duck = fake_duck.FakeDuck(clock=self.r.clock)
        self.target = target if target is not None else duck.PracticeTarget(self.duck)
        self.plugin = duck.DuckPlugin(self.r.host, self.target, wall_clock=lambda: 1765400000.0,
                                      max_wait_s=5.0, clock=self.r.clock,
                                      sleep=lambda dt: self.r.idle(dt, hz=20)).attach()


# ----- allowlist -------------------------------------------------------------------

class Allowlist(unittest.TestCase):
    def test_the_list(self):
        self.assertEqual(duck.ALLOWED_VERBS, frozenset({
            "robot.skills", "robot.do", "robot.look", "robot.move", "robot.stop",
            "robot.health", "robot.subscribe", "robot.mode"}))

    def test_off_list_verbs_are_refused_before_any_io(self):
        t = Recording()
        for verb in FORBIDDEN_VERBS:
            with self.subTest(verb=verb), self.assertRaises(duck.VerbRefused):
                t.call(verb)
        self.assertEqual(t.io, [])

    def test_practice_duck_never_sees_a_refused_verb(self):
        d = fake_duck.FakeDuck()
        t = duck.PracticeTarget(d)
        for verb in FORBIDDEN_VERBS:
            with self.subTest(verb=verb), self.assertRaises(duck.VerbRefused):
                t.call(verb)
        self.assertEqual(d.log, [])

    def test_mock_refuses_before_opening_a_socket(self):
        # The socket path does not exist: an attempt to connect would be
        # "unreachable". A refusal before I/O is VerbRefused instead.
        t = duck.MockTarget(os.path.join(tempfile.gettempdir(), "no-such-duck.sock"))
        with self.assertRaises(duck.VerbRefused):
            t.call("robot.relax")
        with self.assertRaises(duck.DuckError) as cm:
            t.call("robot.health")
        self.assertEqual(cm.exception.code, "unreachable")

    def test_move_is_a_notification(self):
        t = Recording()
        with self.assertRaises(duck.DuckError):
            t.call("robot.move", {"vx": 0.1})
        t.move(0.05, 0, 0)
        self.assertEqual(t.io, [("notify", "robot.move", {"vx": 0.05, "vy": 0.0, "vyaw": 0.0})])


class Source(unittest.TestCase):
    """Grep: duck.py and fake_duck.py never name a dangerous verb or read a secret."""

    VERBS = re.compile(
        r"robot\.relax|robot\.shutdown|rebootMotors|loadPolicy|setSkill|removeSkill|"
        r"(^|[^A-Za-z_])(policy|account|os|system|pad)\.|map\.wipe")
    SECRETS = re.compile(r"\bopen\(|read_text|read_bytes|os\.environ|getenv|expanduser|"
                         r"authorization|bearer|/home/", re.IGNORECASE)

    def text(self, name):
        with open(os.path.join(AGENT_HOST_DIR, name), encoding="utf-8") as f:
            return f.read()

    def test_no_dangerous_verb_anywhere_in_the_source(self):
        for name in ("duck.py", "fake_duck.py"):
            with self.subTest(name):
                hits = [m.group(0) for m in self.VERBS.finditer(self.text(name))]
                self.assertEqual(hits, [], name)

    def test_duck_py_never_reads_the_token_or_the_environment(self):
        self.assertEqual(self.SECRETS.findall(self.text("duck.py")), [])

    def test_the_greps_can_fail(self):
        for sample in ('call("robot.relax")', "x = 'robot.shutdown'", "rebootMotors", "loadPolicy",
                       '"policy.swap"', "setSkill", "removeSkill", '"account.delete"', "map.wipe",
                       "os.system('x')", '"system.reboot"', "pad.pair"):
            self.assertTrue(self.VERBS.search(sample), sample)
        for sample in ("open(path)", "p.read_text()", "os.environ['T']", "Authorization: Bearer x"):
            self.assertTrue(self.SECRETS.search(sample), sample)
        # Anchored: words that merely end in os/pad are not hits.
        self.assertIsNone(self.VERBS.search("pos.x = dpad.y + photos.z"))


# ----- the fake duck ------------------------------------------------------------------

class FakeDuck(unittest.TestCase):
    def test_deadman_zeroes_a_stale_twist(self):
        clock = [10.0]
        d = fake_duck.FakeDuck(clock=lambda: clock[0])
        d.notify("robot.move", {"vx": 0.1, "vy": 0, "vyaw": 0})
        clock[0] += 0.4
        self.assertEqual(d.applied(), (0.1, 0.0, 0.0))
        clock[0] += 0.2
        self.assertEqual(d.applied(), (0.0, 0.0, 0.0))

    def test_stop_zeroes_at_once_and_the_log_is_ordered(self):
        clock = [10.0]
        d = fake_duck.FakeDuck(clock=lambda: clock[0])
        d.notify("robot.move", {"vx": 0.1, "vy": 0, "vyaw": 0})
        d.call("robot.stop")
        self.assertEqual(d.applied(), (0.0, 0.0, 0.0))
        self.assertEqual(d.methods(), ["robot.move", "robot.stop"])
        self.assertEqual([e["n"] for e in d.log], [1, 2])

    def test_refusals_raise_in_the_practice_ducks_words(self):
        d = fake_duck.FakeDuck()
        for verb in ("robot.relax", "robot.shutdown", "robot.head"):
            with self.assertRaisesRegex(RuntimeError, "is not something the practice duck does"):
                d.call(verb)
        with self.assertRaises(RuntimeError):
            d.notify("robot.sound", {})

    def test_wire_shapes(self):
        d = fake_duck.FakeDuck()
        self.assertIn(fake_duck.NOD_SKILL, duck.skill_names(d.call("robot.skills")))
        h = d.call("robot.health")
        self.assertEqual(set(h["battery"]), {"volts", "percent"})
        self.assertEqual(d.call("robot.do", {"skill": "nod"}), {"accepted": True})
        self.assertFalse(d.call("robot.do", {"skill": "moonwalk"})["accepted"])


# ----- targets ---------------------------------------------------------------------------

class PracticeLoader(unittest.TestCase):
    def test_default_is_the_in_repo_fake(self):
        self.assertIsInstance(duck.load_practice_duck(None), fake_duck.FakeDuck)
        t = duck.make_target()
        self.assertEqual((t.name, t.tier), ("practice", "PRACTICE"))

    def test_operator_path_loads_practice_duck(self):
        with tempfile.TemporaryDirectory() as d:
            with open(os.path.join(d, "practice.py"), "w", encoding="utf-8") as f:
                f.write("from __future__ import annotations\n"
                        "from dataclasses import dataclass\n"
                        "@dataclass\nclass Box:\n    x: float = 0.0\n"
                        "class PracticeDuck:\n"
                        "    def __init__(self):\n        self.asked = []\n"
                        "    def call(self, m, p=None):\n        self.asked.append(m)\n"
                        "        return {'skills': [], 'built_in': ['sit_toggle']}\n"
                        "    def notify(self, m, p):\n        return True\n")
            for path in (d, os.path.join(d, "practice.py")):
                t = duck.make_target(practice=path)
                self.assertEqual(type(t.duck).__name__, "PracticeDuck")
                self.assertEqual(duck.skill_names(t.call("robot.skills")), ["sit_toggle"])

    def test_bad_paths_are_refused(self):
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(ValueError):
                duck.make_target(practice=d)  # no practice.py inside
            other = os.path.join(d, "lane.py")
            with open(other, "w", encoding="utf-8") as f:
                f.write("x = 1\n")
            with self.assertRaises(ValueError):
                duck.make_target(practice=other)


class FakeRobotd:
    """JSON-RPC lines on a Unix socket, shaped like duck-studio's mock-robotd.py."""

    def __init__(self, duck=None):
        self.duck = duck  # a fake_duck.FakeDuck to answer with, or None for fixed answers
        self.dir = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.dir.name, "robotd.sock")
        self.seen = []
        self.srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.srv.bind(self.path)
        self.srv.listen(4)
        self.srv.settimeout(0.2)
        self.stop = threading.Event()
        threading.Thread(target=self._serve, daemon=True).start()

    def _serve(self):
        while not self.stop.is_set():
            try:
                conn, _ = self.srv.accept()
            except OSError:
                continue
            with conn:
                buf = b""
                conn.settimeout(2)
                try:
                    while b"\n" not in buf:
                        chunk = conn.recv(4096)
                        if not chunk:
                            break
                        buf += chunk
                except OSError:
                    continue
                if not buf:
                    continue
                msg = json.loads(buf.split(b"\n", 1)[0])
                self.seen.append(msg)
                if self.duck is not None:
                    if msg.get("id") is None:
                        self.duck.notify(msg["method"], msg.get("params"))
                        continue
                    try:
                        reply = {"result": self.duck.call(msg["method"], msg.get("params"))}
                    except RuntimeError as exc:
                        reply = {"error": str(exc)}
                    conn.sendall(json.dumps(dict(reply, jsonrpc="2.0", id=msg["id"])).encode() + b"\n")
                elif msg.get("id") is not None:
                    result = fake_duck.SKILLS if msg["method"] == "robot.skills" else {"ok": True}
                    conn.sendall(json.dumps({"jsonrpc": "2.0", "id": msg["id"],
                                             "result": result}).encode() + b"\n")

    def close(self):
        self.stop.set()
        self.srv.close()
        self.dir.cleanup()


class Mock(unittest.TestCase):
    def test_calls_and_notifications_over_the_socket(self):
        fake = FakeRobotd()
        self.addCleanup(fake.close)
        t = duck.make_target(mock=fake.path)
        self.assertEqual((t.name, t.tier), ("mock", "PRACTICE"))
        self.assertIn("nod", duck.skill_names(t.call("robot.skills")))
        t.move(0.05, 0, 0)
        deadline = time.monotonic() + 3
        while len(fake.seen) < 2 and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertEqual([m["method"] for m in fake.seen], ["robot.skills", "robot.move"])
        self.assertIsNotNone(fake.seen[0].get("id"))
        self.assertNotIn("id", fake.seen[1])  # a notification has no id


class FakeRendezvous:
    """Loopback HTTP stand-in for the rendezvous lane: records path, body and headers."""

    def __init__(self):
        self.requests = []
        self.reply_429 = False
        rv = self

        class H(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *a):
                pass

            def do_POST(self):
                n = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(n) or b"null")
                rv.requests.append({"path": self.path, "body": body,
                                    "headers": {k.lower(): v for k, v in self.headers.items()}})
                status = 429 if rv.reply_429 else 200
                out = {"accepted": True}
                if self.path == "/call" and body.get("method") == "robot.skills":
                    out = fake_duck.SKILLS
                data = json.dumps(out).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.server.daemon_threads = True
        self.url = "http://127.0.0.1:%d" % self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


class Lane(unittest.TestCase):
    def setUp(self):
        self.rv = FakeRendezvous()
        self.addCleanup(self.rv.close)
        fake_lane_api.SERVER_URL = self.rv.url
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.token_file = os.path.join(self.tmp.name, "lane.token")
        with open(self.token_file, "w", encoding="utf-8") as f:
            f.write("made-up-test-value\n")
        self.lib = os.path.join(HERE, "fake_lane_api.py")

    def test_refuses_to_start_without_a_token_file(self):
        for kw in ({"lane": True, "lane_lib": self.lib, "peer": PEER},
                   {"lane": True, "lane_lib": self.lib, "token_file": "", "peer": PEER},
                   {"lane": True, "lane_lib": self.lib, "peer": PEER,
                    "token_file": os.path.join(self.tmp.name, "missing.token")},
                   {"lane": True, "lane_lib": self.lib, "token_file": self.tmp.name, "peer": PEER}):
            with self.subTest(kw=kw), self.assertRaises(ValueError):
                duck.make_target(**kw)
        with self.assertRaises(ValueError):
            duck.LaneTarget(fake_lane_api, None, PEER)
        with self.assertRaises(ValueError):
            duck.LaneTarget(fake_lane_api, self.token_file, None)
        self.assertEqual(self.rv.requests, [])

    def test_needs_the_lane_flag_and_the_library(self):
        with self.assertRaises(ValueError):
            duck.make_target(token_file=self.token_file)
        with self.assertRaises(ValueError):
            duck.make_target(lane=True, token_file=self.token_file, peer=PEER)
        with self.assertRaises(ValueError):
            duck.make_target(lane=True, lane_lib=self.lib, token_file=self.token_file, peer=PEER)
        with self.assertRaises(ValueError):
            duck.make_target(lane=True, mock="/x.sock", lane_lib=self.lib, token_file=self.token_file,
                             peer=PEER)
        for kw in ({"peer": PEER}, {"allow_walk": True}):
            with self.assertRaises(ValueError):
                duck.make_target(**kw)

    def test_real_tier_calls_stop_now_and_sends_a_user_agent(self):
        t = duck.LaneTarget(fake_lane_api, self.token_file, PEER)
        self.assertEqual((t.name, t.tier), ("real", "REAL"))
        self.assertIn("nod", duck.skill_names(t.call("robot.skills")))
        t.stop()
        self.assertEqual([r["path"] for r in self.rv.requests], ["/call", "/stop"])
        for r in self.rv.requests:
            self.assertTrue(r["headers"]["user-agent"].startswith(duck.CLIENT + " "))

    def test_loaded_from_an_operator_path(self):
        # The operator names lane_api.py (or its folder); a copy of the fake
        # stands in for duckbatch's, with this test's loopback URL in it.
        with open(self.lib, encoding="utf-8") as f:
            src = f.read().replace("SERVER_URL = None", f"SERVER_URL = {self.rv.url!r}")
        lib = os.path.join(self.tmp.name, "lane_api.py")
        with open(lib, "w", encoding="utf-8") as f:
            f.write(src)
        for path in (lib, self.tmp.name):
            t = duck.make_target(lane=True, lane_lib=path, token_file=self.token_file, peer=PEER)
            self.assertEqual(t.tier, "REAL")
            t.stop()
        self.assertEqual([r["path"] for r in self.rv.requests], ["/stop", "/stop"])
        with self.assertRaises(ValueError):
            duck.make_target(lane=True, lane_lib=self.lib, token_file=self.token_file, peer=PEER)

    def test_walking_is_refused_without_the_walk_flag(self):
        t = duck.LaneTarget(fake_lane_api, self.token_file, PEER)
        with self.assertRaises(duck.DuckError) as cm:
            t.move(0.05, 0, 0)
        self.assertEqual(cm.exception.code, "walk_not_allowed")
        self.assertEqual(self.rv.requests, [])

    def test_429_is_lane_blocked_and_blocks_what_follows(self):
        t = duck.LaneTarget(fake_lane_api, self.token_file, PEER)
        self.rv.reply_429 = True
        with self.assertRaises(duck.DuckError) as cm:
            t.call("robot.health")
        self.assertEqual(cm.exception.code, "lane_blocked")
        self.rv.reply_429 = False
        with self.assertRaises(duck.DuckError) as cm:
            t.call("robot.skills")  # blocked: refused without touching the network
        self.assertEqual(cm.exception.code, "lane_blocked")
        self.assertEqual(len(self.rv.requests), 1)
        self.assertEqual(t.lane_state(), "blocked")
        t.stop()  # stop_now still tries once, as the lane library does
        self.assertEqual([r["path"] for r in self.rv.requests], ["/call", "/stop"])

    def test_off_list_verb_never_reaches_the_lane(self):
        t = duck.LaneTarget(fake_lane_api, self.token_file, PEER)
        for verb in ("robot.relax", "robot.shutdown"):
            with self.assertRaises(duck.VerbRefused):
                t.call(verb)
        self.assertEqual(self.rv.requests, [])


# ----- agent-host: sources, slot 6, tier footer -------------------------------------------

def duck_card(lines, title="DUCK: nod"):
    return {"source": "duck", "session_id": "duck", "kind": "card", "title": title,
            "lines": lines, "ttl_s": 15}


class Sources(unittest.TestCase):
    def test_duck_is_a_source_with_slot_6(self):
        self.assertIn("duck", agent_host.PROMPT_SOURCES)
        self.assertIn("duck", agent_host.NOTIFY_SOURCES)
        self.assertEqual(agent_host.SLOT_DUCK, 6)
        req = agent_host.validate_notify(duck_card(["PRACTICE", "DONE"]))
        self.assertEqual(req["slot"], 6)

    def test_duck_card_without_a_tier_footer_is_rejected(self):
        for lines in (["DONE"], ["practice", "DONE"], ["PRACTICED"], []):
            with self.subTest(lines=lines), self.assertRaises(agent_host.RequestError):
                agent_host.validate_notify(duck_card(lines))
        agent_host.validate_notify(duck_card(["REAL  no gate"]))

    def test_duck_prompt_needs_tier_and_plan_hash(self):
        base = {"source": "duck", "session_id": "d", "agent_label": "DUCK", "title": "DUCK: nod",
                "lines": ["PRACTICE  no gate", "dbl tap=go"], "answers": "approve_deny",
                "ttl_s": 30, "robot": False, "plan_hash": "ab" * 32}
        agent_host.validate_prompt(base)
        for change in ({"lines": ["no gate", "dbl tap=go"]}, {"plan_hash": None},
                       {"robot": True}, {"lines": ["PRACTICE", "x", "TERMINAL ALSO LIVE"]}):
            with self.subTest(change=change), self.assertRaises(agent_host.RequestError):
                agent_host.validate_prompt(dict(base, **change))

    def test_bobs_sim_rule_is_unchanged(self):
        with self.assertRaises(agent_host.RequestError):
            agent_host.validate_notify({"source": "robot", "session_id": "r", "kind": "card",
                                        "title": "DONE", "lines": ["PRACTICE"]})

    def test_duck_source_is_refused_without_duck(self):
        r = Rig()
        with self.assertRaises(agent_host.RequestError) as cm:
            r.host.notify(agent_host.validate_notify(duck_card(["PRACTICE", "DONE"])))
        self.assertEqual(cm.exception.code, "no_duck")
        self.assertIsNone(r.host.state()["duck"])

    def test_real_only_through_the_lane(self):
        with self.assertRaises(ValueError):
            agent_host.AgentHost().set_duck("practice", "REAL")
        with self.assertRaises(ValueError):
            agent_host.AgentHost().set_duck("mock", "REAL")
        with self.assertRaises(ValueError):
            agent_host.AgentHost().set_duck("real", "PRACTICE")
        dr = DuckRig()
        for lines in (["REAL", "DONE"], ["PRACTICE", "REAL  no gate"]):
            with self.subTest(lines=lines), self.assertRaises(agent_host.RequestError):
                dr.r.host.notify(agent_host.validate_notify(duck_card(lines)))
        self.assertEqual(dr.r.host.notify(agent_host.validate_notify(duck_card(["PRACTICE"]))),
                         {"queued": False, "shown": True})
        self.assertEqual(slot_texts(dr.r.out, 6)[-1], "DUCK: nod\nPRACTICE")
        self.assertEqual(dr.r.host.state()["duck"], {"target": "practice", "tier": "PRACTICE"})

    def test_reconnect_clears_slot_6_with_a_duck(self):
        dr = DuckRig()
        dr.r.host.on_link("down")
        n = len(dr.r.out.frames)
        dr.r.host.on_link("live", "sim")
        dr.r.host.on_about({"kinds": KINDS_05})
        self.assertIn(agent_host.card_clear_frame(6), dr.r.out.frames[n:])


class HoldSink(unittest.TestCase):
    def test_hold_sink_sends_exactly_robot_stop(self):
        dr = DuckRig()
        self.assertEqual(dr.r.host.hold_sink.__self__, dr.plugin)
        out = dr.r.host.hold_sink("glasses_swipe_up")
        self.assertTrue(out["sent"])
        self.assertEqual(dr.duck.methods(), ["robot.stop"])

    def test_swipe_up_mid_action_sends_robot_stop_and_says_so(self):
        dr = DuckRig()
        dr.duck.notify("robot.move", {"vx": 0.1, "vy": 0, "vyaw": 0})
        dr.r.host.set_robot_state("executing")
        dr.r.event("HOLD 0 7 swipe")
        self.assertEqual(dr.duck.methods(), ["robot.move", "robot.stop"])
        self.assertEqual(dr.duck.applied(), (0.0, 0.0, 0.0))
        self.assertIn("DUCK STOP SENT", dr.r.out.texts(5))
        self.assertEqual(slot_texts(dr.r.out, 6)[-1],
                         "STOP SENT\nPRACTICE\nnot confirmed yet\npick the duck up")
        self.assertNotIn("relax", json.dumps(dr.duck.log))

    def test_hold_with_nothing_in_flight_sends_nothing(self):
        dr = DuckRig()
        dr.r.host.set_robot_state("card_shown")
        dr.r.event("HOLD 0 8 long")
        self.assertEqual(dr.duck.log, [])
        self.assertIn("DUCK HOLD\nPRACTICE\nNO MOVE IN FLIGHT\nnothing sent", slot_texts(dr.r.out, 6))

    def test_stop_that_fails_is_shown_as_not_sent(self):
        class Broken(Recording):
            def _call(self, verb, params):
                raise duck.DuckError("lane_blocked")
        dr = DuckRig(target=Broken())
        dr.r.host.set_robot_state("executing")
        dr.r.event("HOLD 0 9 swipe")
        self.assertIn("DUCK LANE BLOCKED", dr.r.out.texts(5))
        self.assertEqual(slot_texts(dr.r.out, 6)[-1],
                         "LANE BLOCKED\nPRACTICE\nstop not sent\npick the duck up")


class MockStopNotQueued(unittest.TestCase):
    def test_mock_stop_does_not_wait_behind_a_pending_robot_do(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        path = os.path.join(d.name, "robotd.sock")
        srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        srv.bind(path)
        srv.listen(4)
        self.addCleanup(srv.close)
        release = threading.Event()
        self.addCleanup(release.set)

        def talk(conn):
            with conn:
                buf = b""
                while b"\n" not in buf:
                    chunk = conn.recv(4096)
                    if not chunk:
                        return
                    buf += chunk
                msg = json.loads(buf.split(b"\n", 1)[0])
                if msg["method"] == "robot.do":
                    release.wait(5)  # an answer that is slow to come back
                conn.sendall(json.dumps({"jsonrpc": "2.0", "id": msg["id"],
                                         "result": {"accepted": True}}).encode() + b"\n")

        def serve():
            while True:
                try:
                    conn, _ = srv.accept()
                except OSError:
                    return
                threading.Thread(target=talk, args=(conn,), daemon=True).start()
        threading.Thread(target=serve, daemon=True).start()
        t = duck.MockTarget(path)
        pending = threading.Thread(target=lambda: t.call("robot.do", {"skill": "nod"}), daemon=True)
        pending.start()
        time.sleep(0.2)
        start = time.monotonic()
        self.assertEqual(t.stop(), {"accepted": True})
        self.assertLess(time.monotonic() - start, 1.0)
        self.assertTrue(pending.is_alive())
        release.set()
        pending.join(5)


class Cli(unittest.TestCase):
    def run_main(self, args):
        return subprocess.run([sys.executable, os.path.join(AGENT_HOST_DIR, "agent_host.py")] + args,
                              capture_output=True, text=True, timeout=20)

    def test_duck_flags_need_duck(self):
        for args in (["--duck-lane"], ["--duck-practice", "x"], ["--duck-token-file", "x"]):
            with self.subTest(args=args):
                p = self.run_main(args)
                self.assertNotEqual(p.returncode, 0)
                self.assertIn("need --duck", p.stderr)

    def test_duck_and_robot_never_together(self):
        p = self.run_main(["--duck", "--robot"])
        self.assertNotEqual(p.returncode, 0)
        self.assertIn("one hold sink", p.stderr)
        with self.assertRaises(ValueError):
            agent_host.make_server(agent_host.AgentHost(), port=0, robot=object(), duck=object())

    def test_lane_without_token_file_refuses_to_start(self):
        p = self.run_main(["--duck", "--duck-lane", "--duck-lane-lib",
                           os.path.join(HERE, "fake_lane_api.py")])
        self.assertNotEqual(p.returncode, 0)
        self.assertIn("--duck-token-file", p.stderr)

    def test_defaults(self):
        args = agent_host.build_parser().parse_args([])
        self.assertFalse(args.duck)
        self.assertFalse(args.duck_lane)
        self.assertIsNone(args.duck_token_file)


class HttpSource(unittest.TestCase):
    def serve(self, core, plugin=None):
        srv = agent_host.make_server(core, port=0, duck=plugin)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        return srv.server_address[1]

    def post(self, port, path, body):
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
        try:
            conn.request("POST", path, body=json.dumps(body).encode(),
                         headers={"Content-Type": "application/json"})
            r = conn.getresponse()
            return r.status, json.loads(r.read() or b"null")
        finally:
            conn.close()

    def test_http_refuses_a_duck_card_without_duck(self):
        port = self.serve(agent_host.AgentHost())
        status, body = self.post(port, "/notify", duck_card(["PRACTICE", "DONE"]))
        self.assertEqual((status, body["code"]), (422, "no_duck"))
        self.assertEqual(self.post(port, agent_host.DUCK_PATH, {"skill": "nod"})[0], 404)


if __name__ == "__main__":
    unittest.main()
