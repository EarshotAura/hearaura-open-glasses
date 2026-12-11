"""P4 (W6): a short capped walk, a swipe up HOLD that sends robot.stop, an
honest stop read-back, and the stops that come from lost glasses.

Every walk here runs on the in-repo fake duck (the practice target) or, for
the killed-host case, on a fake robotd socket in this process with the host
in a child process. No real duck, lane, token or robot-gate is involved.

The fake clock moves only when the walk sleeps; each sleep also feeds the
glasses' liveness (head pose samples, or G2 heartbeats) and runs whatever a
test scheduled at that walk time.

Run: python3 -m unittest discover -s tests -p 'test_*.py'
"""
import json
import os
import signal
import subprocess
import sys
import textwrap
import threading
import time
import unittest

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
from test_duck import PEER, FakeRendezvous, FakeRobotd, slot_texts  # noqa: E402

WALK = {"walk": {"distance_m": 0.3, "speed_mps": 0.1}}
STEP = 0.05


class WalkRig:
    """A fake-clock agent-host, the fake duck, and a plugin whose sleep feeds the glasses."""

    def __init__(self, heartbeat=False, target=None, beat_s=0.5):
        self.heartbeat = heartbeat
        self.beat_s = beat_s
        self.r = Rig(kinds=KINDS_05, live=not heartbeat)
        self.host, self.clock, self.out = self.r.host, self.r.clock, self.r.out
        self.live = True  # False: the glasses stop sending (sensors or heartbeats)
        self._last_beat = None
        self.schedule = []  # (walk time, fn), run once each
        self.walk_t0 = None
        self.duck = None
        if heartbeat:
            self.host.on_link("live", "g2")
            self.host.on_about({"kinds": KINDS_05, "motion": False})
            self.feed(1.0)
        self.duck = fake_duck.FakeDuck(clock=self.clock)
        self.target = target if target is not None else duck.PracticeTarget(self.duck)
        self.seq = 500
        self.plugin = duck.DuckPlugin(self.host, self.target, wall_clock=lambda: 1765400000.0,
                                      max_wait_s=5.0, clock=self.clock, sleep=self.feed).attach()
        self.worker = None
        self.outcome = None
        self.marks = {}

    # time
    def feed(self, dt):
        for _ in range(max(1, int(round(dt / STEP)))):
            self.clock.t += STEP
            if self.live:
                if not self.heartbeat:
                    self.host.on_sensors(0.0, 0.0)
                elif self._last_beat is None or self.clock.t - self._last_beat >= self.beat_s - 1e-9:
                    self._last_beat = self.clock.t
                    self.host.on_heartbeat()
            self._due()

    def _due(self):
        if self.walk_t0 is None:
            if self.duck is None:
                return
            moves = [e for e in self.duck.log if e["method"] == "robot.move"]
            if not moves:
                return
            self.walk_t0 = moves[0]["t"]
        rel = self.clock.t - self.walk_t0
        for item in list(self.schedule):
            if item[0] <= rel + 1e-9:
                self.schedule.remove(item)
                item[1]()

    def at(self, t, fn):
        self.schedule.append((t, fn))

    # the wearer
    def ev(self, label, kind=2):
        self.seq += 1
        self.host.on_event(kind, label.replace("{seq}", str(self.seq)))

    def swipe_up(self):
        self.marks["hold"] = len(self.out.frames)
        self.marks["hold_log"] = len(self.duck.log)
        self.ev("HOLD 0 {seq} swipe")

    def start(self, body=WALK):
        def run():
            self.outcome = self.plugin.propose(body)
        self.worker = threading.Thread(target=run, daemon=True)
        self.worker.start()

    def card(self, timeout=5.0):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            v = self.host.visible
            if v is not None and v.req["source"] == "duck":
                return v
            time.sleep(0.01)
        raise AssertionError("no duck card")

    def approve(self):
        v = self.card()
        if self.heartbeat:
            self.feed(1.2)
        else:
            self.r.idle(1.2)
        self.ev(f"APPROVE {v.prompt_id} {{seq}} nod", kind=3)
        self.ev(f"APPROVE {v.prompt_id} {{seq}} tap")

    def walk(self, body=WALK):
        self.start(body)
        self.approve()
        self.worker.join(20)
        assert not self.worker.is_alive()
        return self.outcome

    # reading back
    def methods(self):
        return [e["method"] for e in self.duck.log]

    def after_stop(self):
        """Duck log entries after the first robot.stop."""
        i = self.methods().index("robot.stop")
        return self.duck.log[i + 1:]

    def cards(self):
        return slot_texts(self.out, agent_host.SLOT_DUCK)


class Walk(unittest.TestCase):
    def test_full_walk_is_ticks_then_stop_then_stopped(self):
        w = WalkRig()
        out = w.walk()
        self.assertEqual((out["status"], out["stop_confirmed"]), ("done", True))
        m = w.methods()
        self.assertEqual(m[0], "robot.subscribe")
        self.assertEqual(m[1:], ["robot.move"] * 12 + ["robot.stop"])
        for e in w.duck.log[1:13]:
            self.assertEqual(e["params"], {"vx": 0.1, "vy": 0.0, "vyaw": 0.0})
        self.assertEqual(w.cards()[0], "DUCK: walk 0.30m 3.0s\nPRACTICE  no gate\ndbl tap=go\nswipe dn=no")
        self.assertIn("WALKING 0.0s\nPRACTICE\nswipe up=STOP", w.cards())
        self.assertEqual(w.cards()[-1], "WALK DONE\nPRACTICE\nSTOPPED")
        self.assertEqual(w.duck.applied(), (0.0, 0.0, 0.0))
        self.assertEqual(out["walk"], {"distance_m": 0.3, "speed_mps": 0.1})

    def test_ticks_are_4_hz(self):
        w = WalkRig()
        w.walk({"walk": {"distance_m": 0.1, "speed_mps": 0.1}})
        ts = [e["t"] for e in w.duck.log if e["method"] == "robot.move"]
        self.assertEqual(len(ts), 4)
        for a, b in zip(ts, ts[1:]):
            self.assertAlmostEqual(b - a, 0.25, places=6)

    def test_swipe_up_at_1s_sends_stop_next_and_no_move_after(self):
        w = WalkRig()
        w.at(1.0, w.swipe_up)
        out = w.walk()
        self.assertEqual((out["status"], out["stop_confirmed"]), ("stopped", True))
        self.assertEqual(out["ended_by"], "glasses_swipe_up")
        after_hold = [e["method"] for e in w.duck.log[w.marks["hold_log"]:]]
        self.assertEqual(after_hold[0], "robot.stop")  # the next call after the HOLD
        self.assertNotIn("robot.move", after_hold)
        self.assertNotIn("robot.move", [e["method"] for e in w.after_stop()])
        self.assertEqual(w.methods().count("robot.move"), 4)  # 0, 0.25, 0.5, 0.75
        self.assertNotIn("relax", json.dumps(w.duck.log))
        # STOP SENT is the very next slot 6 card after the HOLD, then STOPPED.
        later = [f[4:].decode() for f in w.out.frames[w.marks["hold"]:] if f[0] == 6 and f[1] == 6]
        self.assertEqual(later[0], "STOP SENT\nPRACTICE\nnot confirmed yet\npick the duck up")
        self.assertEqual(later[-1], "STOPPED\nPRACTICE\nby HOLD")
        alerts = [f[4:].decode() for f in w.out.frames[w.marks["hold"]:] if f[0] == 5]
        self.assertEqual(alerts[0], "DUCK STOP SENT")

    def test_stop_without_a_fresh_frame_is_not_confirmed(self):
        w = WalkRig()

        def stall_then_hold():
            w.duck.stall_frames = True  # nothing newer than the stop will arrive
            w.swipe_up()
        w.at(1.0, stall_then_hold)
        out = w.walk()
        self.assertEqual((out["status"], out["stop_confirmed"]), ("stopped", False))
        self.assertEqual(w.cards()[-1], "STOP NOT CONFIRMED\nPRACTICE\nby HOLD\npick the duck up")
        self.assertNotIn("STOPPED\nPRACTICE\nby HOLD", w.cards())

    def test_stop_with_the_duck_still_moving_is_not_confirmed(self):
        w = WalkRig()
        real_call = w.duck.call

        def ignore_stop(method, params=None):
            if method == "robot.stop":
                w.duck._record("call", method, dict(params or {}), w.clock(), refused=False)
                return None  # answered, but the twist is left as it was
            return real_call(method, params)
        w.duck.call = ignore_stop
        w.at(1.0, w.swipe_up)
        # Keep the twist fresh so the deadman does not zero it during the read-back.
        w.at(1.1, lambda: w.duck.notify("robot.move", {"vx": 0.1}))
        w.at(1.5, lambda: w.duck.notify("robot.move", {"vx": 0.1}))
        w.at(1.9, lambda: w.duck.notify("robot.move", {"vx": 0.1}))
        out = w.walk()
        self.assertFalse(out["stop_confirmed"])
        self.assertEqual(w.cards()[-1], "STOP NOT CONFIRMED\nPRACTICE\nby HOLD\npick the duck up")

    def test_a_429_shows_lane_blocked_and_never_stopped(self):
        w = WalkRig()
        w.at(1.0, lambda: w.duck.script.lane_429(at=w.clock() - w.duck.born))
        out = w.walk()
        self.assertEqual((out["status"], out["stop_confirmed"]), ("lane_blocked", False))
        self.assertEqual(w.cards()[-1], "LANE BLOCKED\nPRACTICE\nstop not confirmed\npick the duck up")
        i = w.cards().index(w.cards()[-1])
        for c in w.cards()[i:]:
            self.assertNotIn("STOPPED", c)
        blocked = [e for e in w.duck.log if e["outcome"] == "lane_429"]
        self.assertEqual([e["method"] for e in blocked], ["robot.move", "robot.stop"])

    def test_a_429_on_the_hold_itself_shows_lane_blocked(self):
        w = WalkRig()

        def block_then_hold():
            w.duck.script.lane_429(at=w.clock() - w.duck.born)
            w.swipe_up()
        w.at(1.0, block_then_hold)
        out = w.walk()
        self.assertEqual(out["status"], "lane_blocked")
        later = [f[4:].decode() for f in w.out.frames[w.marks["hold"]:] if f[0] == 6 and f[1] == 6]
        self.assertEqual(later[0], "LANE BLOCKED\nPRACTICE\nstop not sent\npick the duck up")
        self.assertTrue(all("STOPPED" not in c for c in later))

    def test_picked_up_ends_the_walk(self):
        w = WalkRig()
        w.at(1.0, lambda: w.duck.script.picked_up(at=w.clock() - w.duck.born))
        out = w.walk()
        self.assertEqual((out["status"], out["ended_by"]), ("ended", "picked_up"))
        self.assertEqual(w.cards()[-1], "WALK ENDED: lifted\nPRACTICE\nSTOPPED")
        self.assertNotIn("robot.move", [e["method"] for e in w.after_stop()])
        self.assertEqual(w.methods().count("robot.move"), 4)

    def test_fallen_and_limp_end_the_walk(self):
        for kind, word in (("fallen", "fell"), ("limp", "limp")):
            with self.subTest(kind=kind):
                w = WalkRig()
                w.at(0.5, lambda w=w, kind=kind: getattr(w.duck.script, kind)(at=w.clock() - w.duck.born))
                out = w.walk()
                self.assertEqual(out["ended_by"], kind)
                self.assertTrue(w.cards()[-1].startswith(f"WALK ENDED: {word}\nPRACTICE"))

    def test_a_dropped_lane_ends_the_walk_as_not_sent(self):
        w = WalkRig()
        w.at(1.0, lambda: w.duck.script.lane_drop(at=w.clock() - w.duck.born))
        out = w.walk()
        self.assertEqual((out["status"], out["stop_confirmed"]), ("error", False))
        self.assertEqual(w.cards()[-1], "STOP NOT SENT\nPRACTICE\nlane_down\npick the duck up")


class LostGlasses(unittest.TestCase):
    def test_dropped_g2_heartbeat_sends_a_stop(self):
        w = WalkRig(heartbeat=True)
        w.at(0.5, lambda: setattr(w, "live", False))
        out = w.walk()
        self.assertEqual(out["status"], "stopped")
        self.assertEqual(out["ended_by"], "glasses_sensors_stale")
        self.assertIn("glasses_sensors_stale", w.host.holds_requested)
        self.assertIn("robot.stop", w.methods())
        self.assertNotIn("robot.move", [e["method"] for e in w.after_stop()])
        self.assertLess(w.methods().count("robot.move"), 12)

    def test_g2_heartbeat_drop_stops_within_the_documented_bound(self):
        # At the G2's own heartbeat rate the stale limit is 1.0 s, and the
        # walk checks every 0.25 s: robot.stop goes out at most 1.25 s after
        # the glasses go quiet (the README's real-duck step 15 says so).
        sys.path.insert(0, os.path.join(ROOT, "hosts", "even-g2"))
        import g2_bridge
        for off in (0.25, 0.5, 1.0):
            with self.subTest(off=off):
                w = WalkRig(heartbeat=True, beat_s=g2_bridge.HEARTBEAT_S)
                w.at(off, lambda w=w: setattr(w, "live", False))
                out = w.walk()
                self.assertEqual(out["ended_by"], "glasses_sensors_stale")
                stop = next(e for e in w.duck.log if e["method"] == "robot.stop")
                self.assertLessEqual(stop["t"] - w.walk_t0 - off, 1.25 + 1e-6)
                moves = w.methods().count("robot.move")
                self.assertLessEqual(moves, round(off * duck.WALK_HZ) + 5)
                self.assertNotIn("robot.move", [e["method"] for e in w.after_stop()])

    def test_link_lost_sends_a_stop(self):
        w = WalkRig()
        w.at(1.0, lambda: w.host.on_link("down"))
        out = w.walk()
        self.assertEqual(out["ended_by"], "glasses_link_lost")
        self.assertNotIn("robot.move", [e["method"] for e in w.after_stop()])

    def test_host_killed_mid_walk_deadman_zeroes_motion(self):
        # The duck lives in this process behind a fake robotd socket; the host
        # walks it from a child process, which is then killed without a stop.
        d = fake_duck.FakeDuck()
        fake = FakeRobotd(duck=d)
        self.addCleanup(fake.close)
        child = textwrap.dedent(f"""
            import sys, threading, time
            sys.path.insert(0, {AGENT_HOST_DIR!r})
            sys.path.insert(0, {os.path.join(ROOT, "hosts", "python")!r})
            import agent_host, duck
            core = agent_host.AgentHost()
            core.on_link("live", "sim")
            core.on_about({{"kinds": [1, 2, 3, 4, 5, 6, 7]}})
            def feed():
                while True:
                    core.on_sensors(0.0, 0.0)
                    time.sleep(0.05)
            threading.Thread(target=feed, daemon=True).start()
            time.sleep(0.3)
            plugin = duck.DuckPlugin(core, duck.MockTarget({fake.path!r})).attach()
            plan = duck.validate_plan({{"walk": {{"distance_m": 0.3, "speed_mps": 0.1}}}})
            plugin._walk("DUCK: walk", plan, {{}})
        """)
        p = subprocess.Popen([sys.executable, "-c", child], stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL)
        self.addCleanup(lambda: p.poll() is None and p.kill())
        end = time.monotonic() + 10
        while time.monotonic() < end and d.methods().count("robot.move") < 3:
            time.sleep(0.01)
        self.assertGreaterEqual(d.methods().count("robot.move"), 3, "the child never walked")
        self.assertEqual(d.applied(), (0.1, 0.0, 0.0))
        os.kill(p.pid, signal.SIGKILL)
        p.wait(5)
        time.sleep(fake_duck.DEADMAN_S + 0.2)
        self.assertEqual(d.applied(), (0.0, 0.0, 0.0))
        self.assertNotIn("robot.stop", d.methods())  # the deadman did it, not a stop


class Caps(unittest.TestCase):
    BAD = [
        {"walk": {"distance_m": 0.31, "speed_mps": 0.1}},
        {"walk": {"distance_m": 0.3, "speed_mps": 0.11}},
        {"walk": {"distance_m": 0.3, "speed_mps": 0.05}},  # 6 s
        {"walk": {"distance_m": 0.0, "speed_mps": 0.1}},
        {"walk": {"distance_m": -0.1, "speed_mps": 0.1}},
        {"walk": {"distance_m": 0.1, "speed_mps": -0.1}},
        {"walk": {"distance_m": 0.1, "speed_mps": 0}},
        {"walk": {"distance_m": True, "speed_mps": 0.1}},
        {"walk": {"distance_m": "0.1", "speed_mps": 0.1}},
        {"walk": {"distance_m": float("nan"), "speed_mps": 0.1}},
        {"walk": {"distance_m": 0.1, "speed_mps": 0.1, "vyaw": 0.5}},
        {"walk": {"distance_m": 0.1}},
        {"walk": [0.1, 0.1]},
        {"walk": {"distance_m": 0.1, "speed_mps": 0.1}, "skill": "nod"},
        {},
    ]

    def test_the_caps(self):
        self.assertEqual((duck.WALK_MAX_SPEED_MPS, duck.WALK_MAX_S, duck.WALK_MAX_DISTANCE_M),
                         (0.10, 3.0, 0.30))
        self.assertEqual(duck.WALK_HZ, 4)

    def test_over_the_caps_is_refused_before_the_card(self):
        w = WalkRig()
        for body in self.BAD:
            with self.subTest(body=body), self.assertRaises(duck.PlanError):
                w.plugin.propose(body)
        self.assertEqual(w.duck.log, [])
        self.assertEqual(w.cards(), [])
        self.assertIsNone(w.host.visible)

    def test_at_the_caps_is_accepted(self):
        p = duck.validate_plan({"walk": {"distance_m": 0.3, "speed_mps": 0.1}})
        self.assertEqual(p.kind, "walk")
        self.assertAlmostEqual(p.duration_s, 3.0)
        self.assertLessEqual(len(p.title()), 21)

    def test_walk_bytes_are_hashed(self):
        p = duck.validate_plan(WALK)
        self.assertEqual(duck.plan_bytes(p), b'{"walk":{"distance_m":0.3,"speed_mps":0.1}}')


class LaneWalk(unittest.TestCase):
    def setUp(self):
        import tempfile
        self.rv = FakeRendezvous()
        self.addCleanup(self.rv.close)
        fake_lane_api.SERVER_URL = self.rv.url
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.token_file = os.path.join(self.tmp.name, "lane.token")
        with open(self.token_file, "w", encoding="utf-8") as f:
            f.write("made-up-test-value\n")

    def test_real_walk_refused_without_the_walk_flag_before_the_card(self):
        t = duck.LaneTarget(fake_lane_api, self.token_file, PEER)
        w = WalkRig(target=t)
        with self.assertRaises(duck.PlanError) as cm:
            w.plugin.propose(WALK)
        self.assertIn("--duck-allow-walk", str(cm.exception))
        self.assertEqual(self.rv.requests, [])
        self.assertEqual(w.cards(), [])

    def test_real_walk_429_shows_lane_blocked(self):
        t = duck.LaneTarget(fake_lane_api, self.token_file, PEER, allow_walk=True)
        w = WalkRig(target=t)
        w.walk_t0 = w.clock()  # the fake rendezvous keeps no duck log; time the walk from approval

        def block():
            self.rv.reply_429 = True
        w.at(2.2, block)  # approval takes about 1.2 s of fake time
        w.start()
        w.approve()
        w.worker.join(20)
        out = w.outcome
        self.assertEqual(out["status"], "lane_blocked")
        self.assertEqual(w.cards()[-1], "LANE BLOCKED\nREAL\nstop not confirmed\npick the duck up")
        paths = [r["path"] for r in self.rv.requests]
        self.assertIn("/move", paths)
        self.assertEqual(paths[-1], "/stop")  # stop_now still tried once
        self.assertNotIn("/move", paths[paths.index("/stop"):])


if __name__ == "__main__":
    unittest.main()
