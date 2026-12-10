"""agent-host daemon (hosts/agent-host/agent_host.py), stdlib only.

Core rules run on a fake clock. HTTP tests bind 127.0.0.1 on a free port,
except the one that checks the real 127.0.0.1:8773 bind. Nothing here talks
to the bridge, BLE hardware or any robot gate: the hold sink is a stub.

Run: python3 -m unittest discover -s tests -p 'test_*.py'
"""
import errno
import http.client
import json
import logging
import math
import os
import socket
import sys
import threading
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "hosts", "agent-host"))
sys.path.insert(0, os.path.join(HERE, "..", "hosts", "python"))
import agent_host  # noqa: E402
import gestures  # noqa: E402
import send  # noqa: E402

logging.getLogger("agent-host").addHandler(logging.NullHandler())
logging.getLogger("agent-host").propagate = False

KINDS_05 = [1, 2, 3, 4, 5, 6, 7]
KINDS_06 = [1, 2, 3, 4, 5, 6, 7, 8]
HASH = "ab" * 32


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


class Out:
    """Captures every frame the host draws."""

    def __init__(self):
        self.frames = []

    def __call__(self, frames):
        self.frames.extend(frames)
        return True

    def texts(self, kind=None):
        return [f[4:].decode("utf-8") for f in self.frames if kind is None or f[0] == kind]


class Sink:
    """Stub hold sink: records calls and how many frames were drawn before each."""

    def __init__(self, out, latched=True):
        self.out, self.latched, self.calls = out, latched, []

    def __call__(self, reason):
        self.calls.append((reason, len(self.out.frames)))
        return {"hold_latched": self.latched, "is_hardware_estop": False}


def pager_req(label="abc123", ttl=30, answers="approve_deny", lines=("ls -la", "cwd:proj")):
    return agent_host.validate_prompt({
        "source": "claude-pager", "session_id": "sess-" + label, "agent_label": label,
        "title": f"RUN? {label}", "lines": list(lines), "answers": answers, "ttl_s": ttl,
        "robot": False,
    })


def robot_req(ttl=30, answers="approve_deny"):
    return agent_host.validate_prompt({
        "source": "robot", "session_id": "run-1", "agent_label": HASH[:8],
        "title": f"SIM MOVE? {HASH[:8]}", "lines": ["ok:true m:0.042", "steps 2"],
        "answers": answers, "ttl_s": ttl, "robot": True, "plan_hash": HASH,
    })


class Rig:
    """An AgentHost on a fake clock with a live sim link and fresh sensors."""

    def __init__(self, kinds=KINDS_05, latched=True, live=True):
        self.clock = Clock()
        self.out = Out()
        self.sink = Sink(self.out, latched)
        self.host = agent_host.AgentHost(output=self.out, hold_sink=self.sink, clock=self.clock,
                                         wall_clock=lambda: 1000.0)
        if live:
            self.host.on_link("live", "sim")
            self.host.on_about({"kinds": list(kinds)})
            self.idle(1.0)

    def pose(self, dur, fn, hz=25):
        n = int(round(dur * hz))
        t0 = self.clock.t
        for i in range(1, n + 1):
            self.clock.t = t0 + i / hz
            yaw, pitch = fn(i / hz)
            self.host.on_sensors(yaw, pitch)

    def idle(self, dur, hz=10):
        self.pose(dur, lambda t: (0.0, 0.0), hz)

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
        self.pose(0.6, fn)

    def double_shake(self):
        self.pose(1.5, lambda t: (20.0 * math.sin(2 * math.pi * 2.5 * t), 0.0))

    def event(self, label, kind=2):
        self.host.on_event(kind, label)


class TraceSanity(unittest.TestCase):
    """The helper traces are what the detector calls a nod and a double shake."""

    def test_helper_traces(self):
        r = Rig()
        t0 = r.clock.t
        r.nod()
        self.assertEqual(len(gestures.find_nods([s for s in r.host.samples if s[0] > t0])), 1)
        t1 = r.clock.t
        r.double_shake()
        self.assertGreaterEqual(len(gestures.find_shakes([s for s in r.host.samples if s[0] > t1])), 2)


class Bind(unittest.TestCase):
    def test_binds_127_0_0_1_8773(self):
        host = agent_host.AgentHost()
        try:
            server = agent_host.make_server(host)
        except OSError as exc:
            if exc.errno == errno.EADDRINUSE:
                self.skipTest("127.0.0.1:8773 is in use on this machine")
            raise
        try:
            self.assertEqual(server.server_address, ("127.0.0.1", 8773))
            self.assertEqual(server.socket.family, socket.AF_INET)
        finally:
            server.server_close()

    def test_refuses_any_other_address(self):
        for bad in ("0.0.0.0", "", "::", "localhost", "192.168.1.10"):
            with self.assertRaises(ValueError, msg=bad):
                agent_host.make_server(agent_host.AgentHost(), host=bad, port=0)

    def test_cli_has_no_host_or_port_flag(self):
        parser = agent_host.build_parser()
        for flag in (["--host", "0.0.0.0"], ["--port", "9999"]):
            with self.assertRaises(SystemExit):
                with open(os.devnull, "w") as devnull:
                    stderr, sys.stderr = sys.stderr, devnull
                    try:
                        parser.parse_args(flag)
                    finally:
                        sys.stderr = stderr

    def test_bridge_must_be_loopback(self):
        with self.assertRaises(ValueError):
            agent_host.BridgeOutput("http://192.168.1.5:8765")
        agent_host.BridgeOutput("http://127.0.0.1:8765")


class Validation(unittest.TestCase):
    def test_rejects_rather_than_truncates(self):
        with self.assertRaises(agent_host.RequestError) as cm:
            pager_req(lines=("x" * 22,))
        self.assertEqual(cm.exception.status, 422)

    def test_host_owns_line_4(self):
        pager_req(lines=("a", "b", "TERMINAL ALSO LIVE"))
        with self.assertRaises(agent_host.RequestError):
            pager_req(lines=("a", "b", "something else"))

    def test_title_shows_agent_label(self):
        with self.assertRaises(agent_host.RequestError):
            agent_host.validate_prompt({
                "source": "claude-pager", "session_id": "s", "agent_label": "abc123",
                "title": "RUN?", "lines": ["ls"], "answers": "approve_deny", "ttl_s": 30})

    def test_robot_flag_only_from_robot_and_needs_sim_and_hash(self):
        base = {"source": "claude-pager", "session_id": "s", "agent_label": "a1",
                "title": "SIM a1", "lines": ["x"], "answers": "approve_deny", "ttl_s": 30}
        for patch in ({"robot": True, "plan_hash": HASH},
                      {"source": "robot", "robot": True},
                      {"source": "robot", "robot": True, "plan_hash": "zz" * 32},
                      {"source": "robot", "robot": True, "plan_hash": HASH, "title": "MOVE? a1"},
                      {"source": "robot", "robot": False},
                      {"plan_hash": HASH}):
            with self.assertRaises(agent_host.RequestError, msg=patch):
                agent_host.validate_prompt(dict(base, **patch))
        agent_host.validate_prompt(dict(base, source="robot", robot=True, plan_hash=HASH))

    def test_ttl_and_answers(self):
        for ttl in (0, 10, 45, 121, True, "30"):
            with self.assertRaises(agent_host.RequestError):
                pager_req(ttl=ttl)
        with self.assertRaises(agent_host.RequestError):
            pager_req(answers="approve")

    def test_notify_rules(self):
        ok = {"source": "claude-stop", "session_id": "s", "kind": "card", "title": "DONE a1"}
        self.assertEqual(agent_host.validate_notify(ok)["slot"], 3)
        self.assertEqual(agent_host.validate_notify(
            {"source": "robot", "session_id": "r", "kind": "card", "title": "SIM DONE"})["slot"], 5)
        for bad in (dict(ok, slot=4), dict(ok, ttl_s=30), dict(ok, kind="toast"),
                    dict(ok, severity=2), dict(ok, kind="alert", slot=3),
                    dict(ok, source="robot", title="DONE"), dict(ok, lines=["x"] * 4)):
            with self.assertRaises(agent_host.RequestError, msg=bad):
                agent_host.validate_notify(bad)


class NotLive(unittest.TestCase):
    def test_no_link_is_no_decision_at_once(self):
        r = Rig(live=False)
        p = r.host.submit(pager_req())
        self.assertTrue(p.done)
        self.assertEqual(p.result["decision"], "no_decision")
        self.assertEqual(p.result["reason"], "not_live")
        self.assertFalse(p.result["shown"])
        self.assertEqual(r.out.frames, [])

    def test_link_without_sensors_is_not_live(self):
        r = Rig(live=False)
        r.host.on_link("live", "sim")
        p = r.host.submit(pager_req())
        self.assertEqual(p.result["reason"], "not_live")

    def test_notify_not_live(self):
        r = Rig(live=False)
        res = r.host.notify(agent_host.validate_notify(
            {"source": "claude-stop", "session_id": "s", "kind": "card", "title": "DONE a1"}))
        self.assertEqual(res, {"queued": False, "shown": False, "reason": "not_live"})


class Approval(unittest.TestCase):
    def test_nod_with_no_prompt_is_ignored(self):
        r = Rig()
        r.nod()
        r.idle(0.2)
        r.nod()
        p = r.host.submit(pager_req())
        r.idle(0.5)
        self.assertFalse(p.done)
        self.assertIs(r.host.visible, p)

    def test_nods_before_one_second_are_ignored(self):
        r = Rig()
        p = r.host.submit(pager_req())
        pid = p.prompt_id
        r.nod()                       # starts 0.04 s after the prompt
        r.event(f"APPROVE {pid} 1 tap")
        r.nod()
        r.idle(0.3)
        self.assertFalse(p.done, p.result)
        # Control: the same gesture after 1 s approves.
        r.idle(0.5)
        r.nod()
        r.event(f"APPROVE {pid} 2 tap")
        self.assertTrue(p.done)
        self.assertEqual(p.result["decision"], "allow")
        self.assertEqual(p.result["gesture"], "nod+tap")

    def test_nod_without_second_input_does_not_approve(self):
        r = Rig()
        p = r.host.submit(pager_req())
        r.idle(1.2)
        r.nod()
        r.idle(5.0)
        self.assertFalse(p.done, p.result)
        r.event(f"APPROVE {p.prompt_id} 1 nod")  # one input alone, still nothing
        r.idle(0.5)
        self.assertFalse(p.done, p.result)

    def test_double_nod_approves_and_clears(self):
        r = Rig()
        p = r.host.submit(pager_req())
        r.idle(1.2)
        r.nod()
        r.idle(0.3)
        r.nod()
        self.assertEqual(p.result["decision"], "allow")
        self.assertEqual(p.result["gesture"], "nod+nod")
        self.assertTrue(p.result["shown"])
        self.assertEqual(r.out.frames[-1], bytes([6, 4, 0x80, 0x04]))  # slot 4 cleared
        self.assertIsNone(r.host.visible)

    def test_event_only_nod_and_tap_approve(self):
        r = Rig()
        p = r.host.submit(pager_req())
        r.idle(1.2)
        r.event(f"APPROVE {p.prompt_id} 1 nod", kind=3)
        r.event(f"APPROVE {p.prompt_id} 2 tap")
        self.assertEqual(p.result["decision"], "allow")

    def test_deny_only_never_approves(self):
        r = Rig()
        p = r.host.submit(pager_req(answers="deny_only"))
        r.idle(1.2)
        r.nod()
        r.event(f"APPROVE {p.prompt_id} 1 tap")
        r.nod()
        r.idle(0.5)
        self.assertFalse(p.done)

    def test_deny_event(self):
        r = Rig()
        p = r.host.submit(pager_req())
        r.event(f"DENY {p.prompt_id} 1 tap")
        self.assertEqual((p.result["decision"], p.result["reason"]), ("deny", "denied"))

    def test_duplicate_seq_is_ignored(self):
        r = Rig()
        p = r.host.submit(pager_req())
        r.idle(1.2)
        r.event(f"APPROVE {p.prompt_id} 5 nod", kind=3)
        r.event(f"APPROVE {p.prompt_id} 5 tap")  # same seq within 5 s: dropped
        self.assertFalse(p.done)
        r.event(f"APPROVE {p.prompt_id} 6 tap")
        self.assertEqual(p.result["decision"], "allow")


class DecisionLog(unittest.TestCase):
    def test_every_ending_is_logged_with_who_answered(self):
        r = Rig()
        with self.assertLogs("agent-host", level="INFO") as logs, \
                self.assertLogs("agent-host.decisions", level="INFO") as dec:
            a = r.host.submit(pager_req("aaa111"))
            r.idle(1.2)
            r.nod()
            r.event(f"APPROVE {a.prompt_id} 1 tap")
            b = r.host.submit(pager_req("bbb222"))
            r.event(f"DENY {b.prompt_id} 2 tap")
            r.host.submit(pager_req("ccc333", ttl=15))
            r.idle(15.3)
            d = r.host.submit(pager_req("ddd444"))
            r.host.cancel(d)
        rows = [json.loads(x.split(":", 2)[2]) for x in dec.output]
        self.assertEqual([x["reason"] for x in rows], ["approved", "denied", "ttl", "cancelled"])
        self.assertEqual(rows[0]["decision"], "allow")
        self.assertEqual(rows[0]["gesture"], "nod+tap")
        self.assertEqual(rows[0]["line"], "ls -la")
        self.assertTrue(all("nonce" not in x for x in rows))
        self.assertTrue(all(x["at"] == 1000.0 for x in rows))
        text = "\n".join(logs.output)
        self.assertIn("APPROVED on the glasses gesture=nod+tap", text)
        self.assertIn("DENIED on the glasses", text)
        self.assertIn("timed out on the glasses", text)
        self.assertIn("answered at the terminal", text)
        self.assertIn("shown (", text)
        recent = r.host.state()["recent_decisions"]
        self.assertEqual(len(recent), 4)
        self.assertTrue(all("nonce" not in x for x in recent))

    def test_decision_log_flag_writes_json_lines(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "decisions.jsonl")
            handler = logging.FileHandler(path, encoding="utf-8")
            handler.setFormatter(logging.Formatter("%(message)s"))
            agent_host.decisions.addHandler(handler)
            agent_host.decisions.setLevel(logging.INFO)
            try:
                r = Rig()
                p = r.host.submit(pager_req())
                r.event(f"DENY {p.prompt_id} 1 tap")
            finally:
                agent_host.decisions.removeHandler(handler)
                handler.close()
            with open(path) as f:
                rows = [json.loads(x) for x in f]
        self.assertEqual([(x["decision"], x["reason"]) for x in rows], [("deny", "denied")])


class Denials(unittest.TestCase):
    def test_stale_sensors_deny_a_shown_prompt(self):
        r = Rig()
        p = r.host.submit(pager_req())
        r.idle(0.5)
        r.clock.t += 1.05
        r.host.tick()
        self.assertEqual(p.result["decision"], "deny")
        self.assertEqual(p.result["reason"], "stale_sensors")
        self.assertTrue(r.host.state()["paused"])
        self.assertIn("PAUSED\nsensors stale", r.out.texts(6))

    def test_not_stale_within_one_second(self):
        r = Rig()
        p = r.host.submit(pager_req())
        r.clock.t += 0.95
        r.host.tick()
        self.assertFalse(p.done)

    def test_ttl_denies(self):
        r = Rig()
        p = r.host.submit(pager_req(ttl=15))
        r.idle(14.8)
        self.assertFalse(p.done)
        r.idle(0.3)
        self.assertEqual((p.result["decision"], p.result["reason"]), ("deny", "ttl"))
        self.assertGreaterEqual(p.result["shown_ms"], 15000)

    def test_old_prompt_id_never_approves(self):
        r = Rig()
        a = r.host.submit(pager_req("aaa111"))
        old = a.prompt_id
        r.event(f"DENY {old} 1 tap")
        b = r.host.submit(pager_req("bbb222"))
        self.assertNotEqual(b.prompt_id, old)
        r.idle(1.2)
        r.event(f"APPROVE {old} 2 nod", kind=3)
        r.event(f"APPROVE {old} 3 tap")
        r.event(f"DENY {old} 4 tap")
        self.assertFalse(b.done, b.result)
        self.assertIs(r.host.visible, b)
        self.assertEqual(r.host.state()["rejected_events"], 3)
        r.event(f"APPROVE {b.prompt_id} 5 nod", kind=3)
        r.event(f"APPROVE {b.prompt_id} 6 tap")
        self.assertEqual(b.result["decision"], "allow")

    def test_prompt_id_not_reused_within_ttl_plus_30(self):
        r = Rig()
        a = r.host.submit(pager_req(ttl=15))
        r.event(f"DENY {a.prompt_id} 1")
        r.host.next_id = a.prompt_id  # force the counter back
        b = r.host.submit(pager_req())
        self.assertNotEqual(b.prompt_id, a.prompt_id)
        r.event(f"DENY {b.prompt_id} 2")
        r.idle(45.1)
        r.host.next_id = a.prompt_id
        c = r.host.submit(pager_req())
        self.assertEqual(c.prompt_id, a.prompt_id)

    def test_cancel_after_shown_denies(self):
        r = Rig()
        p = r.host.submit(pager_req())
        r.host.cancel(p)
        self.assertEqual((p.result["decision"], p.result["reason"]), ("deny", "cancelled"))


class Queue(unittest.TestCase):
    def test_fifo_and_n_more(self):
        r = Rig()
        a = r.host.submit(pager_req("aaa111"))
        b = r.host.submit(pager_req("bbb222"))
        c = r.host.submit(pager_req("ccc333"))
        self.assertIs(r.host.visible, a)
        self.assertEqual(r.host.state()["queue_depth"], 3)
        self.assertTrue(r.out.texts(6)[-1].endswith("TERMINAL ALSO LIVE"))
        r.event(f"DENY {a.prompt_id} 1")
        self.assertIs(r.host.visible, b)
        self.assertEqual(r.out.texts(6)[-1], "RUN? bbb222\nls -la\ncwd:proj\nTERMINAL LIVE 1 more")
        r.event(f"DENY {b.prompt_id} 2")
        self.assertIs(r.host.visible, c)
        self.assertGreater(c.prompt_id, b.prompt_id)

    def test_queued_prompt_that_never_shows_is_no_decision(self):
        r = Rig()
        a = r.host.submit(pager_req("aaa111", ttl=30))
        b = r.host.submit(pager_req("bbb222", ttl=15))
        r.idle(15.1)
        self.assertEqual((b.result["decision"], b.result["reason"]), ("no_decision", "ttl"))
        self.assertFalse(b.result["shown"])
        self.assertFalse(a.done)

    def test_queue_limit(self):
        r = Rig()
        for i in range(agent_host.MAX_QUEUE):
            r.host.submit(pager_req(f"a{i}"))
        with self.assertRaises(agent_host.QueueFull):
            r.host.submit(pager_req("over"))

    def test_notify_waits_behind_a_prompt(self):
        r = Rig()
        p = r.host.submit(pager_req())
        res = r.host.notify(agent_host.validate_notify(
            {"source": "claude-stop", "session_id": "s", "kind": "card", "title": "DONE a1"}))
        self.assertEqual(res, {"queued": True, "shown": False})
        self.assertNotIn("DONE a1", r.out.texts(6))
        r.event(f"DENY {p.prompt_id} 1")
        self.assertEqual(r.out.frames[-1][:2], bytes([6, 3]))
        self.assertEqual(r.out.texts(6)[-1], "DONE a1")

    def test_notify_alert_when_idle(self):
        r = Rig()
        res = r.host.notify(agent_host.validate_notify(
            {"source": "claude-failure", "session_id": "s", "kind": "alert", "title": "TEST FAIL",
             "lines": ["Exit code 1"], "severity": 1}))
        self.assertEqual(res, {"queued": False, "shown": True})
        f = r.out.frames[-1]
        self.assertEqual((f[0], f[1], (f[3] >> 1) & 3), (5, 0, 1))
        self.assertEqual(f[4:].decode(), "TEST FAIL | Exit code 1")


class Modes(unittest.TestCase):
    def test_kind8_when_glasses_support_it(self):
        r = Rig(kinds=KINDS_06)
        p = r.host.submit(pager_req())
        self.assertEqual(r.host.state()["prompt_mode"], "kind8")
        d = send.decode_prompt(r.out.frames[-1])
        self.assertEqual(d["prompt_id"], p.prompt_id)
        self.assertEqual(d["title"], "RUN? abc123")
        self.assertEqual(d["lines"], ["ls -la", "cwd:proj", "TERMINAL ALSO LIVE"])
        self.assertEqual(d["ttl_s"], 30)
        r.event(f"DENY {p.prompt_id} 1")
        self.assertEqual(r.out.frames[-1], bytes([8, p.prompt_id, 0x80, 0x02]))

    def test_note_on_040_glasses(self):
        r = Rig(kinds=[1, 2, 3, 4])
        r.host.submit(pager_req())
        self.assertEqual(r.out.frames[-1][0], 4)
        self.assertEqual(r.out.texts(4)[-1], "RUN? abc123: ls -la")

    def test_robot_prompt_uses_slot_5_and_says_sim(self):
        r = Rig()
        p = r.host.submit(robot_req())
        f = r.out.frames[-1]
        self.assertEqual(f[:2], bytes([6, 5]))
        self.assertEqual(f[4:].decode(), f"SIM MOVE? {HASH[:8]}\nok:true m:0.042\nsteps 2\nSIM no hardware")
        st = r.host.state()
        self.assertTrue(st["robot_session"])
        self.assertTrue(st["hold_armed"])
        self.assertFalse(st["move_in_flight"])
        r.event(f"DENY {p.prompt_id} 1")
        self.assertEqual(r.out.frames[-1], bytes([6, 5, 0x80, 0x04]))
        self.assertFalse(r.host.state()["robot_session"])

    def test_robot_kind8_footer(self):
        r = Rig(kinds=KINDS_06)
        r.host.submit(robot_req())
        self.assertEqual(send.decode_prompt(r.out.frames[-1])["lines"][2], "SIM no hardware")


class DrawnWhileAnswerable(unittest.TestCase):
    """An answer counts only while the prompt is still drawn on the glasses."""

    def card_ttl_s(self, frame):
        return {0: None, 1: 6, 2: 15, 3: 60}[(frame[3] >> 3) & 0x03]

    def test_card_fallback_ttl_covers_the_answer_window(self):
        for ttl, card_s, answer_s in ((15, 15, 15), (30, 60, 30), (60, 60, 60), (120, 60, 60)):
            for req in (pager_req(ttl=ttl), robot_req(ttl=ttl)):
                with self.subTest(ttl=ttl, robot=req["robot"]):
                    r = Rig()
                    p = r.host.submit(req)
                    f = r.out.frames[-1]
                    self.assertEqual(f[:2], bytes([6, 5 if req["robot"] else 4]))
                    self.assertEqual(self.card_ttl_s(f), card_s)
                    self.assertEqual(p.answer_s, answer_s)
                    self.assertGreaterEqual(card_s, p.answer_s)
                    r.idle(answer_s - 0.2)
                    self.assertFalse(p.done)
                    r.idle(0.4)
                    self.assertEqual((p.result["decision"], p.result["reason"]), ("deny", "ttl"))

    def test_nods_after_the_card_would_have_expired_do_not_approve(self):
        # A 120 s prompt in the Card fallback ends with its 60 s card.
        r = Rig()
        p = r.host.submit(pager_req(ttl=120))
        r.idle(60.5)
        r.nod()
        r.idle(0.3)
        r.nod()
        self.assertEqual((p.result["decision"], p.result["reason"]), ("deny", "ttl"))

    def test_note_fallback_ends_with_the_note(self):
        r = Rig(kinds=[1, 2, 3, 4])
        p = r.host.submit(pager_req(ttl=30))
        r.idle(20.2)
        self.assertEqual((p.result["decision"], p.result["reason"]), ("deny", "ttl"))

    def test_kind8_keeps_the_prompt_ttl(self):
        r = Rig(kinds=KINDS_06)
        p = r.host.submit(pager_req(ttl=120))
        r.idle(100.0)
        self.assertFalse(p.done)

    def test_hold_notices_never_replace_a_robot_prompt_card(self):
        r = Rig()
        p = r.host.submit(robot_req())
        r.idle(1.2)
        n = len(r.out.frames)
        r.double_shake()                       # no move in flight
        r.host.set_robot_state("executing")    # a move from an earlier plan
        r.idle(2.5)
        r.double_shake()                       # HOLD goes out, result card waits
        self.assertEqual(len(r.sink.calls), 1)
        slot5 = [f for f in r.out.frames[n:] if f[:2] == bytes([6, 5])]
        self.assertEqual(slot5, [], "nothing drew over the robot prompt in slot 5")
        self.assertIn("SIM HOLD NO MOVE IN FLIGHT", r.out.texts(5))
        self.assertIs(r.host.visible, p)
        r.event(f"DENY {p.prompt_id} 9")
        # The prompt is cleared, then the deferred HOLD result card is drawn.
        tail = r.out.frames[-2:]
        self.assertEqual(tail[0], bytes([6, 5, 0x80, 0x04]))
        self.assertEqual(tail[1][4:].decode(), "SIM HOLD\nCONFIRMED BY GATE\nsoftware hold,\nnot an E-stop")

    def test_one_nod_on_sensors_and_events_does_not_approve(self):
        r = Rig(kinds=KINDS_06)
        p = r.host.submit(pager_req())
        r.idle(1.5)
        r.nod()
        r.event(f"APPROVE {p.prompt_id} 0 nod", kind=3)
        r.idle(0.5)
        self.assertFalse(p.done, p.result)
        r.event(f"APPROVE {p.prompt_id} 1 tap")
        self.assertEqual((p.result["decision"], p.result["gesture"]), ("allow", "nod+tap"))


class Reconnect(unittest.TestCase):
    def test_link_loss_and_reconnect(self):
        r = Rig(kinds=KINDS_06)
        a = r.host.submit(pager_req("aaa111"))
        b = r.host.submit(pager_req("bbb222"))
        r.event(f"DENY {a.prompt_id} 1")
        c = r.host.submit(pager_req("ccc333"))
        r.host.on_link("down")
        self.assertEqual((b.result["decision"], b.result["reason"]), ("deny", "link_lost"))
        self.assertEqual((c.result["decision"], c.result["reason"]), ("no_decision", "link_lost"))
        n = len(r.out.frames)
        r.host.on_link("live", "sim")
        r.host.on_about({"kinds": KINDS_06})
        self.assertEqual(r.out.frames[n:n + 3], [bytes([8, 0, 0x80, 0x02]), bytes([6, 4, 0x80, 0x04]),
                                                 bytes([6, 5, 0x80, 0x04])])
        r.idle(1.0)
        d = r.host.submit(pager_req("ddd444"))
        self.assertEqual(d.prompt_id, 1)  # counter reset on reconnect

    def test_seq_dedupe_resets_on_reconnect(self):
        r = Rig()
        p = r.host.submit(pager_req())
        r.event(f"APPROVE {p.prompt_id} 0 tap")
        r.host.on_link("down")
        r.host.on_link("live", "sim")
        r.idle(1.0)
        q = r.host.submit(pager_req())
        r.event(f"DENY {q.prompt_id} 0")  # seq 0 again on a new connection
        self.assertEqual(q.result["reason"], "denied")


class Hold(unittest.TestCase):
    def test_shake_outside_robot_session_sends_no_hold(self):
        r = Rig()
        p = r.host.submit(pager_req())
        r.idle(1.2)
        r.double_shake()
        r.event("HOLD 0 1 long")
        r.idle(0.5)
        self.assertEqual(r.sink.calls, [])
        self.assertEqual(r.host.holds_requested, [])
        self.assertEqual([t for t in r.out.texts() if "HOLD" in t], [], "nothing about HOLD is drawn")
        self.assertFalse(p.done)  # a HOLD never answers a prompt

    def test_robot_card_without_move_in_flight_sends_no_hold(self):
        r = Rig()
        p = r.host.submit(robot_req())
        r.idle(1.2)
        r.double_shake()
        self.assertEqual(r.sink.calls, [])
        # The robot prompt holds slot 5, so the notice is an Alert, not a card.
        self.assertIn("SIM HOLD NO MOVE IN FLIGHT", r.out.texts(5))
        self.assertFalse(p.done)

    def test_double_shake_during_move_sends_hold_before_alert(self):
        r = Rig()
        r.host.set_robot_state("executing")
        r.idle(0.3)
        r.double_shake()
        self.assertEqual([c[0] for c in r.sink.calls], ["glasses_double_shake"])
        drawn_before = r.sink.calls[0][1]
        alerts = [i for i, f in enumerate(r.out.frames) if f[0] == 5]
        self.assertTrue(alerts and min(alerts) >= drawn_before, "HOLD goes out before any alert")
        self.assertEqual(r.out.texts(5)[-2:], ["HOLD SENT", "HOLD CONFIRMED"])
        self.assertIn("SIM HOLD\nCONFIRMED BY GATE\nsoftware hold,\nnot an E-stop", r.out.texts(6))
        r.idle(1.0)
        self.assertEqual(len(r.sink.calls), 1, "one gesture, one HOLD")

    def test_unconfirmed_hold(self):
        r = Rig(latched=False)
        r.host.set_robot_state("executing")
        r.event("HOLD 0 1 long")
        self.assertEqual([c[0] for c in r.sink.calls], ["glasses_long_press"])
        self.assertNotIn("HOLD CONFIRMED", r.out.texts(5))
        self.assertIn("SIM HOLD\nNOT CONFIRMED\ncheck the gate\nnot an E-stop", r.out.texts(6))

    def test_shakes_before_the_session_do_not_count(self):
        r = Rig()
        r.double_shake()
        r.host.set_robot_state("executing")
        r.idle(0.5)
        self.assertEqual(r.sink.calls, [])

    def test_link_loss_without_move_sends_no_hold(self):
        r = Rig()
        r.host.submit(robot_req())  # robot session, nothing in flight
        r.host.on_link("down")
        self.assertEqual(r.sink.calls, [])
        r2 = Rig()
        r2.host.on_link("down")
        self.assertEqual(r2.sink.calls, [])

    def test_link_loss_during_move_sends_hold(self):
        r = Rig()
        r.host.set_robot_state("executing")
        r.host.on_link("down")
        self.assertEqual([c[0] for c in r.sink.calls], ["glasses_link_lost"])

    def test_stale_sensors_during_move_send_one_hold(self):
        r = Rig()
        r.host.set_robot_state("executing")
        r.clock.t += 1.2
        r.host.tick()
        r.clock.t += 1.0
        r.host.tick()
        self.assertEqual([c[0] for c in r.sink.calls], ["glasses_sensors_stale"])

    def test_no_sink_shows_not_sent(self):
        r = Rig()
        r.host.hold_sink = None
        r.host.set_robot_state("executing")
        r.event("HOLD 0 1 triple")
        self.assertIn("HOLD NOT SENT", r.out.texts(5))

    def test_bad_state(self):
        with self.assertRaises(ValueError):
            Rig().host.set_robot_state("armed")


class Sse(unittest.TestCase):
    def test_parse_and_dispatch(self):
        stream = [
            ": connected\n", "\n",
            "event: link\n", 'data: {"state":"live","transport":"sim","t_ms":1}\n', "\n",
            "event: about\n", 'data: {"about":{"kinds":[1,2,3,4,5,6,7,8]},"t_ms":1}\n', "\n",
            "event: sensors\n", 'data: {"t_ms":1,"yaw_cd":1250,"pitch_cd":-300}\n', "\n",
            "event: event\n", 'data: {"t_ms":1,"event_kind":2,"label":"HOLD 0 1 long"}\n', "\n",
            "event: sensors\n", "data: not json\n", "\n",
        ]
        events = list(agent_host.parse_sse(stream))
        self.assertEqual([e[0] for e in events], ["link", "about", "sensors", "event", "sensors"])
        clock, out = Clock(), Out()
        host = agent_host.AgentHost(output=out, clock=clock)
        for name, data in events:
            clock.t += 0.1
            agent_host.dispatch(host, name, data)
        st = host.state()
        self.assertEqual((st["link"], st["transport"], st["prompt_mode"]), ("live", "sim", "kind8"))
        self.assertEqual(host.samples[-1][1:], (12.5, -3.0))
        self.assertEqual(out.frames[0], bytes([8, 0, 0x80, 0x02]))


# ----- HTTP --------------------------------------------------------------------

class Server:
    """agent-host on 127.0.0.1:<free port>, real clock, with a 20 Hz heartbeat."""

    def __init__(self, live=True):
        self.out = Out()
        self.host = agent_host.AgentHost(output=self.out)
        self.server = agent_host.make_server(self.host, port=0)
        self.port = self.server.server_address[1]
        self.stop = threading.Event()
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        if live:
            self.host.on_link("live", "sim")
            self.host.on_about({"kinds": KINDS_05})
            threading.Thread(target=self._beat, daemon=True).start()
            time.sleep(0.2)

    def _beat(self):
        while not self.stop.wait(0.05):
            self.host.on_sensors(0.0, 0.0)

    def close(self):
        self.stop.set()
        self.server.stopping.set()
        self.server.shutdown()
        self.server.server_close()

    def request(self, method, path, body=None, headers=None, timeout=10):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=timeout)
        try:
            h = {"Content-Type": "application/json"} if body is not None else {}
            h.update(headers or {})
            data = body if isinstance(body, (bytes, type(None))) else json.dumps(body).encode()
            conn.request(method, path, body=data, headers=h)
            resp = conn.getresponse()
            return resp.status, json.loads(resp.read().decode() or "null")
        finally:
            conn.close()

    def wait_for(self, pred, timeout=5.0):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if pred(self.host.state()):
                return True
            time.sleep(0.02)
        raise AssertionError("condition not reached")


def prompt_body(label, ttl=30):
    return {"source": "claude-pager", "session_id": "s-" + label, "agent_label": label,
            "title": f"RUN? {label}", "lines": ["ls", "cwd:proj"], "answers": "approve_deny",
            "ttl_s": ttl, "robot": False}


class Http(unittest.TestCase):
    def setUp(self):
        self.s = Server()

    def tearDown(self):
        self.s.close()

    def test_two_concurrent_long_polls_are_served_in_order(self):
        results, order = {}, []

        def post(label):
            results[label] = self.s.request("POST", "/prompt", prompt_body(label), timeout=40)
            order.append(label)

        ta = threading.Thread(target=post, args=("aaa111",))
        ta.start()
        self.s.wait_for(lambda st: st["visible_prompt"] is not None)
        tb = threading.Thread(target=post, args=("bbb222",))
        tb.start()
        self.s.wait_for(lambda st: st["queue_depth"] == 2)
        first = self.s.host.state()["visible_prompt"]
        time.sleep(1.1)
        self.s.host.on_event(3, f"APPROVE {first['prompt_id']} 1 nod")
        self.s.host.on_event(2, f"APPROVE {first['prompt_id']} 2 tap")
        ta.join(5)
        self.s.wait_for(lambda st: st["visible_prompt"] is not None and st["queue_depth"] == 1)
        second = self.s.host.state()["visible_prompt"]
        self.assertNotEqual(second["prompt_id"], first["prompt_id"])
        self.assertNotEqual(second["nonce"], first["nonce"])
        self.s.host.on_event(2, f"DENY {second['prompt_id']} 3 tap")
        tb.join(5)
        self.assertEqual(order, ["aaa111", "bbb222"])
        sa, ra = results["aaa111"]
        sb, rb = results["bbb222"]
        self.assertEqual((sa, ra["decision"], ra["reason"], ra["gesture"]), (200, "allow", "approved", "nod+tap"))
        self.assertEqual((ra["prompt_id"], ra["nonce"]), (first["prompt_id"], first["nonce"]))
        self.assertEqual((sb, rb["decision"], rb["reason"]), (200, "deny", "denied"))
        self.assertGreaterEqual(rb["queued_ms"], 1000)
        self.assertTrue(ra["shown"] and rb["shown"])

    def test_not_live_answers_at_once(self):
        s = Server(live=False)
        try:
            t0 = time.monotonic()
            status, body = s.request("POST", "/prompt", prompt_body("abc123"))
            self.assertLess(time.monotonic() - t0, 1.0)
            self.assertEqual(status, 200)
            self.assertEqual((body["decision"], body["reason"], body["shown"], body["prompt_id"]),
                             ("no_decision", "not_live", False, None))
        finally:
            s.close()

    def test_client_disconnect_denies_a_shown_prompt(self):
        sock = socket.create_connection(("127.0.0.1", self.s.port))
        body = json.dumps(prompt_body("abc123")).encode()
        sock.sendall(b"POST /prompt HTTP/1.1\r\nHost: x\r\nContent-Type: application/json\r\n"
                     + f"Content-Length: {len(body)}\r\n\r\n".encode() + body)
        self.s.wait_for(lambda st: st["visible_prompt"] is not None)
        sock.close()
        self.s.wait_for(lambda st: st["visible_prompt"] is None)
        last = self.s.host.history[-1]
        self.assertEqual((last["decision"], last["reason"]), ("deny", "cancelled"))

    def test_refusals(self):
        s = self.s
        self.assertEqual(s.request("POST", "/prompt", b"{}", {"Content-Type": "text/plain"})[0], 415)
        self.assertEqual(s.request("POST", "/notify", b"{}", {"Content-Type": "text/plain"})[0], 415)
        status, body = s.request("POST", "/prompt", prompt_body("abc123"), {"Origin": "http://evil"})
        self.assertEqual((status, body["code"]), (403, "browser_refused"))
        self.assertEqual(s.request("GET", "/state", headers={"Sec-Fetch-Site": "cross-site"})[0], 403)
        self.assertEqual(s.request("OPTIONS", "/prompt")[0], 403)
        self.assertEqual(s.request("POST", "/prompt", b"x" * 9000)[0], 413)
        self.assertEqual(s.request("POST", "/prompt", b"{nope")[0], 400)
        self.assertEqual(s.request("POST", "/prompt", b"[]")[0], 400)
        status, body = s.request("POST", "/prompt", dict(prompt_body("abc123"), lines=["y" * 22]))
        self.assertEqual((status, body["code"]), (422, "too_long"))
        self.assertEqual(s.request("POST", "/v1/hold", {})[0], 404)
        self.assertEqual(s.request("GET", "/nope")[0], 404)
        self.assertEqual(s.host.state()["queue_depth"], 0)

    def test_state_and_notify(self):
        status, st = self.s.request("GET", "/state")
        self.assertEqual(status, 200)
        for key in ("version", "link", "transport", "about", "kinds", "prompt_mode", "sensors_fresh",
                    "sensors_age_ms", "sensor_rate_hz", "queue_depth", "visible_prompt",
                    "robot_session", "move_in_flight", "hold_armed", "gate"):
            self.assertIn(key, st)
        self.assertEqual((st["link"], st["transport"], st["prompt_mode"]), ("live", "sim", "card4"))
        self.assertTrue(st["sensors_fresh"])
        self.assertGreater(st["sensor_rate_hz"], 10)
        status, res = self.s.request("POST", "/notify", {
            "source": "claude-notify", "session_id": "s", "kind": "card", "title": "CLAUDE a1",
            "lines": ["needs input"]})
        self.assertEqual((status, res), (200, {"queued": False, "shown": True}))


if __name__ == "__main__":
    unittest.main()
