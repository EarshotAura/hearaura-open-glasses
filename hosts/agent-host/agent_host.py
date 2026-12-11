#!/usr/bin/env python3
"""agent-host: the draft 0.6 pager host between agents and the glasses.

Stdlib only. Binds 127.0.0.1:8773 and nothing else (no flag changes that).

    python3 hosts/agent-host/agent_host.py [--bridge http://127.0.0.1:8765]

What it does:

- Reads the wearer's input from the bridge (`GET <bridge>/input`, SSE): link
  state, About, head pose (Sensors) and Events labels.
- Draws prompts and notices by posting frames to `<bridge>/frame`.
- Serves agents on loopback HTTP:
  - `POST /prompt` queues one approval prompt and holds the request open
    until it is answered, expires or is cancelled (long-poll).
  - `POST /notify` draws a display-only card or alert.
  - `GET /state` reports link, freshness, queue and robot session state.

The glasses decide nothing. This host owns the FIFO queue, prompt ids and
nonces, TTLs, sensor freshness and the gesture rules (hosts/python/gestures.py).

Rules (docs/PROTOCOL.md draft 0.6 and the W0 interface note):

- When the link is not live or sensors are stale, `/prompt` answers at once
  with `no_decision` / `not_live`, so a caller such as the Claude Code pager
  hook falls through to the terminal.
- Once a prompt has been drawn, every outcome other than an approval is a
  deny: TTL, stale sensors, link loss, client disconnect, host error.
- Approval needs a nod plus a second input (a tap, or a second nod) within
  2 s, starting at least 1 s after the prompt appeared, on the visible
  prompt only. Events for any other prompt id are dropped (nonce mismatch)
  and the visible prompt stays up.
- A HOLD gesture (double shake, or HOLD long/triple/shake events) is armed
  only in a robot session, and a HOLD request goes to the configured hold
  sink only while a robot move is in flight. Link loss or stale sensors
  during a move in flight also send one. Otherwise nothing is sent.

HOLD here is a software request with no PL or SIL credit. It is not an
emergency stop and never replaces the hardwired one. This module makes no
robot-gate calls itself. With --robot it loads robot.py (W6), which supplies
the hold sink, the gate pre-check and `POST /robot/plan`. Every SIM robot card
carries SIM and "SIM no hardware".

Phone approval (source `robot-phone`): for any gate that is not SIM at L0, a
real move, arming and full auto are decided on the phone with a signed RCAN
AUTHORIZE and Face ID. The glasses hold no key. A wearer's approve gesture on
such a card ends it as `observed`, never `allow`, and queues one unsigned
PENDANT_APPROVAL_SIGNAL for the phone at `GET /phone/signals`, which only
brings the phone's own card forward. While the gate is live or full auto is
on, every HOLD gesture goes to the hold sink at once.

With --duck it loads duck.py instead (the two never run together: one hold
sink). duck.py supplies `POST /duck/plan` and a hold sink that sends the
duck `robot.stop` and nothing else. Every duck card carries a tier word,
PRACTICE or REAL, and REAL only with the lane target.
"""
import argparse
import collections
import http.client
import json
import logging
import os
import secrets
import select
import socket
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "python"))
import gestures  # noqa: E402
import send  # noqa: E402

VERSION = "0.1.0-draft0.6"
BIND_HOST = "127.0.0.1"
BIND_PORT = 8773
DEFAULT_BRIDGE = "http://127.0.0.1:8765"
LOOPBACK_NAMES = ("127.0.0.1", "localhost", "::1")

MAX_BODY_BYTES = 8192
MAX_QUEUE = 16
MAX_PENDING_NOTES = 32
LINE_MAX = 21
PROMPT_TTLS = (15, 30, 60, 120)
CARD_TTL_CODES = {0: 0, 6: 1, 15: 2, 60: 3}
SLOT_STATUS, SLOT_PROMPT, SLOT_ROBOT = 3, 4, 5
SLOT_DUCK = 6
SLOT_FULL_AUTO = 7
ID_REUSE_GRACE_S = 30.0
DEDUPE_S = 5.0
SENSOR_WINDOW_S = 6.0
MAX_SAMPLES = 600
WAIT_SLICE_S = 0.1
ROBOT_PATH = "/robot/plan"
FULL_AUTO_PATH = "/robot/full-auto"
SIGNALS_PATH = "/phone/signals"
DUCK_PATH = "/duck/plan"

PROMPT_SOURCES = ("claude-pager", "robot", "robot-phone", "duck")
NOTIFY_SOURCES = ("claude-notify", "claude-stop", "claude-failure", "claude-see-screen", "robot",
                  "robot-phone", "duck")
# robot: SIM at L0, the wearer approves. robot-phone: the phone decides (AUTHORIZE + Face ID).
ROBOT_SOURCES = ("robot", "robot-phone")
ANSWERS = ("approve_deny", "deny_only")
FOOTER = {"claude-pager": "TERMINAL ALSO LIVE", "robot": "SIM no hardware",
          "robot-phone": "APPROVE ON PHONE", "duck": "swipe dn=no"}
# What an approve gesture on a robot-phone card asks the phone to show.
PHONE_INTENTS = ("approve", "request_full_auto")
PHONE_WORDS = ("LIVE", "PHONE", "FULL AUTO", "HOLD")
MAX_LEASE_MIN = 240  # robot-gate autonomy_runner.MAX_L3_LEASE_MIN
MAX_SIGNALS = 64
# Every duck card shows which duck it is: PRACTICE (practice or mock) or REAL (lane only).
DUCK_TIERS = ("PRACTICE", "REAL")
ROBOT_STATES = ("idle", "precheck", "dry_run", "card_shown", "executing", "result")
ROBOT_SESSION_STATES = ("card_shown", "executing", "result")
HOLD_REASONS = {
    "shake+shake": "glasses_double_shake",
    "long": "glasses_long_press",
    "triple": "glasses_triple_tap",
    "swipe": "glasses_swipe_up",
}

log = logging.getLogger("agent-host")
# One JSON line per finished prompt. main() gives it a file with --decision-log;
# this module never opens files itself (tests/test_robot.py checks that).
decisions = logging.getLogger("agent-host.decisions")
decisions.propagate = False

# How each way a prompt ends reads in the decision log.
OUTCOMES = {
    "approved": "APPROVED on the glasses",
    "denied": "DENIED on the glasses",
    "ttl": "timed out on the glasses (denied)",
    "cancelled": "caller left: answered at the terminal, or the hook was stopped",
    "stale_sensors": "glasses stopped sending sensors (denied)",
    "link_lost": "glasses link dropped (denied)",
    "host_error": "agent-host error (denied)",
    "not_live": "glasses not live: left to the terminal",
    "approve_observed": "APPROVE seen on the glasses: sent to the phone (not an approval)",
}


def decision_line(result, source, title, first_line):
    """One human-readable log line for a finished prompt."""
    outcome = OUTCOMES.get(result["reason"], result["reason"])
    parts = [f"prompt {result['prompt_id'] or '-'} {outcome}"]
    if result.get("gesture"):
        parts.append(f"gesture={result['gesture']}")
    if result.get("shown_ms") is not None:
        parts.append(f"after {result['shown_ms'] / 1000:.1f} s")
    parts.append(f"source={source}")
    parts.append(f"card={title!r} {first_line!r}")
    return " ".join(parts)


class RequestError(Exception):
    def __init__(self, status, code, message):
        super().__init__(message)
        self.status, self.code, self.message = status, code, message


class QueueFull(Exception):
    pass


def _is_int(v):
    return isinstance(v, int) and not isinstance(v, bool)


def _line(value, what, max_len=LINE_MAX, allow_empty=True):
    if not isinstance(value, str):
        raise RequestError(422, "bad_field", f"{what} must be a string")
    if "\n" in value or "\r" in value:
        raise RequestError(422, "bad_field", f"{what} must not contain a newline")
    if len(value) > max_len:
        # Reject, never truncate: a cut command could approve something else.
        raise RequestError(422, "too_long", f"{what} is longer than {max_len} characters")
    if not allow_empty and not value:
        raise RequestError(422, "bad_field", f"{what} must not be empty")
    return value


def _lines(value, lo, hi):
    if not isinstance(value, list) or not lo <= len(value) <= hi:
        raise RequestError(422, "bad_field", f"lines must be a list of {lo}..{hi} strings")
    return [_line(v, f"lines[{i}]") for i, v in enumerate(value)]


def footer(source, n_more):
    """Row 4 of a prompt. The host owns it: TERMINAL ALSO LIVE, SIM no hardware or swipe dn=no."""
    if n_more <= 0:
        return FOOTER[source]
    if source == "robot":
        return f"SIM no hw {n_more} more"
    if source == "robot-phone":
        return f"ON PHONE {n_more} more"
    if source == "duck":
        return f"swipe dn=no {n_more} more"
    return f"TERMINAL LIVE {n_more} more"


def duck_tier_of(rows):
    """The tier word a duck card shows (a row that starts with PRACTICE or REAL), or None."""
    for row in rows:
        word = row.split(" ", 1)[0] if row else ""
        if word in DUCK_TIERS:
            return word
    return None


def validate_prompt(body):
    """Checks a POST /prompt body. Returns a normalized dict or raises RequestError."""
    if not isinstance(body, dict):
        raise RequestError(400, "bad_body", "JSON body must be an object")
    source = body.get("source")
    if source not in PROMPT_SOURCES:
        raise RequestError(422, "bad_field", f"source must be one of {list(PROMPT_SOURCES)}")
    session_id = _line(body.get("session_id"), "session_id", 64, allow_empty=False)
    agent_label = _line(body.get("agent_label"), "agent_label", 12, allow_empty=False)
    title = _line(body.get("title"), "title", allow_empty=False)
    if agent_label not in title:
        raise RequestError(422, "bad_field", "title must show agent_label")
    lines = _lines(body.get("lines"), 1, 3)
    if len(lines) == 3 and lines[2] != FOOTER[source]:
        raise RequestError(422, "bad_field",
                           f"line 4 belongs to the host; a third line must be {FOOTER[source]!r}")
    answers = body.get("answers")
    if answers not in ANSWERS:
        raise RequestError(422, "bad_field", f"answers must be one of {list(ANSWERS)}")
    ttl_s = body.get("ttl_s")
    if not _is_int(ttl_s) or ttl_s not in PROMPT_TTLS:
        raise RequestError(422, "bad_field", f"ttl_s must be one of {list(PROMPT_TTLS)}")
    robot = body.get("robot", False)
    if not isinstance(robot, bool):
        raise RequestError(422, "bad_field", "robot must be a boolean")
    if robot != (source in ROBOT_SOURCES):
        raise RequestError(422, "bad_field", "robot is true exactly when source is robot or robot-phone")
    plan_hash = body.get("plan_hash")
    phone = {"pending_auth_message_id": None, "phone_intent": None, "lease_minutes": None}
    if robot or source == "duck":
        if (not isinstance(plan_hash, str) or len(plan_hash) != 64
                or any(c not in "0123456789abcdef" for c in plan_hash)):
            raise RequestError(422, "bad_field", f"a {source} prompt needs plan_hash (64 lowercase hex)")
        if source == "robot" and "SIM" not in title:
            raise RequestError(422, "bad_field", "a robot prompt title must show SIM")
        if source == "duck" and duck_tier_of(lines) is None:
            raise RequestError(422, "bad_field", "every duck card shows PRACTICE or REAL")
        if robot and body.get("pending_auth_message_id") is not None:
            phone["pending_auth_message_id"] = _line(body["pending_auth_message_id"],
                                                     "pending_auth_message_id", 64, allow_empty=False)
    elif plan_hash is not None:
        raise RequestError(422, "bad_field", "plan_hash is for robot and duck prompts only")
    if source == "robot-phone":
        intent = body.get("phone_intent")
        if intent not in PHONE_INTENTS:
            raise RequestError(422, "bad_field", f"phone_intent must be one of {list(PHONE_INTENTS)}")
        phone["phone_intent"] = intent
        if intent == "request_full_auto":
            m = body.get("lease_minutes")
            if not _is_int(m) or not 1 <= m <= MAX_LEASE_MIN:
                raise RequestError(422, "bad_field", f"lease_minutes must be 1..{MAX_LEASE_MIN}")
            phone["lease_minutes"] = m
    elif body.get("phone_intent") is not None:
        raise RequestError(422, "bad_field", "phone_intent is for robot-phone prompts only")
    rows = [title, lines[0], lines[1] if len(lines) > 1 else "", footer(source, MAX_QUEUE - 1)]
    try:
        send.encode_prompt(255, rows[0], rows[1:], ttl_s=ttl_s, answers=answers)
    except send.PromptError as exc:
        raise RequestError(422, "too_long", str(exc))
    return {
        "source": source, "session_id": session_id, "agent_label": agent_label,
        "title": title, "lines": lines[:2], "answers": answers, "ttl_s": ttl_s,
        "robot": robot, "plan_hash": plan_hash, **phone,
    }


def validate_notify(body):
    """Checks a POST /notify body. Returns a normalized dict or raises RequestError."""
    if not isinstance(body, dict):
        raise RequestError(400, "bad_body", "JSON body must be an object")
    source = body.get("source")
    if source not in NOTIFY_SOURCES:
        raise RequestError(422, "bad_field", f"source must be one of {list(NOTIFY_SOURCES)}")
    session_id = _line(body.get("session_id"), "session_id", 64, allow_empty=False)
    kind = body.get("kind")
    if kind not in ("card", "alert"):
        raise RequestError(422, "bad_field", "kind must be card or alert")
    title = _line(body.get("title"), "title", allow_empty=False)
    lines = _lines(body.get("lines", []), 0, 3)
    out = {"source": source, "session_id": session_id, "kind": kind, "title": title, "lines": lines}
    if kind == "card":
        slot = body.get("slot", {"robot": SLOT_ROBOT, "duck": SLOT_DUCK}.get(source, SLOT_STATUS))
        if not _is_int(slot) or not 0 <= slot <= 15:
            raise RequestError(422, "bad_field", "slot must be 0..15")
        if slot == SLOT_PROMPT:
            raise RequestError(422, "bad_field", "slot 4 is reserved for the prompt fallback")
        ttl_s = body.get("ttl_s", 15)
        if not _is_int(ttl_s) or ttl_s not in CARD_TTL_CODES:
            raise RequestError(422, "bad_field", "card ttl_s must be 0, 6, 15 or 60")
        if "severity" in body or "code" in body:
            raise RequestError(422, "bad_field", "severity and code are for alerts only")
        glance = body.get("glance", False)
        if not isinstance(glance, bool):
            raise RequestError(422, "bad_field", "glance must be a boolean")
        out.update(slot=slot, ttl_s=ttl_s, glance=glance)
    else:
        if "slot" in body or "glance" in body:
            raise RequestError(422, "bad_field", "slot and glance are for cards only")
        severity = body.get("severity", 1)
        if not _is_int(severity) or not 0 <= severity <= 3:
            raise RequestError(422, "bad_field", "severity must be 0..3")
        code = body.get("code", 0)
        if not _is_int(code) or not 0 <= code <= 8:
            raise RequestError(422, "bad_field", "code must be 0..8 (docs/PROTOCOL.md kind 5)")
        out.update(severity=severity, code=code)
    if source == "robot" and not any("SIM" in s for s in [title] + lines):
        raise RequestError(422, "bad_field", "every robot card and HUD line shows SIM")
    if source == "robot-phone" and not any(w in s for s in [title] + lines for w in PHONE_WORDS):
        raise RequestError(422, "bad_field", f"every robot-phone card shows one of {list(PHONE_WORDS)}")
    if source == "duck" and duck_tier_of([title] + lines) is None:
        raise RequestError(422, "bad_field", "every duck card shows PRACTICE or REAL")
    return out


def card_frames(slot, rows, ttl_code, kinds, glance=False):
    text = "\n".join(rows)
    flags = ((ttl_code & 0x03) << 3) | (0x02 if glance else 0x00)
    return _downgraded(send.CARD, slot, flags, text, kinds)


def card_clear_frame(slot):
    return bytes([send.CARD, slot, send.UNKNOWN_BEARING, 0x04])


def alert_frames(text, severity, kinds, code=0):
    return _downgraded(send.ALERT, code, (severity & 0x03) << 1, text, kinds)


def _downgraded(kind, arg1, flags, text, kinds):
    d = send.downgrade_for_kinds(kind, arg1, send.UNKNOWN_BEARING, flags, text, kinds)
    if d is None:
        return []
    k, a, b, f, t, _reason = d
    return send.frames(k, t, room=send.DEFAULT_MTU - 3, arg1=a, bearing=b, flags=f)


class Prompt:
    __slots__ = ("req", "nonce", "queued_at", "prompt_id", "shown_at", "mode", "slot",
                 "answer_s", "inputs", "done", "result", "n_more")

    def __init__(self, req, nonce, queued_at):
        self.req = req
        self.nonce = nonce
        self.queued_at = queued_at
        self.prompt_id = None
        self.shown_at = None
        self.mode = None
        self.slot = None
        self.answer_s = req["ttl_s"]  # set again when drawn (send.prompt_answer_s)
        self.inputs = []  # (t, verb, modifier) for gestures.detect
        self.done = False
        self.result = None
        self.n_more = 0


class AgentHost:
    """All pager state and rules, behind one lock. The clock is injectable for tests.

    output(frames) posts wire frames to the glasses (returns True on success).
    hold_sink(reason) sends a software HOLD request and returns the gate's JSON
    (robot.py, W6). It is called only while a robot move is in flight.
    """

    def __init__(self, output=None, hold_sink=None, clock=time.monotonic,
                 thresholds=gestures.DEFAULT, max_queue=MAX_QUEUE, wall_clock=time.time):
        self._lock = threading.RLock()
        self._cond = threading.Condition(self._lock)
        self.output = output if output is not None else (lambda frames: True)
        self.hold_sink = hold_sink
        self.clock = clock
        self.th = thresholds
        self.max_queue = max_queue
        self.link = "down"
        self.transport = "none"
        self.about = None
        self.kinds = {1, 2, 3}
        self.samples = collections.deque(maxlen=MAX_SAMPLES)  # (t, yaw_deg, pitch_deg)
        self.beats = collections.deque(maxlen=MAX_SAMPLES)  # link heartbeats, glasses without motion
        self.queue = collections.deque()  # waiting, not yet drawn
        self.visible = None
        self.notes = collections.deque(maxlen=MAX_PENDING_NOTES)
        self.next_id = 1
        self.recent_ids = {}  # prompt_id -> (nonce, reusable_after)
        self.seen_seq = {}  # seq -> time seen, per connection
        self.hold_inputs = collections.deque(maxlen=32)  # (t, "HOLD", modifier)
        self.robot_state = "idle"
        self.robot_since = None
        self.last_hold_at = None
        self.gate = None
        self.paused = False
        self._stale_hold_sent = False
        self._reset_pending = False
        self.rejected_events = 0
        self.last_rejected = None
        self.holds_requested = []  # reasons, newest last
        self.history = collections.deque(maxlen=64)  # finished prompt results
        self.wall_clock = wall_clock
        # Why every HOLD gesture goes to the gate now: "phone_card", "full_auto".
        self.live_hold = set()
        self.signals = collections.deque(maxlen=MAX_SIGNALS)  # for GET /phone/signals
        self.signal_seq = 0
        self.full_auto = None  # robot.py's last GET of the gate's full-auto state
        self.duck_target = None  # "practice" | "mock" | "real", only with --duck (duck.py)
        self.duck_tier = None  # "PRACTICE" | "REAL"
        # sound_sink(label): duck.py's sound handler (duck_sound.py). Sound
        # events never reach the prompt or gesture rules; without a sink
        # they are logged and dropped.
        self.sound_sink = None
        self.sounds_ignored = 0

    # ----- input from the bridge -------------------------------------------------

    def on_link(self, state, transport="none"):
        holds = []
        with self._lock:
            now = self.clock()
            if state == "live":
                if self.link != "live":
                    self._on_connect(now, transport)
            elif self.link == "live":
                holds = self._on_disconnect(now)
        self._run_holds(holds)

    def on_about(self, about):
        with self._lock:
            self.about = about if isinstance(about, dict) else None
            self.kinds = send.parse_about_kinds(self.about)
            self._flush_reset()
            self._advance(self.clock())

    def on_heartbeat(self):
        """A link heartbeat from glasses that report no head motion (About
        `motion: false`). It keeps them live the way Sensors do for the rest.
        It shows the link is up, not that the glasses are on someone's head."""
        holds = []
        with self._lock:
            now = self.clock()
            if self.link != "live" or self._has_motion():
                return
            if self.beats and now <= self.beats[-1]:
                now = self.beats[-1] + 1e-6
            self.beats.append(now)
            holds = self._tick(now)
            holds += self._evaluate(now)
        self._run_holds(holds)

    def on_sensors(self, yaw_deg, pitch_deg):
        holds = []
        with self._lock:
            now = self.clock()
            if self.link != "live":
                return
            if self.samples and now <= self.samples[-1][0]:
                now = self.samples[-1][0] + 1e-6
            self.samples.append((now, float(yaw_deg), float(pitch_deg)))
            holds = self._tick(now)
            holds += self._evaluate(now)
        self._run_holds(holds)

    def on_event(self, event_kind, label):
        holds = []
        sound = None
        with self._lock:
            now = self.clock()
            if self.link != "live":
                return
            try:
                dec = send.decode_event(send.encode_event(event_kind, label))
            except (ValueError, TypeError):
                dec = None
            if dec is not None and dec.get("type") == "sound":
                # A sound is never an answer and never a HOLD gesture. It goes
                # to the sound sink only, outside the lock.
                sound, sink = dec["label"], self.sound_sink
                if sink is None:
                    self.sounds_ignored += 1
                    log.info("sound %r ignored: no sound handler", sound)
                    return
                dec = None
            if dec is None and sound is None:
                return
        if sound is not None:
            try:
                sink(sound)
            except Exception as exc:  # a sound must never take the host down
                log.warning("sound handler failed on %r: %s", sound, exc)
            return
        with self._lock:
            now = self.clock()
            if self.link != "live":
                return
            for seq, t in list(self.seen_seq.items()):
                if now - t > DEDUPE_S:
                    del self.seen_seq[seq]
            if dec["seq"] in self.seen_seq:
                return  # duplicate within 5 s
            self.seen_seq[dec["seq"]] = now
            holds = self._tick(now)
            verb, modifier = dec["verb"], dec["modifier"]
            if verb == "HOLD":
                if modifier in ("long", "triple", "shake", "swipe"):
                    self.hold_inputs.append((now, "HOLD", modifier))
            else:
                v = self.visible
                entry = self.recent_ids.get(dec["prompt_id"])
                if v is None or dec["prompt_id"] != v.prompt_id or entry is None or entry[0] != v.nonce:
                    # An answer for a prompt that is not the visible one: drop
                    # the event, keep the visible prompt up.
                    self.rejected_events += 1
                    self.last_rejected = "nonce_mismatch"
                    log.info("dropped %s for prompt %s: nonce_mismatch", verb, dec["prompt_id"])
                elif verb == "DENY":
                    if v.req["source"] == "robot-phone":
                        self._phone_signal(v, "deny")
                    self._end(v, "deny", "denied", now, gesture=modifier or "deny")
                elif modifier in ("tap", "nod", "double"):
                    v.inputs.append((now, "APPROVE", modifier))
            holds += self._evaluate(now)
        self._run_holds(holds)

    # ----- robot session (robot.py, W6) -------------------------------------------

    def set_robot_state(self, state):
        """idle -> precheck -> dry_run -> card_shown -> executing -> result -> idle."""
        if state not in ROBOT_STATES:
            raise ValueError(f"robot state must be one of {ROBOT_STATES}")
        with self._lock:
            was = self._robot_session()
            self.robot_state = state
            self._note_robot_session(was, self.clock())

    def set_live_hold(self, reason, on):
        """Arms HOLD outside a move in flight: a live gate's card or full auto (robot.py)."""
        with self._lock:
            was = self._robot_session()
            if on:
                self.live_hold.add(reason)
            else:
                self.live_hold.discard(reason)
            self._note_robot_session(was, self.clock())

    def set_full_auto(self, snapshot):
        with self._lock:
            self.full_auto = dict(snapshot) if snapshot is not None else None

    def record(self, entry):
        """One extra decision-log line from robot.py (a phone outcome or full-auto change)."""
        with self._lock:
            entry = dict(entry, at=round(self.wall_clock(), 3))
            self.history.append(entry)
            decisions.info("%s", json.dumps(entry))

    def signals_after(self, after):
        with self._lock:
            return {"signals": [s for s in self.signals if s["seq"] > after], "next": self.signal_seq}

    def _phone_signal(self, p, intent):
        """Queues one unsigned PENDANT_APPROVAL_SIGNAL for the phone (robot-md-pendant shape).

        It is an observation that only brings the phone's card forward. The
        glasses hold no key, so `sig` is null; the phone decides with its own
        signed AUTHORIZE and Face ID.
        """
        self.signal_seq += 1
        req = p.req
        self.signals.append({
            "type": "PENDANT_APPROVAL_SIGNAL", "schema_version": "1.0",
            "pendant_id": f"glasses-{self.transport}",
            "timestamp_ms": int(self.wall_clock() * 1000),
            "approves_msg_id": req.get("pending_auth_message_id"),
            "operator_intent": intent,
            "sig": None,
            "seq": self.signal_seq, "plan_hash": req["plan_hash"],
            "lease_minutes": req.get("lease_minutes"), "prompt_id": p.prompt_id,
            "observation_only": True,
        })

    def set_duck(self, target, tier):
        """duck.py, on attach: which duck this host drives and the tier its cards show."""
        if tier not in DUCK_TIERS or (tier == "REAL") != (target == "real"):
            raise ValueError("REAL is the lane target's tier and only its tier")
        with self._lock:
            self.duck_target, self.duck_tier = target, tier

    def _check_duck(self, req):
        """A duck card needs --duck, and must show the attached duck's tier."""
        if req["source"] != "duck":
            return req
        if self.duck_tier is None:
            raise RequestError(422, "no_duck", "duck cards need agent-host started with --duck")
        rows = [req["title"]] + list(req["lines"])
        shown = {r.split(" ", 1)[0] for r in rows if r} & set(DUCK_TIERS)
        if shown != {self.duck_tier}:
            raise RequestError(422, "bad_field", f"this duck is {self.duck_tier}; the card must say so")
        return dict(req, target=self.duck_target)

    def set_gate(self, gate):
        """Records robot.py's last gate pre-check for /state."""
        with self._lock:
            self.gate = dict(gate) if gate is not None else None

    # ----- agent API ------------------------------------------------------------

    def submit(self, req):
        """Queues a validated prompt. Returns the Prompt (maybe already finished)."""
        req = self._check_duck(req)
        with self._lock:
            now = self.clock()
            p = Prompt(req, secrets.token_hex(8), now)
            holds = self._tick(now)
            if not self._live(now):
                self._finish(p, "no_decision", "not_live", now)
            else:
                if len(self.queue) + (1 if self.visible else 0) >= self.max_queue:
                    raise QueueFull()
                self.queue.append(p)
                self._advance(now)
        self._run_holds(holds)
        return p

    def wait(self, p, timeout):
        """Waits up to `timeout` s for a result. Ticks the clock while waiting."""
        holds = []
        with self._lock:
            if not p.done:
                self._cond.wait(timeout)
            if not p.done:
                holds = self._tick(self.clock())
        self._run_holds(holds)
        return p.done

    def cancel(self, p, reason="cancelled"):
        with self._lock:
            if not p.done:
                self._end(p, "deny", reason, self.clock())

    def notify(self, req):
        req = self._check_duck(req)
        with self._lock:
            holds = self._tick(self.clock())
        self._run_holds(holds)
        with self._lock:
            now = self.clock()
            if not self._live(now):
                return {"queued": False, "shown": False, "reason": "not_live"}
            if req["kind"] == "card":
                frames = card_frames(req["slot"], [req["title"]] + req["lines"],
                                     CARD_TTL_CODES[req["ttl_s"]], self.kinds,
                                     glance=req.get("glance", False))
            else:
                text = " | ".join([req["title"]] + req["lines"])
                frames = alert_frames(text, req["severity"], self.kinds, req.get("code", 0))
                if self.visible is not None:
                    # An alert is an overlay (PROTOCOL.md kind 5): it never
                    # replaces a prompt, so a house sound is not held back.
                    ok = self._send(frames)
                    return {"queued": False, "shown": bool(ok)}
            if self.visible is not None:
                self.notes.append(frames)  # never displace a visible prompt
                return {"queued": True, "shown": False}
            ok = self._send(frames)
            return {"queued": False, "shown": bool(ok)} if ok else \
                {"queued": False, "shown": False, "reason": "host_error"}

    def tick(self):
        with self._lock:
            holds = self._tick(self.clock())
        self._run_holds(holds)

    def state(self):
        with self._lock:
            now = self.clock()
            age = self._sensors_age(now)
            rate = self._rate()
            v = self.visible
            robot = self._robot_session()
            return {
                "version": VERSION,
                "link": self.link,
                "transport": self.transport,
                "about": self.about,
                "kinds": sorted(self.kinds),
                "prompt_mode": send.prompt_mode(self.kinds),
                "sensors_fresh": self._fresh(now),
                "liveness": "sensors" if self._has_motion() else "heartbeat",
                "sensors_age_ms": None if age is None else int(age * 1000),
                "sensor_rate_hz": None if rate is None else round(rate, 2),
                "queue_depth": len(self.queue) + (1 if v else 0),
                "visible_prompt": None if v is None else {
                    "prompt_id": v.prompt_id, "nonce": v.nonce, "source": v.req["source"],
                    "shown_at_ms": int(v.shown_at * 1000), "ttl_s": v.req["ttl_s"],
                    "answer_s": v.answer_s, "mode": v.mode,
                },
                "robot_session": robot,
                "move_in_flight": self._move_in_flight(),
                "hold_armed": robot,
                "gate": self.gate,
                "live_hold": sorted(self.live_hold),
                "full_auto": self.full_auto,
                "phone_signals_next": self.signal_seq,
                "duck": None if self.duck_tier is None else {
                    "target": self.duck_target, "tier": self.duck_tier},
                "paused": self.paused,
                "rejected_events": self.rejected_events,
                "recent_decisions": [{k: v for k, v in e.items() if k != "nonce"}
                                     for e in list(self.history)[-10:]],
            }

    # ----- internals (call with the lock held) -----------------------------------

    def _send(self, frames):
        if not frames:
            return True
        self._flush_reset()  # the reconnect reset always goes first
        try:
            return bool(self.output(list(frames)))
        except Exception as exc:  # the bridge is down or refused
            log.warning("frame output failed: %s", exc)
            return False

    def _on_connect(self, now, transport):
        self.link = "live"
        self.transport = transport if transport in ("ble", "sim", "g2") else "none"
        self.next_id = 1
        self.recent_ids.clear()
        self.seen_seq.clear()
        self.samples.clear()
        self.beats.clear()
        self.hold_inputs.clear()
        self.paused = False
        self._stale_hold_sent = False
        self._end_all("link_lost", now)
        # Sent when About arrives (the bridge sends link, then about), or
        # before the first frame of this connection at the latest.
        self._reset_pending = True

    def _flush_reset(self):
        # Run once per connection, with the kinds known at the time.
        if self._reset_pending and self.link == "live":
            self._reset_pending = False
            frames = send.reconnect_reset_frames(self.kinds)
            if send.CARD in self.kinds:
                # Slot 5 may still hold a robot prompt from the last connection.
                frames.append(card_clear_frame(SLOT_ROBOT))
                if self.duck_tier is not None:
                    frames.append(card_clear_frame(SLOT_DUCK))
            self._send(frames)

    def _on_disconnect(self, now):
        holds = []
        if self._move_in_flight():
            holds.append("glasses_link_lost")
        self.link = "down"
        self.transport = "none"
        self._end_all("link_lost", now)
        self.notes.clear()
        return holds

    def _end_all(self, reason, now):
        if self.visible is not None:
            self._end(self.visible, "deny", reason, now, advance=False)
        while self.queue:
            self._end(self.queue[0], "deny", reason, now, advance=False)

    def _has_motion(self):
        """False only when About says `motion: false` (heartbeat liveness)."""
        return not (isinstance(self.about, dict) and self.about.get("motion") is False)

    def _times(self):
        """Liveness timestamps: Sensors samples, or heartbeats without motion."""
        if self._has_motion():
            return [s[0] for s in self.samples]
        return list(self.beats)

    def _sensors_age(self, now):
        times = self._times()
        return None if not times else max(0.0, now - times[-1])

    def _rate(self):
        recent = self._times()[-20:]
        if len(recent) < 2:
            return None
        span = recent[-1] - recent[0]
        return (len(recent) - 1) / span if span > 0 else None

    def _fresh(self, now):
        if self.link != "live":
            return False
        age = self._sensors_age(now)
        if age is None:
            return False
        rate = self._rate()
        limit = max(1.0, 3.0 / rate) if rate else 1.0
        return age <= limit

    def _live(self, now):
        return self.link == "live" and self._fresh(now)

    def _robot_session(self):
        v = self.visible
        return (self.robot_state in ROBOT_SESSION_STATES or bool(v is not None and _acts(v.req))
                or bool(self.live_hold))

    def _move_in_flight(self):
        return self.robot_state == "executing"

    def _note_robot_session(self, was, now):
        if not was and self._robot_session():
            # A HOLD gesture made before the session started never counts.
            self.robot_since = now
        elif was and not self._robot_session():
            self.robot_since = None

    def _tick(self, now):
        holds = []
        for p in list(self.queue):
            if now - p.queued_at >= p.req["ttl_s"]:
                self._end(p, "deny", "ttl", now, advance=False)  # never drawn: no_decision
        v = self.visible
        if v is not None and now - v.shown_at >= v.answer_s:
            self._end(v, "deny", "ttl", now, advance=False)
        if self.link == "live" and not self._fresh(now):
            if self._move_in_flight() and not self._stale_hold_sent:
                self._stale_hold_sent = True
                holds.append("glasses_sensors_stale")
            if self.visible is not None or self.queue:
                self._end_all("stale_sensors", now)
            if not self.paused and (self.samples or self.beats):
                self.paused = True
                self._send(card_frames(SLOT_STATUS, ["PAUSED", "sensors stale"], 0, self.kinds))
        elif self.paused and self._fresh(now):
            self.paused = False
            self._stale_hold_sent = False
            self._send([card_clear_frame(SLOT_STATUS)])
        self._advance(now)
        return holds

    def _alloc_id(self, now):
        for _ in range(255):
            pid = self.next_id
            self.next_id = pid % 255 + 1
            entry = self.recent_ids.get(pid)
            if entry is None or entry[1] <= now:
                return pid
        return None

    def _advance(self, now):
        if self.visible is not None or not self._live(now):
            return
        self._flush_reset()
        while self.visible is None and self.queue:
            p = self.queue.popleft()
            if not self._show(p, now):
                return
        if self.visible is None:
            while self.notes:
                self._send(self.notes.popleft())

    def _show(self, p, now):
        pid = self._alloc_id(now)
        if pid is None:
            self.queue.appendleft(p)  # every id is still reserved; try again later
            return False
        req = p.req
        was = self._robot_session()
        p.n_more = len(self.queue)
        rows = [req["lines"][0], req["lines"][1] if len(req["lines"]) > 1 else "",
                footer(req["source"], p.n_more)]
        mode, frames = send.prompt_frames(pid, req["title"], rows, self.kinds,
                                          ttl_s=req["ttl_s"], answers=req["answers"])
        slot = None
        if mode == "card4":
            slot = SLOT_PROMPT
            if _acts(req):
                # robot proposals live in card slot 5, duck proposals in slot 6
                slot = SLOT_DUCK if req["source"] == "duck" else SLOT_ROBOT
                ttl_code = send.card_prompt_ttl(req["ttl_s"])[0]
                frames = card_frames(slot, [req["title"]] + rows, ttl_code, self.kinds)
        p.prompt_id, p.shown_at, p.mode, p.slot = pid, now, mode, slot
        # Answers count only while the prompt is still drawn on the glasses.
        p.answer_s = send.prompt_answer_s(mode, req["ttl_s"])
        self.recent_ids[pid] = (p.nonce, now + req["ttl_s"] + ID_REUSE_GRACE_S)
        self.visible = p
        log.info("prompt %s shown (%s, slot %s, answer within %s s): %r %r", pid, mode, slot,
                 p.answer_s, req["title"], req["lines"][0])
        self._note_robot_session(was, now)
        if not self._send(frames):
            # It may or may not be on the glasses: treat it as shown and deny.
            self._end(p, "deny", "host_error", now)
        return True

    def _clear_frames(self, p):
        if p.mode == "kind8":
            return [send.encode_prompt_clear(p.prompt_id)]
        if p.mode == "card4":
            return [card_clear_frame(p.slot)]
        return []

    def _end(self, p, decision, reason, now, gesture=None, advance=True):
        if p.done:
            return
        was = self._robot_session()
        if p is self.visible:
            self.visible = None
            if self.link == "live":
                self._send(self._clear_frames(p))
        elif p in self.queue:
            self.queue.remove(p)
        self._finish(p, decision, reason, now, gesture)
        self._note_robot_session(was, now)
        if advance:
            self._advance(now)

    def _finish(self, p, decision, reason, now, gesture=None):
        shown = p.shown_at is not None
        if p.req["source"] == "robot-phone" and decision == "allow":
            decision = "observed"  # the phone decides; the glasses never approve here
        if decision not in ("allow", "observed"):
            # Drawn: anything but an approval denies. Never drawn: no decision,
            # so the caller falls through (the terminal handles it).
            decision = "deny" if shown else "no_decision"
        p.result = {
            "decision": decision,
            "reason": reason,
            "shown": shown,
            "prompt_id": p.prompt_id,
            "nonce": p.nonce,
            "queued_ms": int(((p.shown_at if shown else now) - p.queued_at) * 1000),
            "shown_ms": int((now - p.shown_at) * 1000) if shown else None,
            "gesture": gesture,
        }
        p.done = True
        lines = p.req.get("lines") or [""]
        entry = dict(p.result, source=p.req["source"], robot=bool(p.req.get("robot")),
                     title=p.req.get("title"), line=lines[0], at=round(self.wall_clock(), 3))
        if p.req.get("pending_auth_message_id"):
            entry["pending_auth_message_id"] = p.req["pending_auth_message_id"]
        if p.req.get("target"):
            entry["target"] = p.req["target"]
        self.history.append(entry)
        log.info("%s", decision_line(p.result, p.req["source"], p.req.get("title"), lines[0]))
        decisions.info("%s", json.dumps({k: v for k, v in entry.items() if k != "nonce"}))
        self._cond.notify_all()

    def _evaluate(self, now):
        """Runs the gesture rules on the fresh window. Returns HOLD reasons to send."""
        if not self._live(now):
            return []
        v = self.visible
        robot = self._robot_session()
        shown_at = v.shown_at if (v is not None and v.req["answers"] == "approve_deny") else None
        hold_inputs = [h for h in self.hold_inputs if now - h[0] <= SENSOR_WINDOW_S]
        if shown_at is None and not robot and not hold_inputs:
            return []
        window = [s for s in self.samples if now - s[0] <= SENSOR_WINDOW_S]
        inputs = (list(v.inputs) if v is not None else []) + hold_inputs
        res = gestures.detect(window, inputs=inputs, prompt_shown_at=shown_at,
                              robot_session=robot, thresholds=self.th)
        holds = []
        if res.holds:
            new = [h for h in res.holds
                   if self.robot_since is not None and h[0] >= self.robot_since
                   and (self.last_hold_at is None or h[0] > self.last_hold_at)]
            if new:
                self.last_hold_at = max(h[0] for h in res.holds)
                gesture = new[0][1]
                if self._move_in_flight() or self.live_hold:
                    holds.append(HOLD_REASONS.get(gesture, "glasses_hold"))
                elif self.duck_tier is not None:
                    self._robot_card(["DUCK HOLD", self.duck_tier, "NO MOVE IN FLIGHT",
                                      "nothing sent"], 1, defer=False, slot=SLOT_DUCK)
                else:
                    self._robot_card(["SIM HOLD", "NO MOVE IN FLIGHT", "nothing sent"], 1,
                                     defer=False)
            return holds  # a HOLD never answers a prompt, and it beats approval
        if v is not None and shown_at is not None and res.approvals:
            # detect() already counts only nods that start 1 s after shown_at.
            if v.req["source"] == "robot-phone":
                self._phone_signal(v, v.req["phone_intent"])
                self._end(v, "observed", "approve_observed", now, gesture=res.approvals[0][1])
            else:
                self._end(v, "allow", "approved", now, gesture=res.approvals[0][1])
        return holds

    def _run_holds(self, reasons):
        """Sends HOLD requests outside the lock, then the alert (HOLD first)."""
        for reason in reasons:
            resp, err = None, None
            with self._lock:
                self.holds_requested.append(reason)
            if self.hold_sink is None:
                err = "no hold sink"
            else:
                try:
                    resp = self.hold_sink(reason)
                except Exception as exc:  # report, never retry blindly
                    err = str(exc) or exc.__class__.__name__
            with self._lock:
                if err is None and isinstance(resp, dict) and isinstance(resp.get("rows"), list):
                    # duck.py: it says what it sent (robot.stop) and draws its own card.
                    self._send(alert_frames(str(resp.get("alert") or "STOP SENT"), 3, self.kinds))
                    self._robot_card([str(r)[:LINE_MAX] for r in resp["rows"][:4]], 0,
                                     slot=resp.get("slot", SLOT_ROBOT))
                    continue
                if err is not None:
                    log.warning("HOLD not confirmed (%s): %s", reason, err)
                    self._send(alert_frames("HOLD NOT SENT", 3, self.kinds))
                    self._robot_card([self._hold_word(), "NOT SENT", err[:LINE_MAX], "not an E-stop"], 0)
                    continue
                self._send(alert_frames("HOLD SENT", 3, self.kinds))
                if isinstance(resp, dict) and resp.get("hold_latched") is True:
                    self._send(alert_frames("HOLD CONFIRMED", 3, self.kinds))
                    rows = [self._hold_word(), "CONFIRMED BY GATE", "software hold,", "not an E-stop"]
                else:
                    rows = [self._hold_word(), "NOT CONFIRMED", "check the gate", "not an E-stop"]
                self._robot_card(rows, 0)

    def _hold_word(self):
        return "HOLD (LIVE GATE)" if self.live_hold else "SIM HOLD"

    def _robot_card(self, rows, ttl_code, defer=True, slot=SLOT_ROBOT):
        """Draws a card in slot 5 without covering a prompt that is drawn there.

        In the Card fallback a robot prompt lives in slot 5 and can still be
        answered, so a notice must not replace it. Then the notice goes out
        as an Alert overlay (the prompt stays in its slot underneath), and,
        with `defer`, the card itself waits until the prompt ends.
        """
        v = self.visible
        if v is not None and v.mode == "card4" and v.slot == slot:
            self._send(alert_frames(" ".join(r for r in rows[:2] if r), 1, self.kinds))
            if defer:
                self.notes.append(card_frames(slot, rows, ttl_code, self.kinds))
            return
        self._send(card_frames(slot, rows, ttl_code, self.kinds))


def _acts(req):
    """A prompt that asks for a robot or duck action (not a pager prompt)."""
    return bool(req.get("robot")) or req.get("source") == "duck"


# ----- HTTP ---------------------------------------------------------------------

def _client_gone(sock):
    try:
        readable, _, _ = select.select([sock], [], [], 0)
        if not readable:
            return False
        return sock.recv(1, socket.MSG_PEEK) == b""
    except (OSError, ValueError):
        return True


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "agent-host/" + VERSION

    def log_message(self, fmt, *args):
        log.debug("%s %s", self.address_string(), fmt % args)

    def _json(self, status, obj, close=False):
        body = json.dumps(obj, separators=(",", ":")).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        if close:
            self.send_header("Connection", "close")
            self.close_connection = True
        self.end_headers()
        self.wfile.write(body)

    def _error(self, status, code, message):
        # The body may be unread; close so it is never parsed as a request.
        self._json(status, {"error": message, "code": code}, close=True)

    def _browser(self):
        # agent-host has no browser clients.
        if self.headers.get("Origin") is not None or self.headers.get("Sec-Fetch-Site") is not None:
            self._error(403, "browser_refused", "agent-host accepts no browser requests")
            return True
        return False

    def do_GET(self):
        if self._browser():
            return
        path = urlsplit(self.path).path
        if path == "/state":
            self._json(200, self.server.core.state())
            return
        if path == SIGNALS_PATH:
            try:
                after = int((parse_qs(urlsplit(self.path).query).get("after") or ["0"])[0])
            except ValueError:
                self._error(400, "bad_query", "after must be a whole number")
                return
            self._json(200, self.server.core.signals_after(after))
            return
        self._error(404, "not_found", f"unknown endpoint {path}")

    def do_OPTIONS(self):
        self._error(403, "browser_refused", "agent-host accepts no browser requests")

    def do_POST(self):
        if self._browser():
            return
        path = urlsplit(self.path).path
        robot = getattr(self.server, "robot", None)
        duck = getattr(self.server, "duck", None)
        if path not in ("/prompt", "/notify") \
                and not (path in (ROBOT_PATH, FULL_AUTO_PATH) and robot is not None) \
                and not (path == DUCK_PATH and duck is not None):
            self._error(404, "not_found", f"unknown endpoint {path}")
            return
        ctype = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        if ctype != "application/json":
            self._error(415, "unsupported_media_type", "Content-Type must be application/json")
            return
        try:
            length = int(self.headers.get("Content-Length", ""))
        except ValueError:
            self._error(411, "length_required", "Content-Length is required")
            return
        if length < 0 or length > MAX_BODY_BYTES:
            self._error(413, "too_large", f"body must be at most {MAX_BODY_BYTES} bytes")
            return
        try:
            body = json.loads(self.rfile.read(length).decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            self._error(400, "bad_json", "body is not valid JSON")
            return
        try:
            if path == "/notify":
                self._json(200, self.server.core.notify(validate_notify(body)))
            elif path == ROBOT_PATH:
                self._robot_plan(robot, body)
            elif path == FULL_AUTO_PATH:
                self._full_auto(robot, body)
            elif path == DUCK_PATH:
                self._robot_plan(duck, body)
            else:
                self._prompt(validate_prompt(body))
        except RequestError as exc:
            self._error(exc.status, exc.code, exc.message)

    def _robot_plan(self, robot, body):
        # Only with --robot (or --duck). The wearer still has to approve the card.
        try:
            out = robot.propose(body)
        except ValueError as exc:  # robot.PlanError
            raise RequestError(422, "bad_plan", str(exc))
        if out.get("status") == "busy":
            raise RequestError(409, "busy", out["reason"])
        try:
            self._json(200, out)
        except OSError:
            pass

    def _full_auto(self, robot, body):
        # Only with --robot. The glasses ask; the phone unlocks with Face ID.
        m = body.get("lease_minutes", 60) if isinstance(body, dict) else None
        if not _is_int(m) or not 1 <= m <= MAX_LEASE_MIN:
            raise RequestError(422, "bad_field", f"lease_minutes must be 1..{MAX_LEASE_MIN}")
        out = robot.request_full_auto(m)
        if out.get("status") == "busy":
            raise RequestError(409, "busy", out["reason"])
        try:
            self._json(200, out)
        except OSError:
            pass

    def _prompt(self, req):
        core = self.server.core
        try:
            p = core.submit(req)
        except QueueFull:
            self._error(503, "queue_full", f"at most {core.max_queue} prompts may wait")
            return
        while not core.wait(p, WAIT_SLICE_S):
            if self.server.stopping.is_set():
                core.cancel(p, "host_error")
            elif _client_gone(self.connection):
                core.cancel(p, "cancelled")
        try:
            self._json(200, p.result)
        except OSError:
            pass  # the caller is gone; the prompt already ended as cancelled


class AgentHostServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True
    address_family = socket.AF_INET

    def __init__(self, address, core, robot=None, duck=None):
        self.core = core
        self.robot = robot  # robot.RobotPlugin, only with --robot
        self.duck = duck  # duck.DuckPlugin, only with --duck
        self.stopping = threading.Event()
        super().__init__(address, Handler)


def make_server(core, host=BIND_HOST, port=BIND_PORT, robot=None, duck=None):
    """The only way to bind. Refuses every address except 127.0.0.1."""
    if host != BIND_HOST:
        raise ValueError("agent-host binds 127.0.0.1 only")
    if robot is not None and duck is not None:
        raise ValueError("--robot and --duck cannot run together: there is one hold sink")
    return AgentHostServer((BIND_HOST, port), core, robot, duck)


# ----- bridge client ------------------------------------------------------------

def parse_sse(lines):
    """Yields (event_name, data_str) from an iterable of SSE text lines."""
    name, data = None, []
    for raw in lines:
        line = raw.rstrip("\r\n")
        if not line:
            if data:
                yield (name or "message", "\n".join(data))
            name, data = None, []
            continue
        if line.startswith(":"):
            continue
        field, _, value = line.partition(":")
        value = value[1:] if value.startswith(" ") else value
        if field == "event":
            name = value
        elif field == "data":
            data.append(value)


def dispatch(core, name, data):
    """Feeds one /input SSE event to the core. Bad data is dropped."""
    try:
        d = json.loads(data)
    except ValueError:
        return
    if not isinstance(d, dict):
        return
    if name == "link" and d.get("state") in ("live", "down"):
        core.on_link(d["state"], d.get("transport", "none"))
    elif name == "about":
        core.on_about(d.get("about"))
    elif name == "heartbeat":
        core.on_heartbeat()
    elif name == "sensors" and _is_int(d.get("yaw_cd")) and _is_int(d.get("pitch_cd")):
        core.on_sensors(d["yaw_cd"] / 100.0, d["pitch_cd"] / 100.0)
    elif name == "event" and _is_int(d.get("event_kind")) and isinstance(d.get("label"), str):
        core.on_event(d["event_kind"], d["label"])


def _loopback_url(url):
    parts = urlsplit(url)
    if parts.scheme != "http" or parts.hostname not in LOOPBACK_NAMES:
        raise ValueError("the bridge must be an http:// loopback URL")
    return parts.hostname, parts.port or 80


class BridgeOutput:
    """Posts frames to <bridge>/frame."""

    def __init__(self, url):
        self.host, self.port = _loopback_url(url)

    def __call__(self, frames):
        body = json.dumps({"frames": [f.hex() for f in frames]}).encode("utf-8")
        conn = http.client.HTTPConnection(self.host, self.port, timeout=2)
        try:
            conn.request("POST", "/frame", body=body, headers={"Content-Type": "application/json"})
            resp = conn.getresponse()
            resp.read()
            return resp.status == 200
        finally:
            conn.close()


def run_bridge_input(core, url, stop):
    """Reads <bridge>/input until `stop` is set. A dropped stream is link down."""
    host, port = _loopback_url(url)
    while not stop.is_set():
        conn = http.client.HTTPConnection(host, port, timeout=20)
        try:
            conn.request("GET", "/input", headers={"Accept": "text/event-stream"})
            resp = conn.getresponse()
            if resp.status != 200:
                raise OSError(f"/input returned {resp.status}")
            lines = (raw.decode("utf-8", "replace") for raw in iter(resp.fp.readline, b""))
            for name, data in parse_sse(lines):
                dispatch(core, name, data)
                if stop.is_set():
                    break
        except (OSError, http.client.HTTPException) as exc:
            log.info("bridge input: %s", exc)
        finally:
            conn.close()
        core.on_link("down")
        stop.wait(1.0)


def build_parser():
    p = argparse.ArgumentParser(
        description="agent-host for the draft 0.6 pager. Binds 127.0.0.1:8773 only.")
    p.add_argument("--bridge", default=DEFAULT_BRIDGE,
                   help="hosts/sim/bridge.py URL, loopback only (default %(default)s)")
    p.add_argument("--robot", action="store_true",
                   help="load robot.py: POST /robot/plan, POST /robot/full-auto and the HOLD sink "
                        "(SIM moves run here; real moves and full auto are approved on the phone)")
    p.add_argument("--gate", default="http://127.0.0.1:8785",
                   help="robot-gate URL for --robot, loopback only (default %(default)s)")
    duck = p.add_argument_group("duck (duck.py; one duck, never with --robot)")
    duck.add_argument("--duck", action="store_true",
                      help="load duck.py: POST /duck/plan and a hold sink that sends robot.stop")
    duck.add_argument("--duck-practice", metavar="PATH",
                      help="duckbatch's wander practice.py (or its folder) for the practice duck; "
                           "default: the in-repo fake duck")
    duck.add_argument("--duck-mock", metavar="SOCKET",
                      help="duck-studio bridge/mock-robotd.py's Unix socket path")
    duck.add_argument("--duck-lane", action="store_true",
                      help="a REAL duck through the rendezvous lane (needs the two flags below)")
    duck.add_argument("--duck-lane-lib", metavar="PATH",
                      help="duckbatch's wander/lane_api.py (or its folder)")
    duck.add_argument("--duck-token-file", metavar="PATH",
                      help="the operator's own token file; agent-host passes the path, never reads it")
    duck.add_argument("--duck-peer", metavar="ID",
                      help="which duck on the lane, as the rendezvous lists it")
    duck.add_argument("--duck-allow-walk", action="store_true",
                      help="allow capped walks (0.10 m/s, 3 s, 0.3 m) on the REAL duck; "
                           "the practice and mock ducks always allow them")
    duck.add_argument("--duck-no-status", action="store_true",
                      help="do not draw the duck glance card (slot 6)")
    p.add_argument("--decision-log", metavar="FILE",
                   help="append one JSON line per finished prompt (who answered, how, how fast)")
    p.add_argument("-v", "--verbose", action="store_true")
    return p


def main(argv=None):
    args = build_parser().parse_args(argv)
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO,
                        format="%(asctime)s agent-host %(levelname)s %(message)s")
    try:
        output = BridgeOutput(args.bridge)
    except ValueError as exc:
        sys.exit(str(exc))
    # The hold sink comes from robot.py, only with --robot. Without it a HOLD
    # shows HOLD NOT SENT on the glasses and nothing reaches any gate.
    if args.decision_log:
        try:
            handler = logging.FileHandler(args.decision_log, encoding="utf-8")
        except OSError as exc:
            sys.exit(f"--decision-log: {exc}")
        handler.setFormatter(logging.Formatter("%(message)s"))
        decisions.addHandler(handler)
        decisions.setLevel(logging.INFO)
    duck_flags = (args.duck_practice, args.duck_mock, args.duck_lane, args.duck_lane_lib,
                  args.duck_token_file, args.duck_peer, args.duck_allow_walk, args.duck_no_status)
    if any(duck_flags) and not args.duck:
        sys.exit("the --duck-* flags need --duck")
    if args.duck and args.robot:
        sys.exit("--robot and --duck cannot run together: there is one hold sink")
    core = AgentHost(output=output)
    plugin = duck_plugin = None
    if args.duck:
        sys.modules.setdefault("agent_host", sys.modules[__name__])
        import duck  # noqa: E402
        try:
            target = duck.make_target(practice=args.duck_practice, mock=args.duck_mock,
                                      lane=args.duck_lane, lane_lib=args.duck_lane_lib,
                                      token_file=args.duck_token_file, peer=args.duck_peer,
                                      allow_walk=args.duck_allow_walk)
            duck_plugin = duck.DuckPlugin(core, target).attach()
        except (ValueError, ImportError, OSError, SyntaxError) as exc:
            sys.exit(f"--duck: {exc}")
        log.info("duck target %s (%s)", target.name, target.tier)
    if args.robot:
        # robot.py imports agent_host; give it this module, not a second copy.
        sys.modules.setdefault("agent_host", sys.modules[__name__])
        import robot  # noqa: E402
        try:
            plugin = robot.RobotPlugin(core, robot.GateClient(args.gate)).attach()
        except ValueError as exc:
            sys.exit(str(exc))
    server = make_server(core, robot=plugin, duck=duck_plugin)
    stop = threading.Event()
    threading.Thread(target=run_bridge_input, args=(core, args.bridge, stop), daemon=True).start()

    def ticker():
        while not stop.wait(0.1):
            core.tick()

    threading.Thread(target=ticker, daemon=True).start()
    if plugin is not None:
        # FULL AUTO state, time left and heartbeat age on the glasses (GET only).
        threading.Thread(target=plugin.watch_full_auto, args=(stop,), daemon=True).start()
    if duck_plugin is not None and not args.duck_no_status:
        threading.Thread(target=duck_plugin.run_status, args=(stop,), daemon=True).start()
    log.info("listening on http://%s:%d (bridge %s)", *server.server_address, args.bridge)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        stop.set()
        server.stopping.set()
        server.shutdown()
        server.server_close()
        if duck_plugin is not None:
            if duck_plugin.core.robot_state == "executing":
                duck_plugin.hold("host_exit")  # robot.stop before the lane closes
            duck_plugin.target.close()


if __name__ == "__main__":
    main()
