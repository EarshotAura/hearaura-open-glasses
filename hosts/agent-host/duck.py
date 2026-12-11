#!/usr/bin/env python3
"""duck.py: the agent-host plugin that asks the wearer before a Microduck acts.

Stdlib only. agent_host.py loads it with `--duck`. It sits next to robot.py
(the Bob arm, SIM through robot-gate) and shares nothing with it: the duck
has no gate, so every duck card says `no gate`.

**Verbs.** One fixed allowlist, ALLOWED_VERBS. Every other verb is refused
before any I/O: no socket, no lane call, no log line on the duck. The verbs
that cut power, swap the walking model, change skills, touch the account,
wipe the map or reach the duck's own OS are not on it and never will be.

**Targets.** One duck at a time, through one of three backends:

- `practice` (the default): an in-process duck. With `--duck-practice PATH`
  it loads duckbatch's wander practice duck from that path (practice.py, or
  the folder that holds it); without one it uses fake_duck.py from this
  folder. Nothing here needs duckbatch or duck-studio installed.
- `mock`: duck-studio's bridge/mock-robotd.py on a Unix socket the operator
  names with `--duck-mock PATH`. JSON-RPC lines, nothing simulated.
- `lane`: a real duck through the rendezvous control lane. It turns on only
  with `--duck-lane`, `--duck-lane-lib PATH` and `--duck-token-file PATH`.
  This module never reads the token file: it checks that the path is a file
  and hands the path to the lane library, which reads it.

Cards on the glasses carry a tier word: `PRACTICE` for the practice and mock
targets, `REAL` only for the lane. agent-host refuses a duck card without
one, and refuses `REAL` unless the lane target is attached.

**Stop.** hold() is agent-host's hold sink for the duck. It sends
`robot.stop` and nothing else, through the one stop path (_send_stop) that
the walk, the sound handler and the HOLD all share: once it has started, no
`robot.move` goes out. robot.stop zeroes the walking command and the duck
stays standing. The flow that owns the action then reads the duck back:
`STOPPED` only when a robot.state frame newer than the stop shows it still
within 1 s, otherwise `STOP NOT CONFIRMED` / `pick the duck up`, and
`LANE BLOCKED` (never a stop claim) after any 429. It is a software
command: no PL or SIL credit, not an emergency stop.

**A short walk.** `{"walk": {"distance_m", "speed_mps"}}`, straight ahead,
at most WALK_MAX_SPEED_MPS, WALK_MAX_S and WALK_MAX_DISTANCE_M; over a cap is
refused before any card. After approval: robot.move at WALK_HZ, then
robot.stop. It ends early on a HOLD, a sound, stale glasses, a lost link,
or a fall, lift or limp in the duck's state. On the lane it needs
`--duck-allow-walk`.

**Sounds** go to duck_sound.py, which is given the stop path and the HUD
and nothing that moves the duck. **The glance card** (status_tick) shows
posture, battery, lane and frame age in slot 6.

**One skill (POST /duck/plan).** A plan is `{"skill": NAME}` and nothing
else: no move, no target. The flow reads `robot.skills` and refuses a name
the duck does not list before any card. It freezes the bytes `robot.do`
will carry, hashes them here (sha256, there is no gate to do it), and shows
`DUCK: NAME` / `PRACTICE  no gate` / `dbl tap=go` / `swipe dn=no` in card
slot 6. An approval counts only after the card has been up for 1 s. Approve
sends exactly one `robot.do` with the frozen bytes, after checking them
against the hash on the card, and the card goes SENT, then PLAYING. robot.do
answers as soon as the duck accepts the skill, and the skill keeps playing
after that, so the flow stays in flight for the skill's own length
(`duration` plus `unwind_s` from robot.skills, SKILL_DEFAULT_S for a
built-in or a skill with no length). A HOLD or a sound in that time sends
robot.stop. The card then says `STOP SENT` / `skill may finish` /
`pick the duck up`: a stop zeroes the walking twist, and a skill animation
may play to its end, so a skill is never shown as STOPPED. With no stop the
card ends at DONE. A deny, a timeout or anything else shows
`DENIED, nothing sent`.
"""
import hashlib
import importlib.util
import json
import math
import pathlib
import re
import secrets
import socket
import sys
import threading
import time

import agent_host
import duck_sound

# ----- verbs ----------------------------------------------------------------------

ALLOWED_VERBS = frozenset({
    "robot.skills", "robot.do", "robot.look", "robot.move",
    "robot.stop", "robot.health", "robot.subscribe", "robot.mode",
})
NOTIFY_VERBS = frozenset({"robot.move"})  # continuous: sent as a notification, no answer

TIERS = ("PRACTICE", "REAL")
TARGET_TIER = {"practice": "PRACTICE", "mock": "PRACTICE", "real": "REAL"}

# The client name the lane library puts in its User-Agent (Pollen asked
# third-party clients of the rendezvous to name themselves).
CLIENT = "hearaura-open-glasses agent-host/" + agent_host.VERSION + " (duck.py)"
SKILL_RE = re.compile(r"^[a-z][a-z0-9_]{0,14}$")  # "DUCK: " + 15 = 21, the HUD row
CARD_TTL_S = 30
RESULT_TTL_S = 15
CALL_TIMEOUT_S = 3.0
PLAN_KEYS = frozenset({"skill", "walk"})
WALK_KEYS = frozenset({"distance_m", "speed_mps"})

# Walking caps. Hard constants, under both robot-gate envelopes for the duck
# (0.20 m/s in the conservative facts table). Forward only.
WALK_MAX_SPEED_MPS = 0.10
WALK_MAX_S = 3.0
WALK_MAX_DISTANCE_M = 0.30
WALK_HZ = 4  # robot.move ticks per second; robotd's deadman zeroes a twist after 0.5 s

# Stop confirmation: a robot.state frame newer than the stop, with the applied
# twist at about zero, within STOP_CONFIRM_S.
STOP_CONFIRM_S = 1.0
STOP_POLL_S = 0.1
STILL_MPS = 0.03
STILL_RAD_S = 0.1

# The glance card (slot 6, glance_only).
HEALTH_POLL_S = 30.0  # robot.health at most this often: the lane's notification budget is small
STATUS_PERIOD_S = 1.0
STATUS_TTL_S = 15
STATUS_REFRESH_S = 10.0  # redrawn before its 15 s TTL runs out
STALE_S = 3.0
SUBSCRIBE_HZ = 2

NOT_A_SKILL = ("not a skill this", "duck knows")
# A skill keeps playing after robot.do answers. The flow stays in flight
# (HOLD and sounds send robot.stop) for its duration + unwind_s, plus a
# margin, or SKILL_DEFAULT_S when the duck gives no length (built-ins such as
# ground_pick and sit_toggle). Capped so a bad number cannot hold the flow.
SKILL_DEFAULT_S = 6.0
SKILL_MARGIN_S = 0.5
SKILL_MAX_S = 15.0
SKILL_POLL_S = 0.1
SKILL_STOP_ROWS = ("STOP SENT", "skill may finish", "pick the duck up")
DENIED_LINE = "DENIED, nothing sent"
STOP_SENT_ROWS = ("STOP SENT", "not confirmed yet", "pick the duck up")
PICK_UP = "pick the duck up"
FLAG_WORD = {"fallen": "fell", "picked_up": "lifted", "limp": "limp"}
FLAG_ALERT = {"fallen": "DUCK FELL", "picked_up": "DUCK LIFTED"}


class DuckError(Exception):
    """A duck call failed. `code` is short enough to draw on the HUD."""

    def __init__(self, code, message=""):
        super().__init__(message or code)
        self.code = code


class VerbRefused(DuckError):
    def __init__(self, verb):
        super().__init__("verb_refused", f"{verb!r} is not a verb agent-host sends to a duck")


class PlanError(ValueError):
    pass


def check_verb(verb):
    """Raises VerbRefused for anything off the allowlist. Called before any I/O."""
    if not isinstance(verb, str) or verb not in ALLOWED_VERBS:
        raise VerbRefused(verb)
    return verb


# ----- targets -------------------------------------------------------------------

def _refusal(res, verb):
    """A lane's falsy refusal value (LaneBlocked on a 429, LaneDown) becomes a DuckError."""
    kind = type(res).__name__
    if kind == "LaneBlocked":
        raise DuckError("lane_blocked", f"{verb}: the lane answered 429; nothing more is sent")
    if kind == "LaneDown":
        raise DuckError("lane_down", f"{verb}: {res}")
    return res


def still(state):
    """True when a robot.state frame shows the duck's applied twist at (about) zero."""
    try:
        vx, vy, vyaw = (float(x) for x in state["movement"]["applied"][:3])
    except (KeyError, TypeError, ValueError):
        return False
    return abs(vx) <= STILL_MPS and abs(vy) <= STILL_MPS and abs(vyaw) <= STILL_RAD_S


class DuckTarget:
    """One duck. Subclasses do the I/O in _call / _notify; this class owns the allowlist."""

    name = "practice"
    can_walk = True

    @property
    def tier(self):
        return TARGET_TIER[self.name]

    def call(self, verb, params=None):
        check_verb(verb)
        if verb in NOTIFY_VERBS:
            raise DuckError("use_move", f"{verb} is a notification; use move()")
        return self._call(verb, dict(params or {}))

    def move(self, vx, vy, vyaw):
        check_verb("robot.move")
        return self._notify("robot.move", {"vx": float(vx), "vy": float(vy), "vyaw": float(vyaw)})

    def stop(self):
        return self.call("robot.stop")

    def state_frame(self):
        """(last robot.state frame, its age in seconds), or (None, None). No I/O."""
        return None, None

    def lane_state(self):
        """"ok", "blocked" (a 429), "down" or "unknown". No I/O."""
        return "unknown"

    def close(self):
        pass

    def _call(self, verb, params):  # pragma: no cover - abstract
        raise NotImplementedError

    def _notify(self, verb, params):  # pragma: no cover - abstract
        raise NotImplementedError


def _module_from(path, filename, what):
    """Imports `filename` from an operator-given file or folder path.

    The folder is on sys.path while it loads, so the file's own imports of
    its neighbours (wander's practice.py imports fixtures.py) resolve.
    """
    p = pathlib.Path(path)
    if p.is_dir():
        p = p / filename
    if p.name != filename or not p.is_file():
        raise ValueError(f"{what}: {path} is not {filename} or a folder that holds it")
    spec = importlib.util.spec_from_file_location("duck_ext_" + p.stem, str(p))
    if spec is None or spec.loader is None:
        raise ValueError(f"{what}: cannot load {p.name}")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod  # dataclasses look their module up here
    folder = str(p.resolve().parent)
    sys.path.insert(0, folder)
    try:
        spec.loader.exec_module(mod)
    except BaseException:
        sys.modules.pop(spec.name, None)
        raise
    finally:
        try:
            sys.path.remove(folder)
        except ValueError:
            pass
    return mod


def load_practice_duck(path=None):
    """duckbatch's wander practice duck from `path`, or the in-repo fake duck."""
    if not path:
        import fake_duck
        return fake_duck.FakeDuck()
    mod = _module_from(path, "practice.py", "--duck-practice")
    if not hasattr(mod, "PracticeDuck"):
        raise ValueError("--duck-practice: practice.py has no PracticeDuck")
    return mod.PracticeDuck()


class PracticeTarget(DuckTarget):
    """An in-process duck with call / notify / latest (duckbatch PracticeDuck or fake_duck.FakeDuck).

    A scripted lane failure on the practice duck reads here the way the real
    lane's does: a dropped lane is `lane_down`, a 429 is `lane_blocked`.
    """

    name = "practice"

    def __init__(self, duck=None):
        self.duck = duck if duck is not None else load_practice_duck(None)

    def _call(self, verb, params):
        try:
            res = self.duck.call(verb, params)
        except RuntimeError as exc:
            raise DuckError("refused", str(exc)) from exc
        except ConnectionError as exc:
            raise DuckError("lane_down", str(exc)) from exc
        return _refusal(res, verb)

    def _notify(self, verb, params):
        try:
            res = self.duck.notify(verb, params)
        except RuntimeError as exc:
            raise DuckError("refused", str(exc)) from exc
        _refusal(res, verb)
        if res is False:
            raise DuckError("lane_down", f"{verb}: the lane to the practice duck dropped")
        return True

    def _now(self):
        clock = getattr(self.duck, "clock", None)
        return clock() if callable(clock) else time.monotonic()

    def state_frame(self):
        latest = getattr(self.duck, "latest", None)
        if latest is None:
            return None, None
        state, at = latest("robot.state")
        if not isinstance(state, dict) or at is None:
            return None, None
        return state, max(0.0, self._now() - at)

    def lane_state(self):
        script, born = getattr(self.duck, "script", None), getattr(self.duck, "born", None)
        if script is None or born is None or not hasattr(script, "lane"):
            return "ok"
        ev = script.lane(self._now() - born)
        if ev is None:
            return "ok"
        return "down" if ev.kind == "lane_drop" else "blocked"

    def close(self):
        close = getattr(self.duck, "close", None)
        if close is not None:
            close()


class MockTarget(DuckTarget):
    """mock-robotd.py on a Unix socket: one JSON-RPC line out, one line back.

    One connection per message, so no robot.state frame comes back here:
    on the mock a stop is never shown as confirmed. The lock covers only the
    request id: a robot.stop opens its own connection and never waits behind
    a robot.do that is still waiting for its answer.
    """

    name = "mock"

    def __init__(self, socket_path, timeout=CALL_TIMEOUT_S):
        if not isinstance(socket_path, str) or not socket_path:
            raise ValueError("--duck-mock needs the mock robotd socket path")
        self.path = socket_path
        self.timeout = timeout
        self._id = 0
        self._lock = threading.Lock()
        self._last_ok = None

    def _send(self, message, want_reply):
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.settimeout(self.timeout)
        try:
            s.connect(self.path)
            s.sendall(json.dumps(message, separators=(",", ":")).encode("utf-8") + b"\n")
            if not want_reply:
                self._last_ok = True
                return None
            buf = b""
            while b"\n" not in buf:
                chunk = s.recv(65536)
                if not chunk:
                    raise DuckError("closed", "the mock closed the socket")
                buf += chunk
        except OSError as exc:
            self._last_ok = False
            raise DuckError("unreachable", str(exc) or exc.__class__.__name__) from exc
        except DuckError:
            self._last_ok = False
            raise
        finally:
            s.close()
        self._last_ok = True
        try:
            reply = json.loads(buf.split(b"\n", 1)[0].decode("utf-8"))
        except (UnicodeDecodeError, ValueError) as exc:
            raise DuckError("bad_json", "the mock reply is not JSON") from exc
        if not isinstance(reply, dict):
            raise DuckError("bad_json", "the mock reply is not an object")
        if reply.get("error") is not None:
            raise DuckError("refused", str(reply["error"])[:200])
        return reply.get("result")

    def _call(self, verb, params):
        with self._lock:
            self._id += 1
            rid = self._id
        return self._send({"jsonrpc": "2.0", "id": rid, "method": verb, "params": params}, True)

    def _notify(self, verb, params):
        self._send({"jsonrpc": "2.0", "method": verb, "params": params}, False)
        return True

    def lane_state(self):
        return {None: "unknown", True: "ok", False: "down"}[self._last_ok]


def load_lane_api(path):
    """duckbatch's wander/lane_api.py from an operator-given path."""
    mod = _module_from(path, "lane_api.py", "--duck-lane-lib")
    for attr in ("connect", "LaneBlocked"):
        if not hasattr(mod, attr):
            raise ValueError(f"--duck-lane-lib: lane_api.py has no {attr}")
    return mod


class LaneTarget(DuckTarget):
    """A real duck through the rendezvous control lane (duckbatch wander/lane_api.py).

    The lane library owns the wire, the paced send queue and the token. The
    interface used here:

        connect(token_file, peer_id, client) -> Lane, or raises LaneError
        lane.call(method, params)      -> result, LaneBlocked or LaneDown
        lane.notify_move(vx, vy, vyaw) -> True, LaneBlocked or LaneDown
        lane.stop_now()                -> True, LaneBlocked or LaneDown (skips the queue)
        lane.latest("robot.state")     -> (frame, arrived on lane.clock)
        lane.blocked, lane.down, lane.clock, lane.close()

    LaneBlocked and LaneDown are falsy values, not exceptions; this class
    turns them into DuckError lane_blocked / lane_down. A refusal raised by
    the duck itself (an error with a JSON-RPC code) is `refused`.

    This class never opens the token file. robot.move is refused unless the
    operator also passed --duck-allow-walk.
    """

    name = "real"

    def __init__(self, api, token_file, peer_id=None, allow_walk=False):
        if not token_file:
            raise ValueError("the lane needs --duck-token-file PATH (the operator's own token file)")
        if not pathlib.Path(token_file).is_file():
            raise ValueError("--duck-token-file: no such file")
        if api is None:
            raise ValueError("the lane needs --duck-lane-lib PATH (duckbatch wander/lane_api.py)")
        if not peer_id:
            raise ValueError("the lane needs --duck-peer ID (which duck, as the rendezvous lists it)")
        self.api = api
        self.allow_walk = bool(allow_walk)
        lane_error = getattr(api, "LaneError", None)
        try:
            self.lane = api.connect(token_file=str(token_file), peer_id=str(peer_id), client=CLIENT)
        except Exception as exc:
            if lane_error is not None and isinstance(exc, lane_error):
                raise ValueError(f"the lane did not open: {exc}") from exc
            raise

    @property
    def can_walk(self):
        return self.allow_walk

    def _guard(self, verb, fn):
        try:
            return _refusal(fn(), verb)
        except DuckError:
            raise
        except Exception as exc:
            if getattr(exc, "code", None) is not None:  # the duck answered with a refusal
                raise DuckError("refused", str(exc)[:200]) from exc
            raise DuckError("unreachable", str(exc) or exc.__class__.__name__) from exc

    def _call(self, verb, params):
        if verb == "robot.stop":
            return self._guard(verb, self.lane.stop_now)
        return self._guard(verb, lambda: self.lane.call(verb, params))

    def _notify(self, verb, params):
        if not self.allow_walk:
            raise DuckError("walk_not_allowed", "walking on the lane needs --duck-allow-walk")
        self._guard(verb, lambda: self.lane.notify_move(params["vx"], params["vy"], params["vyaw"]))
        return True

    def state_frame(self):
        latest = getattr(self.lane, "latest", None)
        if latest is None:
            return None, None
        state, at = latest("robot.state")
        if not isinstance(state, dict) or at is None:
            return None, None
        clock = getattr(self.lane, "clock", time.monotonic)
        return state, max(0.0, clock() - at)

    def lane_state(self):
        if getattr(self.lane, "blocked", None) is not None:
            return "blocked"
        if getattr(self.lane, "down", None) is not None:
            return "down"
        return "ok"

    def close(self):
        close = getattr(self.lane, "close", None)
        if close is not None:
            close()


def make_target(practice=None, mock=None, lane=False, lane_lib=None, token_file=None, peer=None,
                allow_walk=False):
    """The target the CLI flags name. Raises ValueError for a bad combination."""
    if lane and mock:
        raise ValueError("--duck-lane and --duck-mock are two different ducks; pick one")
    if (lane_lib or token_file or peer or allow_walk) and not lane:
        raise ValueError("--duck-lane-lib, --duck-token-file, --duck-peer and --duck-allow-walk "
                         "need --duck-lane")
    if practice and (lane or mock):
        raise ValueError("--duck-practice is for the practice duck only")
    if lane:
        if not token_file:
            raise ValueError("the lane needs --duck-token-file PATH (the operator's own token file)")
        if not lane_lib:
            raise ValueError("the lane needs --duck-lane-lib PATH (duckbatch wander/lane_api.py)")
        if not peer:
            raise ValueError("the lane needs --duck-peer ID (which duck, as the rendezvous lists it)")
        if not pathlib.Path(token_file).is_file():
            raise ValueError("--duck-token-file: no such file")
        return LaneTarget(load_lane_api(lane_lib), token_file, peer, allow_walk)
    if mock:
        return MockTarget(mock)
    return PracticeTarget(load_practice_duck(practice))


# ----- plan ---------------------------------------------------------------------------

class Plan:
    """A checked duck plan: one skill, or one short straight walk."""

    def __init__(self, kind, skill=None, distance_m=None, speed_mps=None):
        self.kind = kind
        self.skill = skill
        self.distance_m = distance_m
        self.speed_mps = speed_mps

    @property
    def duration_s(self):
        return self.distance_m / self.speed_mps if self.kind == "walk" else 0.0

    def wire(self):
        if self.kind == "skill":
            return {"skill": self.skill}
        return {"walk": {"distance_m": self.distance_m, "speed_mps": self.speed_mps}}

    def title(self):
        if self.kind == "skill":
            return f"DUCK: {self.skill}"
        return f"DUCK: walk {self.distance_m:.2f}m {self.duration_s:.1f}s"


def _number(v, what):
    if isinstance(v, bool) or not isinstance(v, (int, float)) or v != v or v in (float("inf"), float("-inf")):
        raise PlanError(f"{what} must be a number")
    return float(v)


def validate_plan(body):
    """`{"skill": NAME}` or `{"walk": {"distance_m": D, "speed_mps": S}}`, and nothing else.

    A walk is forward only, at most WALK_MAX_DISTANCE_M, WALK_MAX_SPEED_MPS
    and WALK_MAX_S. Anything over a cap is refused here, before any card.
    """
    if not isinstance(body, dict):
        raise PlanError("a duck plan must be an object")
    extra = sorted(set(body) - PLAN_KEYS)
    if extra:
        raise PlanError(f"a duck plan has one field, skill or walk; refused: {', '.join(extra)}")
    if len(body) != 1:
        raise PlanError("a duck plan has exactly one field: skill or walk")
    if "skill" in body:
        skill = body["skill"]
        if not isinstance(skill, str) or not SKILL_RE.match(skill):
            raise PlanError("skill must be 1..15 characters: a-z, 0-9 and _, starting with a letter")
        return Plan("skill", skill=skill)
    walk = body["walk"]
    if not isinstance(walk, dict) or set(walk) != WALK_KEYS:
        raise PlanError("walk must be {distance_m, speed_mps} and nothing else")
    d = _number(walk["distance_m"], "distance_m")
    v = _number(walk["speed_mps"], "speed_mps")
    if not 0 < d <= WALK_MAX_DISTANCE_M:
        raise PlanError(f"distance_m must be more than 0 and at most {WALK_MAX_DISTANCE_M}")
    if not 0 < v <= WALK_MAX_SPEED_MPS:
        raise PlanError(f"speed_mps must be more than 0 and at most {WALK_MAX_SPEED_MPS}")
    if d / v > WALK_MAX_S + 1e-9:
        raise PlanError(f"a walk takes at most {WALK_MAX_S:g} s; distance_m / speed_mps is {d / v:.2f}")
    return Plan("walk", distance_m=d, speed_mps=v)


def validate_skill_plan(body):
    """`{"skill": NAME}` and nothing else. Returns NAME or raises PlanError."""
    plan = validate_plan(body)
    if plan.kind != "skill":
        raise PlanError("this needs a skill plan")
    return plan.skill


def plan_bytes(plan):
    """The exact bytes the card is hashed from. A skill's are robot.do's params."""
    if isinstance(plan, str):
        plan = Plan("skill", skill=plan)
    return json.dumps(plan.wire(), separators=(",", ":"), sort_keys=True).encode("utf-8")


def plan_hash(frozen):
    return hashlib.sha256(frozen).hexdigest()


def skill_play_s(answer, name):
    """How long `name` plays after robot.do answers, from a robot.skills answer.

    duration + unwind_s from the skill's own entry, plus SKILL_MARGIN_S. A
    built-in, or an entry with no usable length, gets SKILL_DEFAULT_S. Never
    more than SKILL_MAX_S.
    """
    if isinstance(answer, dict):
        for s in answer.get("skills") or []:
            if not (isinstance(s, dict) and s.get("name") == name):
                continue
            try:
                dur = float(s.get("duration"))
                unwind = float(s.get("unwind_s") or 0.0)
            except (TypeError, ValueError):
                break
            if not (math.isfinite(dur) and math.isfinite(unwind)) or dur <= 0 or unwind < 0:
                break
            return min(SKILL_MAX_S, dur + unwind + SKILL_MARGIN_S)
    return SKILL_DEFAULT_S


def skill_names(answer):
    """Every name robot.do answers to, from a robot.skills answer."""
    names = []
    if isinstance(answer, dict):
        for s in answer.get("skills") or []:
            if isinstance(s, dict) and isinstance(s.get("name"), str):
                names.append(s["name"])
            elif isinstance(s, str):
                names.append(s)
        for s in answer.get("built_in") or []:
            if isinstance(s, str):
                names.append(s)
    return names


def _fit(text):
    text = " ".join(str(text).split())
    return text if len(text) <= agent_host.LINE_MAX else text[:agent_host.LINE_MAX - 1].rstrip() + "~"


def _age(age):
    return f"{age:.1f}s" if age < 10 else f"{int(min(age, 999))}s"


def _stop_why(reason):
    """A stop reason as a short card line."""
    if reason.startswith("sound:"):
        return "heard " + duck_sound.CARD_WORD.get(reason[6:], reason[6:])
    if reason in ("glasses_sensors_stale", "glasses_link_lost"):
        return "glasses not live"
    if reason.startswith("glasses_") or reason == "hold":
        return "by HOLD"
    return reason[:21]


# ----- the plugin -------------------------------------------------------------------------

class DuckPlugin:
    """Runs one duck proposal at a time, owns the one stop path, and serves as the hold sink.

    `clock` and `sleep` drive the walk, the stop read-back and the glance
    card; tests give them a fake clock. Waiting for the wearer's answer uses
    agent-host's own wait.
    """

    def __init__(self, core, target, wall_clock=time.time, card_ttl_s=CARD_TTL_S, max_wait_s=None,
                 clock=time.monotonic, sleep=time.sleep):
        self.core = core
        self.target = target
        self.wall_clock = wall_clock
        self.card_ttl_s = card_ttl_s
        self.max_wait_s = max_wait_s
        self.clock = clock
        self.sleep = sleep
        self._busy = threading.Lock()
        self._motion = threading.Lock()  # a move and a stop never cross: no move after a stop
        self._stop_evt = threading.Event()
        self._stop_info = None
        self._acting = False  # a robot.do or a walk is running in this plugin's flow
        self._quiet_until = None  # the glance card waits until a result card has been read
        self.pending = None  # {"plan", "bytes", "hash"} while a card is up
        self.history = []
        self.stops = []  # every stop sent, newest last
        self.sound = None
        # glance card
        self._health_at = None
        self._battery = None
        self._subscribed = False
        self._flags = {}
        self._status_key = None
        self._status_at = None
        self.status_rows = None

    @property
    def tier(self):
        return self.target.tier

    def attach(self):
        self.core.hold_sink = self.hold
        self.core.set_duck(self.target.name, self.target.tier)
        # The sound handler gets the stop path and the HUD, and nothing that moves the duck.
        self.sound = duck_sound.SoundHandler(
            stop=self._sound_stop, notify=self._notify,
            in_flight=lambda: self.core.robot_state == "executing",
            tier=self.target.tier, clock=self.clock)
        self.core.sound_sink = self.sound
        return self

    def busy(self):
        return self._busy.locked()

    # ----- the one stop path -----

    def _send_stop(self, reason):
        """robot.stop and nothing else. Every stop goes through here."""
        self._stop_evt.set()  # the walk sends no more moves from now on
        with self._motion:
            at = self.clock()
            try:
                self.target.stop()
                info = {"sent": True, "error": None}
            except DuckError as exc:
                info = {"sent": False, "error": exc.code}
        info.update(reason=reason, at=at)
        self._stop_info = info
        self.stops.append(info)
        self._quiet()
        self._log({"duck": "stop", "reason": reason, "sent": info["sent"], "error": info["error"]})
        return info

    def _confirm_stop(self, sent_at):
        """True once a robot.state frame newer than the stop shows the duck still."""
        polls = int(STOP_CONFIRM_S / STOP_POLL_S) + 1
        for _ in range(polls + 1):
            state, age = self.target.state_frame()
            if state is not None and self.clock() - age >= sent_at - 1e-6 and still(state):
                return True
            if self.clock() - sent_at >= STOP_CONFIRM_S:
                return False
            self.sleep(STOP_POLL_S)
        return False

    def _stop_rows(self, info):
        """What the glasses show the moment a stop has gone out (or has not)."""
        if info["sent"]:
            return [STOP_SENT_ROWS[0], self.tier, STOP_SENT_ROWS[1], STOP_SENT_ROWS[2]]
        if info["error"] == "lane_blocked":
            return ["LANE BLOCKED", self.tier, "stop not sent", PICK_UP]
        return ["STOP NOT SENT", self.tier, _fit(info["error"]), PICK_UP]

    # agent-host calls this, only while a duck action is in flight.
    def hold(self, reason):
        """Sends robot.stop and nothing else. Returns what agent-host draws."""
        info = self._send_stop(reason)
        if info["sent"]:
            alert = "DUCK STOP SENT"
        else:
            alert = "DUCK LANE BLOCKED" if info["error"] == "lane_blocked" else "DUCK STOP NOT SENT"
        return {"sent": info["sent"], "alert": alert, "slot": agent_host.SLOT_DUCK,
                "rows": self._stop_rows(info)}

    def _sound_stop(self, reason):
        return dict(self._send_stop(reason))

    # ----- proposals -----

    def propose(self, body, session_id=None):
        """One proposal, run to the end. PlanError before any duck call or card."""
        plan = validate_plan(body)
        if plan.kind == "walk" and not self.target.can_walk:
            raise PlanError("walking on the REAL duck needs agent-host started with --duck-allow-walk")
        if not self._busy.acquire(blocking=False):
            return {"status": "busy", "reason": "a duck proposal is already running"}
        try:
            out = self._run(plan, session_id or "duck-" + secrets.token_hex(4))
        finally:
            self.pending = None
            self._acting = False
            self.core.set_robot_state("idle")
            self._busy.release()
        out = dict(out, target=self.target.name, tier=self.tier)
        if plan.kind == "skill":
            out["skill"] = plan.skill
        else:
            out["walk"] = plan.wire()["walk"]
        self.history.append(out)
        self._log({"duck_outcome": out["status"], "reason": out.get("reason"), "plan": plan.kind,
                   "skill": plan.skill, "plan_hash": out.get("plan_hash")})
        return out

    # ----- steps -----

    def _log(self, fields):
        entry = dict(fields, target=self.target.name, at=round(self.wall_clock(), 3))
        agent_host.decisions.info("%s", json.dumps(entry))

    def _quiet(self):
        self._quiet_until = self.clock() + RESULT_TTL_S

    def _card(self, title, lines, ttl_s=RESULT_TTL_S):
        self._quiet()
        self._notify({"kind": "card", "slot": agent_host.SLOT_DUCK, "title": _fit(title),
                      "lines": [_fit(x) for x in lines], "ttl_s": ttl_s})

    def _alert(self, title, line, severity=2, code=0):
        self._notify({"kind": "alert", "title": _fit(title), "lines": [self.tier, _fit(line)],
                      "severity": severity, "code": code})

    def _notify(self, fields):
        req = dict(fields, source="duck", session_id="duck")
        try:
            return self.core.notify(agent_host.validate_notify(req))
        except agent_host.RequestError as exc:
            log_line = {"duck": "hud_refused", "code": exc.code, "title": fields.get("title")}
            self._log(log_line)  # a bad HUD line must never change what the duck was asked
            return None

    def _run(self, plan, session_id):
        core = self.core
        title = plan.title()
        core.set_robot_state("precheck")
        if not core.state()["sensors_fresh"]:
            self._alert("DUCK", "glasses not live")
            return {"status": "aborted", "reason": "not_live"}
        play_s = None
        if plan.kind == "skill":
            try:
                answer = self.target.call("robot.skills")
            except DuckError as exc:
                self._card(title, [self.tier, "no skill list", exc.code])
                return {"status": "error", "reason": exc.code}
            names = skill_names(answer)
            if plan.skill not in names:
                self._card(title, [self.tier, NOT_A_SKILL[0], NOT_A_SKILL[1]])
                # The duck's own list, so the operator can pick a name it knows.
                return {"status": "refused", "reason": "not a skill this duck knows",
                        "skills": names[:32]}
            play_s = skill_play_s(answer, plan.skill)
        else:
            # The read-back a walk's stop needs, before any card: no frames, no walk.
            try:
                self.target.call("robot.subscribe", {"hz": SUBSCRIBE_HZ})
            except DuckError as exc:
                self._card(title, [self.tier, "no state", exc.code])
                return {"status": "error", "reason": exc.code}

        frozen = plan_bytes(plan)
        digest = plan_hash(frozen)
        self.pending = {"plan": plan, "bytes": frozen, "hash": digest}
        prompt = agent_host.validate_prompt({
            "source": "duck", "session_id": session_id[:64], "agent_label": "DUCK",
            "title": title, "lines": [f"{self.tier}  no gate", "dbl tap=go"],
            "answers": "approve_deny", "ttl_s": self.card_ttl_s, "robot": False,
            "plan_hash": digest,
        })
        core.set_robot_state("card_shown")
        try:
            p = core.submit(prompt)
        except agent_host.QueueFull:
            self._card(title, [self.tier, "queue full", "nothing sent"])
            return {"status": "aborted", "reason": "queue_full", "plan_hash": digest}
        cap = self.max_wait_s if self.max_wait_s is not None else 2 * prompt["ttl_s"] + 5
        deadline = time.monotonic() + cap
        while not core.wait(p, agent_host.WAIT_SLICE_S):
            if time.monotonic() > deadline:
                core.cancel(p, "host_error")
        result = p.result
        outcome = {"plan_hash": digest, "prompt": result}
        if result["decision"] != "allow":
            self._card(title, [self.tier, DENIED_LINE])
            return dict(outcome, status="denied", reason=result["reason"])

        # Approved. Act only on the bytes the card was hashed from.
        sent = self.pending["bytes"] if self.pending else b""
        if plan_hash(sent) != digest:
            self._card(title, [self.tier, "hash mismatch", "nothing sent"])
            return dict(outcome, status="failed", reason="hash_mismatch")
        try:
            frozen_plan = validate_plan(json.loads(sent.decode("utf-8")))
        except (PlanError, ValueError):
            self._card(title, [self.tier, "bad plan bytes", "nothing sent"])
            return dict(outcome, status="failed", reason="bad_bytes")
        self._stop_evt.clear()
        self._stop_info = None
        self._acting = True
        if frozen_plan.kind == "walk":
            return self._walk(title, frozen_plan, outcome)
        return self._do(title, json.loads(sent.decode("utf-8")), outcome,
                        play_s if play_s is not None else SKILL_DEFAULT_S)

    def _do(self, title, params, outcome, play_s=SKILL_DEFAULT_S):
        """One robot.do, then in flight for the skill's length so a HOLD or a sound still stops it."""
        core = self.core
        core.set_robot_state("executing")
        self._card(title, [self.tier, "SENT"])
        try:
            res = self.target.call("robot.do", params)
        except DuckError as exc:
            core.set_robot_state("result")
            self._card(title, [self.tier, "RESULT UNKNOWN", PICK_UP])
            return dict(outcome, status="error", reason=exc.code)
        outcome["result"] = res
        if isinstance(res, dict) and res.get("accepted") is False and not self._stop_evt.is_set():
            core.set_robot_state("result")
            why = res.get("reason") or "not accepted"
            self._card(title, [self.tier, "NOT DONE", _fit(why)])
            return dict(outcome, status="not_accepted", reason=str(why)[:200])
        if not self._stop_evt.is_set():
            # Accepted: the skill is playing now. Stay in flight until it ends.
            self._card(title, [self.tier, "PLAYING", "swipe up=STOP"])
            end = self.clock() + play_s
            while self.clock() < end:
                core.tick()  # stale glasses or a lost link send the stop from inside this call
                if self._stop_evt.is_set():
                    break
                self.sleep(min(SKILL_POLL_S, max(0.0, end - self.clock())))
        core.set_robot_state("result")
        if self._stop_evt.is_set():
            return dict(outcome, **self._skill_stopped(title))
        self._card(title, [self.tier, "DONE"])
        return dict(outcome, status="done", reason="sent")

    def _skill_stopped(self, title):
        """The last card after a stop during a skill. Never STOPPED: the skill may play out."""
        with self._motion:  # a stop in progress on another thread finishes first
            pass
        info = self._stop_info or self._send_stop("hold")
        base = {"ended_by": info["reason"], "stop_confirmed": False}
        blocked = any(s["error"] == "lane_blocked" for s in self.stops if s["at"] >= info["at"] - 1e-6)
        if blocked:
            self._card("LANE BLOCKED", [self.tier, "stop not confirmed", PICK_UP])
            return dict(base, status="lane_blocked", reason="lane_blocked")
        if not info["sent"]:
            self._card("STOP NOT SENT", [self.tier, _fit(info["error"]), PICK_UP])
            return dict(base, status="error", reason=info["error"])
        self._card(SKILL_STOP_ROWS[0], [self.tier, SKILL_STOP_ROWS[1], SKILL_STOP_ROWS[2]])
        return dict(base, status="stopped", reason=info["reason"])

    def _safety_flag(self):
        state, age = self.target.state_frame()
        if state is None or age is None or age > STALE_S:
            return None
        safety = state.get("safety") if isinstance(state, dict) else None
        if not isinstance(safety, dict):
            return None
        for flag in ("fallen", "picked_up", "limp"):
            if safety.get(flag):
                return flag
        return None

    def _walk(self, title, plan, outcome):
        """robot.move ticks at WALK_HZ for the plan's time, then robot.stop, then the read-back."""
        core = self.core
        dt = 1.0 / WALK_HZ
        ticks = max(1, math.ceil(round(plan.duration_s * WALK_HZ, 6)))
        core.set_robot_state("executing")
        t0 = self.clock()
        moved = 0
        ended = "done"
        for i in range(ticks):
            core.tick()  # stale glasses or a lost link send the stop from inside this call
            if self._stop_evt.is_set():
                ended = "stop"
                break
            flag = self._safety_flag()
            if flag:
                ended = flag
                break
            with self._motion:
                if self._stop_evt.is_set():
                    ended = "stop"
                    break
                try:
                    self.target.move(plan.speed_mps, 0.0, 0.0)
                except DuckError as exc:
                    ended = exc.code
                    break
            moved += 1
            if i % 2 == 0:
                self._notify({"kind": "card", "slot": agent_host.SLOT_DUCK,
                              "title": f"WALKING {self.clock() - t0:.1f}s",
                              "lines": [self.tier, "swipe up=STOP"], "ttl_s": 6})
            self.sleep(dt)
        out = self._finish_stop(title, ended)
        out["moved_s"] = round(moved * dt, 2)
        if out.get("ended_by", "").startswith("sound:"):
            left = round(plan.distance_m - moved * dt * plan.speed_mps, 2)
            if left >= 0.01:
                # The agent may propose this; it is a new card and needs a new double tap.
                out["resume"] = {"walk": {"distance_m": left, "speed_mps": plan.speed_mps}}
        core.set_robot_state("result")
        return dict(outcome, **out)

    def _finish_stop(self, title, ended):
        """Sends the stop if nobody has, reads the duck back and draws the last card."""
        if ended == "stop":
            with self._motion:  # a stop in progress on another thread finishes first
                pass
            info = self._stop_info or self._send_stop("hold")
        else:
            info = self._send_stop("walk_" + ended)
        reason = info["reason"]
        why = _stop_why(reason) if ended == "stop" else None
        blocked = ended == "lane_blocked" or any(
            s["error"] == "lane_blocked" for s in self.stops if s["at"] >= info["at"] - 1e-6)
        base = {"ended_by": reason if ended == "stop" else ended}
        if blocked:
            # A 429 blocks everything the token sends. Never claim a stop.
            self._card("LANE BLOCKED", [self.tier, "stop not confirmed", PICK_UP])
            return dict(base, status="lane_blocked", reason="lane_blocked", stop_confirmed=False)
        if not info["sent"]:
            self._card("STOP NOT SENT", [self.tier, info["error"], PICK_UP])
            return dict(base, status="error", reason=info["error"], stop_confirmed=False)
        confirmed = self._confirm_stop(info["at"])
        if ended in FLAG_WORD:
            head = f"WALK ENDED: {FLAG_WORD[ended]}"
            status = "ended"
        elif ended == "done":
            head, status = "WALK DONE", "done"
        elif ended == "stop":
            word = reason[6:] if reason.startswith("sound:") else None
            head = f"STOPPED: {duck_sound.CARD_WORD.get(word, word)}" if word else "STOPPED"
            status = "stopped"
        else:
            head, status = "WALK ENDED", "error"
        if not confirmed:
            self._card("STOP NOT CONFIRMED", [self.tier, _fit(why or head), PICK_UP])
            return dict(base, status=status, reason=base["ended_by"], stop_confirmed=False)
        if status == "stopped" and reason.startswith("sound:"):
            lines = [self.tier, "resume: new card", "needs dbl tap"]
        elif status == "stopped":
            lines = [self.tier, why]
        else:
            lines = [self.tier, "STOPPED"]
        self._card(head, lines)
        return dict(base, status=status, reason=base["ended_by"], stop_confirmed=True)

    # ----- the glance card -----

    def glance_rows(self, lane, state, age):
        """The four rows of the status card. Never the word for 'no risk', never a stale 'ok'."""
        tier = self.tier
        if lane in ("blocked", "down"):
            return ["LANE LOST: no stop", tier,
                    "429: lane blocked" if lane == "blocked" else "no answer", PICK_UP]
        bat = f"{tier}  bat {self._battery}%" if self._battery is not None else f"{tier}  bat --"
        lane_word = "lane ok" if lane == "ok" else "lane ?"
        if state is None or age is None:
            return ["DUCK: STALE", bat, f"{lane_word}  no frame", "stop: cannot confirm"]
        if age > STALE_S:
            return ["DUCK: STALE", bat, f"{lane_word}  age {_age(age)}", "stop: cannot confirm"]
        safety = state.get("safety") if isinstance(state.get("safety"), dict) else {}
        posture = "standing"
        for flag in ("fallen", "picked_up", "limp"):
            if safety.get(flag):
                posture = FLAG_WORD[flag]
                break
        stop = "stop: reachable" if lane == "ok" else "stop: cannot confirm"
        return [f"DUCK: {posture}", bat, f"{lane_word}  age {_age(age)}", stop]

    def status_tick(self):
        """One pass of the glance card: read, maybe poll health, alert on a fall, draw."""
        now = self.clock()
        lane = self.target.lane_state()
        if lane not in ("blocked", "down"):
            if not self._subscribed:
                try:
                    self.target.call("robot.subscribe", {"hz": SUBSCRIBE_HZ})
                    self._subscribed = True
                except DuckError as exc:
                    lane = self._lane_from(exc, lane)
            if lane not in ("blocked", "down") and (
                    self._health_at is None or now - self._health_at >= HEALTH_POLL_S):
                self._health_at = now
                try:
                    self._battery = _battery_percent(self.target.call("robot.health"))
                except DuckError as exc:
                    lane = self._lane_from(exc, lane)
        if lane in ("blocked", "down"):
            # Blank every old value: nothing from before the loss may read as current.
            self._battery = None
            self._subscribed = False
            self._health_at = None
            state = age = None
        else:
            state, age = self.target.state_frame()
        if state is not None and age is not None and age <= STALE_S:
            safety = state.get("safety") if isinstance(state.get("safety"), dict) else {}
            for flag, text in FLAG_ALERT.items():
                on = bool(safety.get(flag))
                if on and not self._flags.get(flag):
                    self._alert(text, FLAG_WORD[flag], severity=3, code=0)
                self._flags[flag] = on
        rows = self.glance_rows(lane, state, age)
        self.status_rows = rows
        key = (rows[0], rows[1], rows[3], rows[2].split("  age")[0])
        due = self._status_at is None or now - self._status_at >= STATUS_REFRESH_S or key != self._status_key
        quiet = self._quiet_until is not None and now < self._quiet_until
        if due and not quiet and not self.busy() and self.core.visible is None:
            shown = self._notify({"kind": "card", "slot": agent_host.SLOT_DUCK, "title": rows[0],
                                  "lines": rows[1:], "ttl_s": STATUS_TTL_S, "glance": True})
            if shown is not None:
                self._status_key, self._status_at = key, now
        return rows

    @staticmethod
    def _lane_from(exc, lane):
        if exc.code == "lane_blocked":
            return "blocked"
        if exc.code in ("lane_down", "unreachable", "closed"):
            return "down"
        return lane

    def run_status(self, stop_event, period_s=STATUS_PERIOD_S):
        """The glance card loop, until stop_event is set. main() runs it on a thread."""
        while not stop_event.is_set():
            try:
                self.status_tick()
            except Exception as exc:  # the card must never take the host down
                self._log({"duck": "status_error", "error": str(exc)[:200]})
            stop_event.wait(period_s)


def _battery_percent(health):
    try:
        pct = float(health["battery"]["percent"])
    except (KeyError, TypeError, ValueError):
        return None
    return int(round(min(max(pct, 0.0), 100.0)))
