"""P3 (W5): house sounds become an alert, a card or a stop, never motion.

Sound events (Events kind 1) reach duck_sound.SoundHandler through
agent-host. While a duck walk is in flight a known label stops it (robot.stop
first, then a kind 5 alert, then a slot 6 card). While the duck is idle it is
an alert and a card and nothing goes to the duck. Unknown labels do nothing.
A property test throws random labels at the handler, idle and mid-walk, and
checks that no motion verb ever came from it.

The trigger is an injected label: there is no microphone here. Every walk
runs on the in-repo fake duck.

Run: python3 -m unittest discover -s tests -p 'test_*.py'
"""
import os
import random
import re
import string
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
import duck_sound  # noqa: E402
import send  # noqa: E402
from test_agent_host import Rig  # noqa: E402
from test_duck import DuckRig, slot_texts  # noqa: E402
from test_duck_walk import WALK, WalkRig  # noqa: E402

try:
    from hypothesis import given, settings, strategies as st
except ImportError:  # stdlib fallback below
    given = None

MOTION = ("robot.move", "robot.do", "robot.look")


def alerts(out):
    """(alert_code, severity, text) for every kind 5 frame."""
    return [(f[1], (f[3] >> 1) & 0x03, f[4:].decode("utf-8")) for f in out.frames if f[0] == send.ALERT]


class Table(unittest.TestCase):
    def test_labels_and_codes(self):
        self.assertEqual(duck_sound.SOUND_CODES, {
            "doorbell": 3, "alarm": 1, "smoke_alarm": 1, "siren": 2, "knock": 4, "dog": 7,
            "loud_room": 8})
        # The codes are PROTOCOL.md kind 5's, as send.py names them.
        for label, code in duck_sound.SOUND_CODES.items():
            name = send.ALERT_CODE_NAMES[code]
            self.assertEqual(name, "alarm" if label == "smoke_alarm" else label)

    def test_normalize(self):
        self.assertEqual(duck_sound.normalize(" Smoke alarm "), "smoke_alarm")
        self.assertEqual(duck_sound.normalize("LOUD-ROOM"), "loud_room")
        for junk in ("", "   ", "door bell!", "doorbell;rm", None, 3, "dog\n"):
            self.assertNotIn(duck_sound.normalize(junk), ("doorbell",))

    def test_every_card_line_fits_the_hud(self):
        for label in duck_sound.SOUND_CODES:
            for tier in ("PRACTICE", "REAL"):
                seen = []
                h = duck_sound.SoundHandler(stop=lambda r: {"sent": True}, notify=seen.append,
                                            in_flight=lambda: True, tier=tier)
                h(label)
                h2 = duck_sound.SoundHandler(stop=lambda r: {"sent": False, "error": "lane_blocked"},
                                             notify=seen.append, in_flight=lambda: True, tier=tier)
                h2(label)
                h3 = duck_sound.SoundHandler(stop=None, notify=seen.append,
                                             in_flight=lambda: False, tier=tier)
                h3(label)
                for f in seen:
                    for row in [f["title"]] + f["lines"]:
                        self.assertLessEqual(len(row), agent_host.LINE_MAX, row)
                    agent_host.validate_notify(dict(f, source="duck", session_id="duck"))


class Idle(unittest.TestCase):
    def test_idle_doorbell_is_an_alert_and_a_card_and_no_duck_call(self):
        dr = DuckRig()
        dr.r.event("doorbell", kind=1)
        self.assertEqual(dr.duck.log, [])
        self.assertIn((3, 2, "DOORBELL | PRACTICE | duck idle"), alerts(dr.r.out))
        self.assertEqual(slot_texts(dr.r.out, 6),
                         ["HEARD: doorbell\nPRACTICE\nnothing sent to duck\nsound never moves it"])

    def test_alarm_is_critical(self):
        dr = DuckRig()
        dr.r.event("smoke alarm", kind=1)
        self.assertEqual(alerts(dr.r.out)[-1][:2], (1, 3))
        self.assertEqual(dr.duck.log, [])

    def test_junk_label_does_nothing(self):
        dr = DuckRig()
        n = len(dr.r.out.frames)
        for junk in ("cat", "door", "doorbell2", "x" * 48, "ALARM!!", "relax", "robot.move"):
            dr.r.event(junk, kind=1)
        self.assertEqual(dr.r.out.frames[n:], [])
        self.assertEqual(dr.duck.log, [])
        self.assertEqual(len(dr.plugin.sound.ignored), 7)

    def test_same_label_twice_in_two_seconds_is_one_sound(self):
        dr = DuckRig()
        dr.r.event("dog", kind=1)
        dr.r.idle(0.5)
        dr.r.event("dog", kind=1)
        self.assertEqual(len([a for a in alerts(dr.r.out) if a[0] == 7]), 1)
        dr.r.idle(2.0)
        dr.r.event("dog", kind=1)
        self.assertEqual(len([a for a in alerts(dr.r.out) if a[0] == 7]), 2)

    def test_without_duck_sound_is_still_dropped(self):
        r = Rig()
        n = len(r.out.frames)
        r.event("doorbell", kind=1)
        self.assertEqual(r.out.frames[n:], [])
        self.assertEqual(r.host.sounds_ignored, 1)


class Prompts(unittest.TestCase):
    def test_a_sound_never_answers_a_prompt(self):
        w = WalkRig()
        w.start()
        v = w.card()
        w.r.idle(1.2)
        for label in ("doorbell", "knock", "dog", "APPROVE %d 1 tap" % v.prompt_id, "nod"):
            w.host.on_event(1, label)
        self.assertIs(w.host.visible, v)  # still up, unanswered
        self.assertEqual(w.methods(), ["robot.subscribe"])
        w.host.cancel(v)
        w.worker.join(10)
        self.assertEqual(w.outcome["status"], "denied")
        self.assertNotIn("robot.move", w.methods())

    def test_a_sound_never_creates_a_prompt(self):
        dr = DuckRig()
        for label in duck_sound.SOUND_CODES:
            dr.r.idle(2.5)
            dr.r.event(label, kind=1)
            self.assertIsNone(dr.r.host.visible)
            self.assertEqual(len(dr.r.host.queue), 0)


class MidWalk(unittest.TestCase):
    def test_doorbell_mid_walk_stops_first_then_alert_then_card(self):
        w = WalkRig()
        marks = {}

        def ring():
            marks["log"], marks["frames"] = len(w.duck.log), len(w.out.frames)
            w.host.on_event(1, "doorbell")
        w.at(1.0, ring)
        out = w.walk()
        after = [e["method"] for e in w.duck.log[marks["log"]:]]
        self.assertEqual(after[0], "robot.stop")  # the next duck call after the sound
        self.assertNotIn("robot.move", after)
        frames = w.out.frames[marks["frames"]:]
        self.assertEqual((frames[0][0], frames[0][1]), (send.ALERT, 3))  # then the alert, code 3
        cards = [f[4:].decode() for f in frames if f[0] == send.CARD and f[1] == 6]
        self.assertEqual(cards[0], "STOP SENT: doorbell\nPRACTICE\nnot confirmed yet\npick the duck up")
        self.assertEqual(cards[-1], "STOPPED: doorbell\nPRACTICE\nresume: new card\nneeds dbl tap")
        self.assertEqual((out["status"], out["ended_by"], out["stop_confirmed"]),
                         ("stopped", "sound:doorbell", True))
        self.assertEqual(out["resume"], {"walk": {"distance_m": 0.2, "speed_mps": 0.1}})

    def test_resuming_needs_a_fresh_double_tap(self):
        w = WalkRig()
        w.at(1.0, lambda: w.host.on_event(1, "doorbell"))
        out = w.walk()
        moves_before = w.methods().count("robot.move")
        # The agent proposes the rest. Nothing moves until the wearer double taps the new card.
        w.walk_t0 = None
        w.start(out["resume"])
        v = w.card()
        w.r.idle(1.5)
        w.host.on_event(1, "doorbell")  # a sound on the new card answers nothing
        self.assertIs(w.host.visible, v)
        self.assertEqual(w.methods().count("robot.move"), moves_before)
        w.ev(f"APPROVE {v.prompt_id} {{seq}} nod", kind=3)
        w.ev(f"APPROVE {v.prompt_id} {{seq}} tap")
        w.worker.join(20)
        self.assertEqual(w.outcome["status"], "done")
        self.assertEqual(w.methods().count("robot.move"), moves_before + 8)

    def test_alarm_mid_walk_is_a_critical_alert(self):
        w = WalkRig()
        w.at(0.5, lambda: w.host.on_event(1, "alarm"))
        w.walk()
        self.assertIn((1, 3, "ALARM | PRACTICE | DUCK STOP SENT"), alerts(w.out))

    def test_a_429_on_the_sound_stop_is_lane_blocked(self):
        w = WalkRig()

        def block_and_ring():
            w.duck.script.lane_429(at=w.clock() - w.duck.born)
            w.host.on_event(1, "knock")
        w.at(1.0, block_and_ring)
        out = w.walk()
        self.assertEqual(out["status"], "lane_blocked")
        self.assertIn("LANE BLOCKED\nPRACTICE\nheard knock\npick the duck up", w.cards())
        self.assertTrue(all("STOPPED" not in c for c in w.cards()))


def _check_labels(test, labels, mid_walk):
    """Feeds labels to a live host; asserts the sound handler never sent a motion verb."""
    w = WalkRig()
    calls = []
    # Wrap the target so every call says where it came from.
    for name in ("call", "move", "stop"):
        orig = getattr(w.target, name)

        def wrapped(*a, _orig=orig, _name=name, **k):
            calls.append((_name, a[0] if a else None, _from_sound()))
            return _orig(*a, **k)
        setattr(w.target, name, wrapped)
    if mid_walk:
        def burst():
            for label in labels:
                w.host.on_event(1, label)
        w.at(0.5, burst)
        w.walk({"walk": {"distance_m": 0.1, "speed_mps": 0.1}})
    else:
        for label in labels:
            w.host.on_event(1, label)
    from_sound = [c for c in calls if c[2]]
    for kind, verb, _ in from_sound:
        # stop() is call("robot.stop") underneath; nothing else may come from a sound.
        test.assertIn((kind, verb), (("stop", None), ("call", "robot.stop")))
    test.assertEqual(sum(1 for c in calls if c[0] == "move" and c[2]), 0)
    known = any(duck_sound.normalize(x) in duck_sound.SOUND_CODES for x in labels)
    if mid_walk and known:
        test.assertTrue(any(c[0] == "stop" for c in from_sound), "a known sound mid-walk sent no stop")
    if not mid_walk:
        test.assertEqual(calls, [])  # idle: nothing at all reaches the duck
    test.assertIsNone(w.host.visible)


def _from_sound():
    f = sys._getframe(1)
    while f is not None:
        if os.path.basename(f.f_code.co_filename) == "duck_sound.py":
            return True
        f = f.f_back
    return False


def _random_labels(rng, n):
    known = list(duck_sound.SOUND_CODES) + ["Smoke alarm", "LOUD ROOM", "Door-bell"]
    alphabet = string.ascii_letters + string.digits + " _-.!;é"
    out = []
    for _ in range(n):
        if rng.random() < 0.3:
            out.append(rng.choice(known))
        else:
            out.append("".join(rng.choice(alphabet) for _ in range(rng.randint(0, 20))))
    return out


class Property(unittest.TestCase):
    """Whatever the label, idle or mid-walk: the sound handler sends no motion verb."""

    def test_seeded_random_labels(self):
        rng = random.Random(20261210)
        labels = _random_labels(rng, 1000)
        for i in range(0, 1000, 250):
            with self.subTest(chunk=i):
                _check_labels(self, labels[i:i + 250], mid_walk=False)
                _check_labels(self, labels[i:i + 250], mid_walk=True)

    if given is not None:
        @settings(max_examples=50, deadline=None)
        @given(st.lists(st.text(max_size=20), max_size=30))
        def test_hypothesis_labels(self, labels):
            labels = [x for x in labels if len(x.encode("utf-8")) <= 48]
            _check_labels(self, labels, mid_walk=False)
            _check_labels(self, labels, mid_walk=True)


class Source(unittest.TestCase):
    """duck_sound.py cannot name anything that moves the duck."""

    MOTION_NAMES = re.compile(
        r"robot\.(move|do|look|head|sound|relax|shutdown)|(^|[^A-Za-z_])(move|walk|propose|submit|"
        r"skill|target|DuckPlugin|PracticeTarget|LaneTarget|MockTarget)([^A-Za-z_]|$)|"
        r"(^|\s)(import|from)\s+(duck|agent_host|fake_duck)(\s|$)")

    def test_no_motion_name_in_the_handler(self):
        with open(os.path.join(AGENT_HOST_DIR, "duck_sound.py"), encoding="utf-8") as f:
            src = f.read()
        hits = [m.group(0) for m in self.MOTION_NAMES.finditer(src)]
        self.assertEqual(hits, [])

    def test_the_grep_can_fail(self):
        for bad in ("x.move(1)", "import duck", "from duck import walk", "robot.do", "target.call",
                    "self.target"):
            self.assertIsNotNone(self.MOTION_NAMES.search(bad), bad)
        for ok in ("robot.stop", "removed", "skillet_free"):
            self.assertIsNone(self.MOTION_NAMES.search(ok), ok)

    def test_handler_holds_only_stop_notify_and_a_predicate(self):
        h = duck_sound.SoundHandler(stop=lambda r: None, notify=lambda f: None,
                                    in_flight=lambda: False, tier="PRACTICE")
        callables = {k for k, v in vars(h).items() if callable(v)}
        self.assertEqual(callables, {"_stop", "_notify", "_in_flight", "clock"})


if __name__ == "__main__":
    unittest.main()
