"""P5 (W7): the duck glance card in slot 6.

duck.DuckPlugin.status_tick() runs on a fake clock against the in-repo fake
duck, whose script makes things happen on cue the way duckbatch's practice
duck fixtures do: a fall, a lift, a battery drop, a dropped lane and a 429.
The tests check the exact card and alert text, STALE frames, that nothing
from before a lane loss survives it, the 21-character rows, the 30 s health
poll, and that the card never says the duck is safe.

Run: python3 -m unittest discover -s tests -p 'test_*.py'
"""
import inspect
import os
import re
import sys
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
import send  # noqa: E402
from test_agent_host import KINDS_05, Rig  # noqa: E402

SAFE = re.compile(r"(?i)safe(?!ty)")  # 'safety' is robotd's field name, not a claim


class StatusRig:
    def __init__(self, target=None):
        self.r = Rig(kinds=KINDS_05)
        self.duck = fake_duck.FakeDuck(clock=self.r.clock)
        self.target = target if target is not None else duck.PracticeTarget(self.duck)
        self.plugin = duck.DuckPlugin(self.r.host, self.target, wall_clock=lambda: 1765400000.0,
                                      clock=self.r.clock, sleep=lambda dt: self.r.idle(dt, hz=20)).attach()

    def rel(self):
        return self.r.clock() - self.duck.born

    def tick(self, every=1.0, times=1):
        rows = None
        for _ in range(times):
            rows = self.plugin.status_tick()
            self.r.idle(every, hz=10)
        return rows

    def cards(self):
        return [f for f in self.r.out.frames if f[0] == send.CARD and f[1] == agent_host.SLOT_DUCK]

    def card_texts(self):
        return [f[4:].decode("utf-8") for f in self.cards()]

    def alerts(self):
        return [(f[1], (f[3] >> 1) & 3, f[4:].decode("utf-8")) for f in self.r.out.frames
                if f[0] == send.ALERT]

    def health_calls(self):
        return [e["t"] for e in self.duck.log if e["method"] == "robot.health"]


class Card(unittest.TestCase):
    def test_standing_card(self):
        s = StatusRig()
        rows = s.plugin.status_tick()
        self.assertEqual(rows, ["DUCK: standing", "PRACTICE  bat 64%", "lane ok  age 0.0s",
                                "stop: reachable"])
        f = s.cards()[-1]
        self.assertEqual(f[4:].decode(), "\n".join(rows))
        self.assertTrue(f[3] & 0x02, "glance_only")
        self.assertEqual((f[3] >> 3) & 0x03, 2, "TTL 15 s")
        self.assertEqual(s.duck.methods(), ["robot.subscribe", "robot.health"])

    def test_real_tier_card_is_marked_real(self):
        s = StatusRig()
        s.r.host.duck_tier, s.r.host.duck_target = "REAL", "real"

        class Real(duck.PracticeTarget):
            name = "real"
        s.plugin.target = Real(s.duck)
        rows = s.plugin.status_tick()
        self.assertEqual(rows[1], "REAL  bat 64%")
        self.assertEqual(s.card_texts()[-1].split("\n")[1], "REAL  bat 64%")

    def test_fall_alert_and_card(self):
        s = StatusRig()
        s.tick()
        s.duck.script.fallen(at=s.rel())
        rows = s.tick(times=3)
        self.assertEqual(rows[0], "DUCK: fell")
        fell = [a for a in s.alerts() if a[2].startswith("DUCK FELL")]
        self.assertEqual(fell, [(0, 3, "DUCK FELL | PRACTICE | fell")])  # once, code 0, critical

    def test_lift_alert_and_card_and_set_down(self):
        s = StatusRig()
        s.tick()
        s.duck.script.picked_up(at=s.rel(), until=s.rel() + 3.0)
        rows = s.tick()
        self.assertEqual(rows[0], "DUCK: lifted")
        self.assertIn((0, 3, "DUCK LIFTED | PRACTICE | lifted"), s.alerts())
        rows = s.tick(times=4)
        self.assertEqual(rows[0], "DUCK: standing")
        s.duck.script.picked_up(at=s.rel())
        s.tick()
        self.assertEqual(len([a for a in s.alerts() if "LIFTED" in a[2]]), 2)

    def test_limp_shows_on_the_card(self):
        s = StatusRig()
        s.duck.script.limp(at=0.0)
        self.assertEqual(s.tick()[0], "DUCK: limp")

    def test_battery_drop_shows_at_the_next_poll_with_no_low_wording(self):
        s = StatusRig()
        s.tick()
        s.duck.script.battery_drop(at=s.rel(), to_volts=6.9, to_percent=8.0)
        rows = s.tick(times=5)
        self.assertEqual(rows[1], "PRACTICE  bat 64%")  # health is polled at most every 30 s
        rows = s.tick(times=30)
        self.assertEqual(rows[1], "PRACTICE  bat 8%")
        for text in s.card_texts():
            self.assertNotIn("low", text.lower())

    def test_lane_drop_blanks_every_old_value(self):
        s = StatusRig()
        s.tick(times=2)
        s.duck.script.lane_drop(at=s.rel())
        rows = s.tick()
        self.assertEqual(rows, ["LANE LOST: no stop", "PRACTICE", "no answer", "pick the duck up"])
        last = s.card_texts()[-1]
        self.assertEqual(last, "\n".join(rows))
        for old in ("ok", "bat", "64", "standing", "reachable", "age"):
            self.assertNotIn(old, last)

    def test_429_is_lane_lost(self):
        s = StatusRig()
        s.tick()
        s.duck.script.lane_429(at=s.rel())
        rows = s.tick()
        self.assertEqual(rows, ["LANE LOST: no stop", "PRACTICE", "429: lane blocked", "pick the duck up"])
        self.assertNotIn("ok", s.card_texts()[-1])

    def test_429_found_by_the_health_poll(self):
        # A target that cannot see its lane state: the 429 shows up on the poll.
        class Blind(duck.PracticeTarget):
            def lane_state(self):
                return "unknown"
        s = StatusRig()
        s.plugin.target = Blind(s.duck)
        s.duck.script.lane_429(at=0.0)
        self.assertEqual(s.plugin.status_tick()[0], "LANE LOST: no stop")

    def test_after_the_lane_comes_back_the_battery_is_read_again(self):
        s = StatusRig()
        s.tick()
        s.duck.script.lane_drop(at=s.rel(), until=s.rel() + 5.0)
        s.duck.script.battery_drop(at=s.rel(), to_volts=7.2, to_percent=40.0)
        s.tick(times=3)
        rows = s.tick(times=4)
        self.assertEqual(rows[1], "PRACTICE  bat 40%")  # a fresh poll, not the 64% from before
        self.assertEqual(rows[0], "DUCK: standing")

    def test_no_old_battery_after_a_loss_even_if_the_next_read_fails(self):
        s = StatusRig()
        s.tick()
        s.duck.script.lane_drop(at=s.rel(), until=s.rel() + 2.0)
        self.assertEqual(s.tick()[0], "LANE LOST: no stop")
        real = s.duck.call

        def no_health(method, params=None):
            if method == "robot.health":
                raise RuntimeError("robot.health is not something the practice duck does")
            return real(method, params)
        s.duck.call = no_health
        rows = s.tick(times=3)
        self.assertEqual(rows[0], "DUCK: standing")  # the lane is back
        self.assertEqual(rows[1], "PRACTICE  bat --")

    def test_stale_frame_shows_stale(self):
        s = StatusRig()
        s.tick()
        s.duck.stall_frames = True
        s.r.idle(3.5, hz=10)
        rows = s.plugin.status_tick()
        self.assertEqual(rows[0], "DUCK: STALE")
        self.assertEqual(rows[2], "lane ok  age 4.5s")
        self.assertEqual(rows[3], "stop: cannot confirm")
        self.assertEqual(s.card_texts()[-1].split("\n")[0], "DUCK: STALE")

    def test_no_frame_yet_is_stale(self):
        s = StatusRig()
        s.duck.call = lambda m, p=None: {} if m == "robot.subscribe" else fake_duck.FakeDuck.call(
            s.duck, m, p)
        rows = s.plugin.status_tick()
        self.assertEqual(rows[0], "DUCK: STALE")
        self.assertEqual(rows[2], "lane ok  no frame")


class Timing(unittest.TestCase):
    def test_health_is_polled_at_most_every_30_s(self):
        s = StatusRig()
        s.tick(every=1.0, times=95)
        calls = s.health_calls()
        self.assertEqual(len(calls), 4)
        for a, b in zip(calls, calls[1:]):
            self.assertGreaterEqual(b - a, duck.HEALTH_POLL_S - 1e-9)

    def test_card_is_redrawn_before_its_ttl(self):
        s = StatusRig()
        drawn = []
        for _ in range(40):
            before = len(s.cards())
            s.plugin.status_tick()
            if len(s.cards()) > before:
                drawn.append(s.r.clock())
            s.r.idle(1.0, hz=10)
        self.assertGreaterEqual(len(drawn), 4)
        for a, b in zip(drawn, drawn[1:]):
            self.assertLess(b - a, duck.STATUS_TTL_S)

    def test_not_drawn_over_a_prompt_or_a_fresh_result(self):
        s = StatusRig()
        s.plugin._card("DUCK: nod", ["PRACTICE", "DONE"])
        n = len(s.cards())
        s.tick(times=5)
        self.assertEqual(len(s.cards()), n)  # a result card is read first
        s.tick(times=12)
        self.assertGreater(len(s.cards()), n)
        s.r.host.visible = object()
        n = len(s.cards())
        s.r.clock.t += 11
        s.plugin.status_tick()
        self.assertEqual(len(s.cards()), n)
        s.r.host.visible = None


class Words(unittest.TestCase):
    def all_rows(self):
        out = []
        for tier in ("PRACTICE", "REAL"):
            s = StatusRig()
            if tier == "REAL":
                class Real(duck.PracticeTarget):
                    name = "real"
                s.plugin.target = Real(s.duck)
            for lane in ("ok", "blocked", "down", "unknown"):
                for state, age in ((None, None), ({"safety": {}}, 0.4), ({"safety": {}}, 12.3),
                                   ({"safety": {"fallen": True}}, 1.0),
                                   ({"safety": {"picked_up": True}}, 2.0),
                                   ({"safety": {"limp": True}}, 999.0)):
                    for bat in (None, 0, 9, 100):
                        s.plugin._battery = bat
                        out.append(s.plugin.glance_rows(lane, state, age))
        return out

    def test_every_row_is_21_characters_or_fewer(self):
        for rows in self.all_rows():
            self.assertEqual(len(rows), 4)
            for row in rows:
                self.assertLessEqual(len(row), 21, row)
            agent_host.validate_notify({"source": "duck", "session_id": "duck", "kind": "card",
                                        "slot": 6, "title": rows[0], "lines": rows[1:],
                                        "ttl_s": 15, "glance": True})

    def test_the_card_never_says_safe(self):
        for rows in self.all_rows():
            for row in rows:
                self.assertIsNone(SAFE.search(row), row)
        src = inspect.getsource(duck.DuckPlugin.glance_rows)
        strings = re.findall(r'"([^"]*)"', src)
        self.assertEqual([x for x in strings if SAFE.search(x)], [])

    def test_the_safe_grep_can_fail(self):
        for bad in ("safe", "SAFE to go", "lane safe", "unsafe"):
            self.assertIsNotNone(SAFE.search(bad), bad)
        for ok in ("safety", "robot.state safety block"):
            self.assertIsNone(SAFE.search(ok), ok)


if __name__ == "__main__":
    unittest.main()
