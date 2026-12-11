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
`robot.stop` and nothing else. robot.stop zeroes the walking command and the
duck stays standing. It is a software command: no PL or SIL credit, not an
emergency stop. If it is not confirmed, pick the duck up.

**One skill (POST /duck/plan).** A plan is `{"skill": NAME}` and nothing
else: no move, no target. The flow reads `robot.skills` and refuses a name
the duck does not list before any card. It freezes the bytes `robot.do`
will carry, hashes them here (sha256, there is no gate to do it), and shows
`DUCK: NAME` / `PRACTICE  no gate` / `dbl tap=go` / `swipe dn=no` in card
slot 6. An approval counts only after the card has been up for 1 s. Approve
sends exactly one `robot.do` with the frozen bytes, after checking them
against the hash on the card, and the card goes SENT, then DONE. A deny, a
timeout or anything else shows `DENIED, nothing sent`.
"""
import hashlib
import importlib.util
import json
import pathlib
import re
import secrets
import socket
import sys
import threading
import time

import agent_host

# ----- verbs ----------------------------------------------------------------------

ALLOWED_VERBS = frozenset({
    "robot.skills", "robot.do", "robot.look", "robot.move",
    "robot.stop", "robot.health", "robot.subscribe", "robot.mode",
})
NOTIFY_VERBS = frozenset({"robot.move"})  # continuous: sent as a notification, no answer

TIERS = ("PRACTICE", "REAL")
TARGET_TIER = {"practice": "PRACTICE", "mock": "PRACTICE", "real": "REAL"}

USER_AGENT = "hearaura-open-glasses-agent-host/" + agent_host.VERSION + " (duck.py)"
SKILL_RE = re.compile(r"^[a-z][a-z0-9_]{0,14}$")  # "DUCK: " + 15 = 21, the HUD row
CARD_TTL_S = 30
RESULT_TTL_S = 15
CALL_TIMEOUT_S = 3.0
PLAN_KEYS = frozenset({"skill"})

NOT_A_SKILL = ("not a skill this", "duck knows")
DENIED_LINE = "DENIED, nothing sent"
STOP_SENT_ROWS = ("STOP SENT", "not confirmed yet", "pick the duck up")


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

class DuckTarget:
    """One duck. Subclasses do the I/O in _call / _notify; this class owns the allowlist."""

    name = "practice"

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

    def close(self):
        pass

    def _call(self, verb, params):  # pragma: no cover - abstract
        raise NotImplementedError

    def _notify(self, verb, params):  # pragma: no cover - abstract
        raise NotImplementedError


def _module_from(path, filename, what):
    """Imports `filename` from an operator-given file or folder path."""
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
    try:
        spec.loader.exec_module(mod)
    except BaseException:
        sys.modules.pop(spec.name, None)
        raise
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
    """An in-process duck with call / notify (duckbatch PracticeDuck or fake_duck.FakeDuck)."""

    name = "practice"

    def __init__(self, duck=None):
        self.duck = duck if duck is not None else load_practice_duck(None)

    def _call(self, verb, params):
        try:
            return self.duck.call(verb, params)
        except RuntimeError as exc:
            raise DuckError("refused", str(exc)) from exc

    def _notify(self, verb, params):
        try:
            return bool(self.duck.notify(verb, params))
        except RuntimeError as exc:
            raise DuckError("refused", str(exc)) from exc

    def close(self):
        close = getattr(self.duck, "close", None)
        if close is not None:
            close()


class MockTarget(DuckTarget):
    """mock-robotd.py on a Unix socket: one JSON-RPC line out, one line back."""

    name = "mock"

    def __init__(self, socket_path, timeout=CALL_TIMEOUT_S):
        if not isinstance(socket_path, str) or not socket_path:
            raise ValueError("--duck-mock needs the mock robotd socket path")
        self.path = socket_path
        self.timeout = timeout
        self._id = 0
        self._lock = threading.Lock()

    def _send(self, message, want_reply):
        with self._lock:
            s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            s.settimeout(self.timeout)
            try:
                s.connect(self.path)
                s.sendall(json.dumps(message, separators=(",", ":")).encode("utf-8") + b"\n")
                if not want_reply:
                    return None
                buf = b""
                while b"\n" not in buf:
                    chunk = s.recv(65536)
                    if not chunk:
                        raise DuckError("closed", "the mock closed the socket")
                    buf += chunk
            except OSError as exc:
                raise DuckError("unreachable", str(exc) or exc.__class__.__name__) from exc
            finally:
                s.close()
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
        self._id += 1
        return self._send({"jsonrpc": "2.0", "id": self._id, "method": verb, "params": params}, True)

    def _notify(self, verb, params):
        self._send({"jsonrpc": "2.0", "method": verb, "params": params}, False)
        return True


def load_lane_api(path):
    """duckbatch's wander/lane_api.py from an operator-given path."""
    mod = _module_from(path, "lane_api.py", "--duck-lane-lib")
    for attr in ("connect", "LaneBlocked"):
        if not hasattr(mod, attr):
            raise ValueError(f"--duck-lane-lib: lane_api.py has no {attr}")
    return mod


class LaneTarget(DuckTarget):
    """A real duck through the rendezvous control lane (duckbatch lane_api).

    The lane library owns the wire, the client budget queue and the token.
    Expected interface (duckbatch wander/lane_api.py):

        connect(token_file=PATH, user_agent=STR) -> lane
        lane.call(method, params)     -> result, or a LaneBlocked value on a 429
        lane.notify_move(vx, vy, vyaw)-> bool, or LaneBlocked
        lane.stop_now()               -> result, or LaneBlocked; skips the queue
        lane.close()

    This class never opens the token file. robot.move is refused unless the
    operator also allowed walking.
    """

    name = "real"

    def __init__(self, api, token_file, allow_walk=False):
        if not token_file:
            raise ValueError("the lane needs --duck-token-file PATH (the operator's own token file)")
        if not pathlib.Path(token_file).is_file():
            raise ValueError("--duck-token-file: no such file")
        if api is None:
            raise ValueError("the lane needs --duck-lane-lib PATH (duckbatch wander/lane_api.py)")
        self.api = api
        self.allow_walk = bool(allow_walk)
        self.lane = api.connect(token_file=str(token_file), user_agent=USER_AGENT)

    def _check(self, res):
        if isinstance(res, self.api.LaneBlocked):
            raise DuckError("lane_blocked", "the lane answered 429; nothing more is sent")
        return res

    def _call(self, verb, params):
        try:
            if verb == "robot.stop":
                return self._check(self.lane.stop_now())
            return self._check(self.lane.call(verb, params))
        except DuckError:
            raise
        except (OSError, ValueError, RuntimeError) as exc:
            raise DuckError("unreachable", str(exc) or exc.__class__.__name__) from exc

    def _notify(self, verb, params):
        if not self.allow_walk:
            raise DuckError("walk_not_allowed", "walking on the lane needs the operator's walk flag")
        try:
            return bool(self._check(self.lane.notify_move(params["vx"], params["vy"], params["vyaw"])))
        except DuckError:
            raise
        except (OSError, ValueError, RuntimeError) as exc:
            raise DuckError("unreachable", str(exc) or exc.__class__.__name__) from exc

    def close(self):
        close = getattr(self.lane, "close", None)
        if close is not None:
            close()


def make_target(practice=None, mock=None, lane=False, lane_lib=None, token_file=None):
    """The target the CLI flags name. Raises ValueError for a bad combination."""
    if lane and mock:
        raise ValueError("--duck-lane and --duck-mock are two different ducks; pick one")
    if (lane_lib or token_file) and not lane:
        raise ValueError("--duck-lane-lib and --duck-token-file need --duck-lane")
    if practice and (lane or mock):
        raise ValueError("--duck-practice is for the practice duck only")
    if lane:
        if not token_file:
            raise ValueError("the lane needs --duck-token-file PATH (the operator's own token file)")
        if not lane_lib:
            raise ValueError("the lane needs --duck-lane-lib PATH (duckbatch wander/lane_api.py)")
        return LaneTarget(load_lane_api(lane_lib), token_file)
    if mock:
        return MockTarget(mock)
    return PracticeTarget(load_practice_duck(practice))


# ----- plan ---------------------------------------------------------------------------

def validate_skill_plan(body):
    """`{"skill": NAME}` and nothing else. Returns NAME or raises PlanError."""
    if not isinstance(body, dict):
        raise PlanError("a duck plan must be an object")
    extra = sorted(set(body) - PLAN_KEYS)
    if extra:
        raise PlanError(f"a duck plan has one field, skill; refused: {', '.join(extra)}")
    skill = body.get("skill")
    if not isinstance(skill, str) or not SKILL_RE.match(skill):
        raise PlanError("skill must be 1..15 characters: a-z, 0-9 and _, starting with a letter")
    return skill


def plan_bytes(skill):
    """The exact bytes robot.do carries as its params."""
    return json.dumps({"skill": skill}, separators=(",", ":"), sort_keys=True).encode("utf-8")


def plan_hash(frozen):
    return hashlib.sha256(frozen).hexdigest()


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


# ----- the plugin -------------------------------------------------------------------------

class DuckPlugin:
    """Runs one duck proposal at a time and serves as agent-host's hold sink."""

    def __init__(self, core, target, wall_clock=time.time, card_ttl_s=CARD_TTL_S, max_wait_s=None):
        self.core = core
        self.target = target
        self.wall_clock = wall_clock
        self.card_ttl_s = card_ttl_s
        self.max_wait_s = max_wait_s
        self._busy = threading.Lock()
        self.pending = None  # {"skill", "bytes", "hash"} while a card is up
        self.history = []

    @property
    def tier(self):
        return self.target.tier

    def attach(self):
        self.core.hold_sink = self.hold
        self.core.set_duck(self.target.name, self.target.tier)
        return self

    def busy(self):
        return self._busy.locked()

    # agent-host calls this, only while a duck action is in flight.
    def hold(self, reason):
        """Sends robot.stop and nothing else. Returns what agent-host draws."""
        try:
            self.target.stop()
        except DuckError as exc:
            self._log({"duck": "stop", "reason": reason, "sent": False, "error": exc.code})
            return {"sent": False, "alert": "DUCK STOP NOT SENT", "slot": agent_host.SLOT_DUCK,
                    "rows": ["STOP NOT SENT", self.tier, _fit(exc.code), "pick the duck up"]}
        self._log({"duck": "stop", "reason": reason, "sent": True})
        return {"sent": True, "alert": "DUCK STOP SENT", "slot": agent_host.SLOT_DUCK,
                "rows": [STOP_SENT_ROWS[0], self.tier, STOP_SENT_ROWS[1], STOP_SENT_ROWS[2]]}

    def propose(self, body, session_id=None):
        """One skill proposal, run to the end. PlanError before any duck call."""
        skill = validate_skill_plan(body)
        if not self._busy.acquire(blocking=False):
            return {"status": "busy", "reason": "a duck proposal is already running"}
        try:
            out = self._run(skill, session_id or "duck-" + secrets.token_hex(4))
        finally:
            self.pending = None
            self.core.set_robot_state("idle")
            self._busy.release()
        out = dict(out, skill=skill, target=self.target.name, tier=self.tier)
        self.history.append(out)
        self._log({"duck_outcome": out["status"], "reason": out.get("reason"), "skill": skill,
                   "plan_hash": out.get("plan_hash")})
        return out

    # ----- steps -----

    def _log(self, fields):
        entry = dict(fields, target=self.target.name, at=round(self.wall_clock(), 3))
        agent_host.decisions.info("%s", json.dumps(entry))

    def _card(self, title, lines, ttl_s=RESULT_TTL_S):
        self._notify({"kind": "card", "slot": agent_host.SLOT_DUCK, "title": _fit(title),
                      "lines": [_fit(x) for x in lines], "ttl_s": ttl_s})

    def _alert(self, title, line, severity=2):
        self._notify({"kind": "alert", "title": _fit(title), "lines": [self.tier, _fit(line)],
                      "severity": severity})

    def _notify(self, fields):
        req = dict(fields, source="duck", session_id="duck")
        try:
            self.core.notify(agent_host.validate_notify(req))
        except agent_host.RequestError:
            pass  # a bad HUD line must never change what the duck was asked

    def _run(self, skill, session_id):
        core = self.core
        title = f"DUCK: {skill}"
        core.set_robot_state("precheck")
        if not core.state()["sensors_fresh"]:
            self._alert("DUCK", "glasses not live")
            return {"status": "aborted", "reason": "not_live"}
        try:
            names = skill_names(self.target.call("robot.skills"))
        except DuckError as exc:
            self._card(title, [self.tier, "no skill list", exc.code])
            return {"status": "error", "reason": exc.code}
        if skill not in names:
            self._card(title, [self.tier, NOT_A_SKILL[0], NOT_A_SKILL[1]])
            return {"status": "refused", "reason": "not a skill this duck knows"}

        frozen = plan_bytes(skill)
        digest = plan_hash(frozen)
        self.pending = {"skill": skill, "bytes": frozen, "hash": digest}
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

        # Approved. Send only the bytes the card was hashed from.
        sent = self.pending["bytes"] if self.pending else b""
        if plan_hash(sent) != digest:
            self._card(title, [self.tier, "hash mismatch", "nothing sent"])
            return dict(outcome, status="failed", reason="hash_mismatch")
        core.set_robot_state("executing")
        self._card(title, [self.tier, "SENT"])
        try:
            res = self.target.call("robot.do", json.loads(sent.decode("utf-8")))
        except DuckError as exc:
            core.set_robot_state("result")
            self._card(title, [self.tier, "RESULT UNKNOWN", "pick the duck up"])
            return dict(outcome, status="error", reason=exc.code)
        core.set_robot_state("result")
        outcome["result"] = res
        if isinstance(res, dict) and res.get("accepted") is False:
            why = res.get("reason") or "not accepted"
            self._card(title, [self.tier, "NOT DONE", _fit(why)])
            return dict(outcome, status="not_accepted", reason=str(why)[:200])
        self._card(title, [self.tier, "DONE"])
        return dict(outcome, status="done", reason="sent")
