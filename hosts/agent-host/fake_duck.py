"""fake_duck.py: a small in-process duck for duck.py's practice target and its tests.

Stdlib only. It is not a simulator. It answers the verbs duck.py may send, in
the shapes robotd uses on the wire (transcribed in duck-studio's
bridge/mock-robotd.py), and keeps one ordered log of everything it was asked,
so a test can say "robot.stop was the next call after the HOLD".

Two behaviours are modelled because the duck flow depends on them:

- **The 500 ms deadman.** A `robot.move` twist counts only while it is at most
  `DEADMAN_S` old, as robotd's deadman has it. `applied(now)` reads zero once
  the last twist is stale, and `robot.stop` zeroes it at once.
- **Refusals.** Any verb this duck does not do raises RuntimeError with the
  same words duckbatch's practice duck uses ("... is not something the
  practice duck does"), so a leak of a verb outside duck.py's allowlist fails
  loudly in a test instead of passing silently.
- **A script.** `Script` makes things happen on cue, with the same method
  names as duckbatch's wander/fixtures.py: a fall, a lift, a limp policy, a
  battery running down, a lane that drops and a lane that answers 429. A
  dropped lane raises `LaneDropped` on a call, answers False to a move and
  carries no state back; a 429 answers a falsy `LaneBlocked` value. Lifted or
  limp, the legs do not walk whatever the twist says.
- **State frames.** After `robot.subscribe`, `latest("robot.state")` answers
  a frame and the time it arrived. `stall_frames = True` stops new frames
  (the last one ages), as a quiet lane does.

The operator can load duckbatch's wander practice duck instead, from a path
given with `--duck-practice PATH`. This file is the fallback, so agent-host
never needs duckbatch or duck-studio to run or to test.
"""
import copy
import threading
import time
from dataclasses import dataclass

DEADMAN_S = 0.5

# A nod-like skill for the glasses flow. The name is UNVERIFIED for a stock
# duck: duck.py always reads the real list from robot.skills before a card.
NOD_SKILL = "nod"

# SkillsResult shape (robotd `robot.skills`): configured skills, then built-ins.
SKILLS = {
    "skills": [
        {"name": NOD_SKILL, "path": "nod.onnx", "duration": 1, "command": [0, 0, 0],
         "chain": False, "unwind": [0, 0, 0], "unwind_s": 0},
        {"name": "kick_left", "path": "ball_kick_left.onnx", "duration": 0.5,
         "command": [0, 0, 0], "chain": False, "unwind": [0, 0, 0], "unwind_s": 0},
        {"name": "kick_right", "path": "ball_kick_right.onnx", "duration": 0.5,
         "command": [0, 0, 0], "chain": False, "unwind": [0, 0, 0], "unwind_s": 0},
    ],
    "built_in": ["ground_pick", "sit_toggle"],
}

HEALTH = {"healthy": True, "degraded": False,
          "battery": {"volts": 7.9, "percent": 64.0},
          "bus": {"consecutive_errors": 0, "startup_failures": 0}}

SUBSCRIBE = {"accepted": True, "walk": "alpha_walking.onnx", "stand": "alpha_stand.onnx",
             "skills": [s["name"] for s in SKILLS["skills"]] + list(SKILLS["built_in"])}


START_VOLTS, START_PERCENT = 7.9, 64.0
FLAGS = ("fallen", "picked_up", "limp")
LANE_FAILURES = ("lane_drop", "lane_429")


class LaneDropped(ConnectionError):
    """The lane to this duck is gone, as a scripted lane_drop has it."""


@dataclass(frozen=True)
class LaneBlocked:
    """A 429 on the lane: falsy, so a caller that only checks truth still sees a refusal."""
    method: str
    retry_after_s: float = None
    status: int = 429

    def __bool__(self):
        return False


@dataclass(frozen=True)
class Event:
    kind: str
    at: float
    until: float = None
    volts: float = None
    percent: float = None
    over_s: float = 0.0

    def active(self, t):
        return t >= self.at and (self.until is None or t < self.until)


class Script:
    """Events on the duck's own clock, in seconds after the duck was made."""

    def __init__(self):
        self.events = []

    def _add(self, event):
        self.events.append(event)
        return self

    def fallen(self, at):
        return self._add(Event("fallen", at))

    def picked_up(self, at, until=None):
        return self._add(Event("picked_up", at, until))

    def limp(self, at, until=None):
        return self._add(Event("limp", at, until))

    def battery_drop(self, at, to_volts, to_percent, over_s=0.0):
        return self._add(Event("battery", at, None, to_volts, to_percent, over_s))

    def lane_drop(self, at, until=None):
        return self._add(Event("lane_drop", at, until))

    def lane_429(self, at, until=None):
        return self._add(Event("lane_429", at, until))

    def flag(self, kind, t):
        return any(e.kind == kind and e.active(t) for e in self.events)

    def lane(self, t):
        live = [e for e in self.events if e.kind in LANE_FAILURES and e.active(t)]
        live.sort(key=lambda e: LANE_FAILURES.index(e.kind))
        return live[0] if live else None

    def battery(self, t):
        volts, percent = START_VOLTS, START_PERCENT
        for e in self.events:
            if e.kind != "battery" or t < e.at:
                continue
            k = 1.0 if e.over_s <= 0 else min(1.0, (t - e.at) / e.over_s)
            volts += k * (e.volts - volts)
            percent += k * (e.percent - percent)
        return round(volts, 3), round(percent, 2)


def skill_names(skills=SKILLS):
    return [s["name"] for s in skills["skills"]] + list(skills["built_in"])


class FakeDuck:
    """call / notify / latest, the same three methods as duckbatch's PracticeDuck."""

    def __init__(self, clock=time.monotonic, script=None):
        self.clock = clock
        self.script = script or Script()
        self.born = clock()
        self.subscribed = False
        self.stall_frames = False
        self._frame = None  # (state, arrived)
        self._lock = threading.Lock()
        self.log = []  # ordered: {"n", "t", "kind": "call"|"notify", "method", "params", "refused"}
        self.twist = (0.0, 0.0, 0.0)
        self.twist_at = None
        self.mode = "walk"
        self.head = [0.0, 0.0, 0.0, 0.0]
        self.played = []
        self.closed = False

    # ----- the three Lane methods ----------------------------------------------

    def call(self, method, params=None):
        params = dict(params or {})
        now = self.clock()
        lane = self.script.lane(now - self.born)
        if lane is not None:
            self._record("call", method, params, now, refused=False, outcome=lane.kind)
            if lane.kind == "lane_drop":
                raise LaneDropped(f"{method}: the lane to the practice duck dropped")
            return LaneBlocked(method)
        known = method in ("robot.skills", "robot.do", "robot.look", "robot.stop",
                           "robot.health", "robot.subscribe", "robot.mode")
        self._record("call", method, params, now, refused=not known)
        if not known:
            raise RuntimeError(f"{method} is not something the practice duck does")
        if method == "robot.skills":
            return copy.deepcopy(SKILLS)
        if method == "robot.health":
            out = copy.deepcopy(HEALTH)
            volts, percent = self.script.battery(now - self.born)
            out["battery"] = {"volts": volts, "percent": percent}
            out["healthy"] = not self.script.flag("fallen", now - self.born)
            return out
        if method == "robot.subscribe":
            self.subscribed = True
            return copy.deepcopy(SUBSCRIBE)
        if method == "robot.mode":
            return {"mode": self.mode}
        if method == "robot.stop":
            with self._lock:
                self.twist, self.twist_at = (0.0, 0.0, 0.0), now
            return None
        if method == "robot.look":
            self.head = [float(params.get(k, 0.0)) for k in
                         ("neck_pitch", "head_pitch", "head_yaw", "head_roll")]
            return {"accepted": True}
        # robot.do
        name = params.get("skill")
        if name not in skill_names():
            return {"accepted": False, "reason": f"no skill named {name!r}"}
        self.played.append(name)
        return {"accepted": True}

    def notify(self, method, params):
        params = dict(params or {})
        now = self.clock()
        lane = self.script.lane(now - self.born)
        if lane is not None:
            self._record("notify", method, params, now, refused=False, outcome=lane.kind)
            return False if lane.kind == "lane_drop" else LaneBlocked(method)
        known = method == "robot.move"
        self._record("notify", method, params, now, refused=not known)
        if not known:
            raise RuntimeError(f"{method} is not something the practice duck does")
        with self._lock:
            self.twist = (float(params.get("vx", 0.0)), float(params.get("vy", 0.0)),
                          float(params.get("vyaw", 0.0)))
            self.twist_at = now
        return True

    def latest(self, method):
        """The last robot.state frame and when it arrived, as a lane's latest() answers."""
        if method != "robot.state":
            return None, None
        now = self.clock()
        lane = self.script.lane(now - self.born)
        dropped = lane is not None and lane.kind == "lane_drop"
        with self._lock:
            if self.subscribed and not self.stall_frames and not dropped:
                self._frame = (None, now)
            frame = self._frame
        if frame is None:
            return None, None
        if frame[0] is None:
            frame = (self.state(frame[1]), frame[1])
            with self._lock:
                self._frame = frame
        return frame

    def close(self):
        self.closed = True

    # ----- model -----------------------------------------------------------------

    def applied(self, now=None):
        """The twist the duck acts on: zero once the last one is DEADMAN_S stale."""
        now = self.clock() if now is None else now
        rel = now - self.born
        if self.script.flag("picked_up", rel) or self.script.flag("limp", rel) \
                or self.script.flag("fallen", rel):
            return (0.0, 0.0, 0.0)  # lifted, limp or down: the legs do not walk
        with self._lock:
            if self.twist_at is None or now - self.twist_at > DEADMAN_S:
                return (0.0, 0.0, 0.0)
            return self.twist

    def state(self, now=None):
        now = self.clock() if now is None else now
        rel = now - self.born
        volts, percent = self.script.battery(rel)
        return {"t": now, "movement": {"requested": list(self.twist),
                                       "applied": list(self.applied(now)), "limited_by": []},
                "head": list(self.head), "policy": self.mode,
                "safety": {k: self.script.flag(k, rel) for k in FLAGS},
                "battery": {"volts": volts, "percent": percent}}

    def methods(self, kind=None):
        """Method names in the order they were asked, optionally one kind only."""
        return [e["method"] for e in self.log if kind is None or e["kind"] == kind]

    def _record(self, kind, method, params, now, refused, outcome="ok"):
        with self._lock:
            self.log.append({"n": len(self.log) + 1, "t": now, "kind": kind, "method": method,
                             "params": params, "refused": refused,
                             "outcome": "refused" if refused else outcome})
