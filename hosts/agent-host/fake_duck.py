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

The operator can load duckbatch's wander practice duck instead, from a path
given with `--duck-practice PATH`. This file is the fallback, so agent-host
never needs duckbatch or duck-studio to run or to test.
"""
import copy
import threading
import time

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


def skill_names(skills=SKILLS):
    return [s["name"] for s in skills["skills"]] + list(skills["built_in"])


class FakeDuck:
    """call / notify / latest, the same three methods as duckbatch's PracticeDuck."""

    def __init__(self, clock=time.monotonic):
        self.clock = clock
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
        known = method in ("robot.skills", "robot.do", "robot.look", "robot.stop",
                           "robot.health", "robot.subscribe", "robot.mode")
        self._record("call", method, params, now, refused=not known)
        if not known:
            raise RuntimeError(f"{method} is not something the practice duck does")
        if method == "robot.skills":
            return copy.deepcopy(SKILLS)
        if method == "robot.health":
            return copy.deepcopy(HEALTH)
        if method == "robot.subscribe":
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
        if method != "robot.state":
            return None, None
        now = self.clock()
        return self.state(now), now

    def close(self):
        self.closed = True

    # ----- model -----------------------------------------------------------------

    def applied(self, now=None):
        """The twist the duck acts on: zero once the last one is DEADMAN_S stale."""
        now = self.clock() if now is None else now
        with self._lock:
            if self.twist_at is None or now - self.twist_at > DEADMAN_S:
                return (0.0, 0.0, 0.0)
            return self.twist

    def state(self, now=None):
        now = self.clock() if now is None else now
        return {"t": now, "movement": {"requested": list(self.twist),
                                       "applied": list(self.applied(now)), "limited_by": []},
                "head": list(self.head), "policy": self.mode,
                "safety": {"fallen": False, "limp": False, "picked_up": False}}

    def methods(self, kind=None):
        """Method names in the order they were asked, optionally one kind only."""
        return [e["method"] for e in self.log if kind is None or e["kind"] == kind]

    def _record(self, kind, method, params, now, refused):
        with self._lock:
            self.log.append({"n": len(self.log) + 1, "t": now, "kind": kind,
                             "method": method, "params": params, "refused": refused})
