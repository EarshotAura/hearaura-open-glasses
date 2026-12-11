#!/usr/bin/env python3
"""robot.py: the agent-host plugin that shows robot proposals on the glasses.

Stdlib only. It talks to robot-gate over loopback HTTP and nothing else,
through these routes:

    GET  /v1/health        GET  /v1/bob/status
    POST /v1/plan/dry-run  POST /v1/plan/execute  POST /v1/hold
    GET  /v1/pending       GET  /v1/autonomy/full-auto
    GET  /v1/audit/receipts?event_prefix=hitl.&limit=50

GateClient refuses any other route before it opens a socket. It sends no
auth or token header of any kind, and every POST body is built here from an
allowlist of fields, so no flag outside that list can reach the gate.

Two flows, picked by the gate's own state:

- SIM (the gate says sim, L0, nothing latched): the wearer approves on the
  glasses and this module runs the plan in simulation, as below.
- PHONE (any other gate): a real move, arming, promotion and full auto are
  decided on the phone with a signed RCAN AUTHORIZE (type 45) and Face ID,
  and robot-gate verifies it. Here: dry-run (nothing moves), draw the card
  with the fields of the phone's approval card, and pass a wearer's approve
  gesture to the phone as an observation (agent_host GET /phone/signals).
  This module never posts /v1/plan/execute for this flow and never sends
  any approval to the gate. It reads the gate's audit (GET) to log the
  AUTHORIZE message_id the phone signed, when there is one.

Full auto (L3_AUTONOMOUS_FROZEN): request_full_auto() shows a card when the
gate offers full auto (its Trust Ladder evidence is in); an approve gesture
asks the phone to open its unlock card, where a fresh Face ID AUTHORIZE turns
it on. watch_full_auto() draws FULL AUTO ON, time left and phone heartbeat
age on the glasses, and arms HOLD: any glasses HOLD goes to /v1/hold, which
ends the lease at the gate.

One proposal runs these steps (states from the interface note, section 4):

1. precheck: GET /v1/health and GET /v1/bob/status. Stop, with an Alert and
   no POST, unless the gate says mode sim, trust level 0 (L0_OBSERVE), not
   hardware eligible, no HOLD or estop latched, no hardware E-stop wiring
   reported, and no last move on hardware. If the glasses are not live, stop
   before any POST too: nobody could answer the card.
2. dry_run: POST /v1/plan/dry-run with the plan. The body bytes are frozen
   here; the same bytes go to execute later.
3. card_shown: a robot prompt in card slot 5 (or kind 8) with
   `SIM MOVE? <hash8>`, `ok:<approved> m:<min margin>`, the first failure or
   the step count, and `SIM no hardware`. A plan the gate did not approve
   gets a deny-only card and is never executed.
4. executing: after the wearer approves, run the precheck again, then POST
   /v1/plan/execute with the frozen bytes. The gate recomputes the plan hash
   and refuses anything it did not approve; this module also checks that the
   reply carries the approved hash.
5. result: GET /v1/health again and draw the outcome with the mode the gate
   reports then. The execute reply has no mode of its own.

HOLD: hold() is agent-host's hold sink. It POSTs /v1/hold with one reason
and returns the reply; agent-host draws `HOLD SENT`, then `HOLD CONFIRMED`
only when `hold_latched` is true. HOLD is a software request with no PL or
SIL credit. It is not an emergency stop and never replaces the hardwired
one. This module never undoes a HOLD: there is no route for it here.
"""
import hashlib
import http.client
import json
import math
import re
import secrets
import threading
import time
from urllib.parse import urlsplit

import agent_host

DEFAULT_GATE = "http://127.0.0.1:8785"
LOOPBACK_HOSTS = ("127.0.0.1", "localhost", "::1")

HEALTH, STATUS = "/v1/health", "/v1/bob/status"
DRY_RUN, EXECUTE, HOLD = "/v1/plan/dry-run", "/v1/plan/execute", "/v1/hold"
PENDING, FULL_AUTO, RECEIPTS = "/v1/pending", "/v1/autonomy/full-auto", "/v1/audit/receipts"
RECEIPTS_QUERY = "?event_prefix=hitl.&limit=50"
ALLOWED_ROUTES = frozenset({
    ("GET", HEALTH), ("GET", STATUS),
    ("POST", DRY_RUN), ("POST", EXECUTE), ("POST", HOLD),
    ("GET", PENDING), ("GET", FULL_AUTO), ("GET", RECEIPTS),
})

HOLD_REASONS = frozenset(agent_host.HOLD_REASONS.values()) | {
    "glasses_hold", "glasses_link_lost", "glasses_sensors_stale",
}

# IntentPlan fields (robot-gate intent.py). Anything else is refused.
PLAN_KEYS = frozenset({"goal", "steps"})
STEP_KEYS = frozenset({"name", "tool", "target_xyz_m", "force_n", "velocity_mps",
                       "postcondition", "max_retries"})
POSTCONDITION_KEYS = frozenset({"gripper_width_mm", "min_load_ratio", "tcp_tolerance_mm",
                                "max_contact_force_n", "camera_object_detected"})
MAX_STEPS = 16
TOOL_RE = re.compile(r"^[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)*$")
HEX64 = re.compile(r"^[0-9a-f]{64}$")

GET_TIMEOUT_S = 3.0
DRY_RUN_TIMEOUT_S = 15.0
EXECUTE_TIMEOUT_S = 30.0
HOLD_TIMEOUT_S = 3.0
CARD_TTL_S = 30
FAIL_CARD_TTL_S = 15
RESULT_TTL_S = 15
PHONE_CARD_TTL_S = 30      # a move's PENDING_AUTH lives 30 s
PHONE_WAIT_MAX_S = 60.0    # how long to watch the gate's audit for the phone's answer
PHONE_POLL_S = 1.0
FULL_AUTO_POLL_S = 1.0
FULL_AUTO_CARD_TTL_S = 6   # the status card vanishes if this watcher stops
DEFAULT_LEASE_MIN = 60
# Speed and force caps by tier (robot-gate trust.py), when the card does not carry them.
TIER_CAPS = {"L1_ATOMIC_ASSIST": (30, 50), "L2_SUPERVISED_CHAIN": (60, 75),
             "L3_AUTONOMOUS_FROZEN": (100, 100)}


class GateError(Exception):
    """A gate call failed. `code` is short enough to draw on the HUD."""

    def __init__(self, code, message=""):
        super().__init__(message or code)
        self.code = code


class PlanError(ValueError):
    pass


# ----- plan --------------------------------------------------------------------

def _number(v, what, lo=None):
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
        raise PlanError(f"{what} must be a finite number")
    if lo is not None and v < lo:
        raise PlanError(f"{what} must be at least {lo}")
    return v


def _text(v, what, max_len=64):
    if not isinstance(v, str) or not v or len(v) > max_len or not v.isprintable():
        raise PlanError(f"{what} must be printable text of 1..{max_len} characters")
    return v


def _only(d, allowed, what):
    if not isinstance(d, dict):
        raise PlanError(f"{what} must be an object")
    extra = sorted(set(d) - allowed)
    if extra:
        raise PlanError(f"{what} has fields this host never sends: {', '.join(extra)}")


def validate_plan(plan):
    """Returns a clean copy of an IntentPlan dict, or raises PlanError.

    Only the IntentPlan fields are kept, so the body can never carry a flag
    the gate would treat as a mode or hardware switch.
    """
    _only(plan, PLAN_KEYS, "plan")
    out = {"goal": _text(plan.get("goal", "unnamed_intent"), "goal")}
    steps = plan.get("steps")
    if not isinstance(steps, list) or not 1 <= len(steps) <= MAX_STEPS:
        raise PlanError(f"steps must be a list of 1..{MAX_STEPS} steps")
    out["steps"] = []
    for i, s in enumerate(steps):
        what = f"steps[{i}]"
        _only(s, STEP_KEYS, what)
        xyz = s.get("target_xyz_m")
        if not isinstance(xyz, list) or len(xyz) != 3:
            raise PlanError(f"{what}.target_xyz_m must be [x, y, z]")
        step = {
            "name": _text(s.get("name", "step"), f"{what}.name"),
            "tool": _text(s.get("tool", "arm.move_bounded"), f"{what}.tool", 48),
            "target_xyz_m": [_number(v, f"{what}.target_xyz_m") for v in xyz],
        }
        if not TOOL_RE.match(step["tool"]):
            raise PlanError(f"{what}.tool must look like arm.move_bounded")
        if "force_n" in s:
            step["force_n"] = _number(s["force_n"], f"{what}.force_n", 0)
        if "velocity_mps" in s:
            step["velocity_mps"] = _number(s["velocity_mps"], f"{what}.velocity_mps", 0)
        if "max_retries" in s:
            r = s["max_retries"]
            if isinstance(r, bool) or not isinstance(r, int) or not 0 <= r <= 5:
                raise PlanError(f"{what}.max_retries must be an integer 0..5")
            step["max_retries"] = r
        pc = s.get("postcondition")
        if pc is not None:
            _only(pc, POSTCONDITION_KEYS, f"{what}.postcondition")
            clean = {}
            for k, v in pc.items():
                if v is None:
                    continue
                if k == "gripper_width_mm":
                    if not isinstance(v, list) or len(v) != 2:
                        raise PlanError(f"{what}.postcondition.{k} must be [lo, hi]")
                    clean[k] = [_number(x, f"{what}.postcondition.{k}") for x in v]
                elif k == "camera_object_detected":
                    clean[k] = _text(v, f"{what}.postcondition.{k}")
                else:
                    clean[k] = _number(v, f"{what}.postcondition.{k}")
            step["postcondition"] = clean
        out["steps"].append(step)
    return out


def plan_body(plan):
    """The exact bytes sent to dry-run and, unchanged, to execute."""
    return json.dumps(validate_plan(plan), separators=(",", ":"), sort_keys=True,
                      allow_nan=False).encode("utf-8")


# ----- gate client -------------------------------------------------------------

def _loopback(url):
    parts = urlsplit(url)
    if parts.scheme != "http" or parts.hostname not in LOOPBACK_HOSTS or parts.path not in ("", "/"):
        raise ValueError("the gate must be an http:// loopback URL with no path")
    return parts.hostname, parts.port or 80


class GateClient:
    """HTTP to robot-gate on loopback. Five routes, no auth headers, no redirects."""

    def __init__(self, url=DEFAULT_GATE):
        self.host, self.port = _loopback(url)

    def _request(self, method, path, body=None, timeout=GET_TIMEOUT_S, query=""):
        if (method, path) not in ALLOWED_ROUTES:
            raise GateError("route_refused", f"{method} {path} is not one of this host's gate routes")
        if query and (method, path, query) != ("GET", RECEIPTS, RECEIPTS_QUERY):
            raise GateError("route_refused", "no query string except the fixed audit one")
        if (method == "GET") != (body is None):
            raise GateError("bad_request", "GET has no body and POST needs one")
        headers = {"Accept": "application/json"}
        if body is not None:
            headers["Content-Type"] = "application/json"
        conn = http.client.HTTPConnection(self.host, self.port, timeout=timeout)
        try:
            conn.request(method, path + query, body=body, headers=headers)
            resp = conn.getresponse()
            raw = resp.read()
        except (OSError, http.client.HTTPException) as exc:
            raise GateError("unreachable", str(exc) or exc.__class__.__name__) from exc
        finally:
            conn.close()
        if resp.status == 401:
            # Stop. This host never looks for a token.
            raise GateError("unauthorized", "the gate asked for a token; stopping")
        if resp.status != 200:
            raise GateError(f"http_{resp.status}", raw[:200].decode("utf-8", "replace"))
        try:
            data = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError) as exc:
            raise GateError("bad_json", "the gate reply is not JSON") from exc
        if not isinstance(data, dict):
            raise GateError("bad_json", "the gate reply is not an object")
        return data

    def health(self):
        return self._request("GET", HEALTH)

    def bob_status(self):
        return self._request("GET", STATUS)

    def dry_run(self, body):
        return self._request("POST", DRY_RUN, body, DRY_RUN_TIMEOUT_S)

    def execute(self, body):
        return self._request("POST", EXECUTE, body, EXECUTE_TIMEOUT_S)

    def pending(self):
        return self._request("GET", PENDING)

    def full_auto(self):
        return self._request("GET", FULL_AUTO)

    def hitl_receipts(self):
        return self._request("GET", RECEIPTS, query=RECEIPTS_QUERY)

    def hold(self, reason):
        if reason not in HOLD_REASONS:
            raise GateError("bad_reason", f"unknown HOLD reason {reason!r}")
        body = json.dumps({"reason": reason}, separators=(",", ":")).encode("utf-8")
        return self._request("POST", HOLD, body, HOLD_TIMEOUT_S)


# ----- pre-check ---------------------------------------------------------------

def check_gate(health, status):
    """Returns the first reason the gate is not in sim at L0, or None.

    Fields and values are the W0 interface note, section 5.1. The plan's
    `live` and `hardware_estop_present` do not exist on robot-gate 0.7.3; if
    either ever appears and is not false, that also stops the flow.
    """
    def is_false(d, k):
        return d.get(k) is False

    if health.get("ok") is not True:
        return "gate not ok"
    if health.get("mode") != "sim":
        return f"mode {str(health.get('mode'))[:14]}"
    if not is_false(health, "estop_latched"):
        return "estop latched"
    wd = health.get("watchdog")
    if not isinstance(wd, dict) or not is_false(wd, "is_hardware_estop"):
        return "hw estop reported"
    if status.get("trust_level") != 0 or isinstance(status.get("trust_level"), bool):
        return f"trust {str(status.get('trust_level'))[:14]}"
    if status.get("trust_level_name") != "L0_OBSERVE":
        return "trust not L0"
    if not is_false(status, "hardware_eligible"):
        return "hardware eligible"
    if not is_false(status, "hold_latched"):
        return "hold latched"
    if not is_false(status, "is_hardware_estop"):
        return "hw estop reported"
    last = status.get("last_move")
    if last is not None:
        if not isinstance(last, dict) or last.get("executed_on_hardware", False) is not False:
            return "last move on hw"
    for d in (health, status):
        for k in ("live", "hardware_estop_present"):
            if k in d and d[k] is not False:
                return f"{k} set"[:21]
    return None


def phone_block(health, status):
    """The first reason a PHONE flow may not even dry-run, or None.

    The phone flow never moves anything from here, so it needs only a gate
    that answers and has no HOLD or E-stop latch.
    """
    if health.get("ok") is not True:
        return "gate not ok"
    if health.get("estop_latched") is not False:
        return "estop latched"
    if status.get("hold_latched") is not False:
        return "hold latched"
    return None


def _num(v):
    return v if isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) else None


def phone_card(dry, goal, n_steps, gate_mode):
    """The phone approval card's fields, from the gate's dry-run reply, and its glasses rows.

    Field names follow the cockpit card (verdict, clearance, caps, action,
    plan hash, model, expiry, PENDING_AUTH message_id). The glasses show them;
    only the phone, after checking the cell key's signature, can approve.
    """
    pa = dry.get("pending_auth") if isinstance(dry.get("pending_auth"), dict) else {}
    cmd = pa.get("original_command") if isinstance(pa.get("original_command"), dict) else {}
    params = cmd.get("parameters") if isinstance(cmd.get("parameters"), dict) else {}
    margin = _num(params.get("margin_m"))
    if margin is None:
        margin = _num(params.get("min_cbf_margin_m"))
    if margin is None:
        margin = _num(dry.get("min_cbf_margin_m"))
    tier = str(params.get("trust_tier") or "")
    caps = TIER_CAPS.get(tier, (None, None))
    speed = _num(params.get("speed_cap_pct"))
    torque = _num(params.get("torque_cap_pct"))
    speed = caps[0] if speed is None else speed
    torque = caps[1] if torque is None else torque
    approved = dry.get("approved") is True
    card = {
        "verdict": "ALLOW" if approved else "DENY",
        "clearance_mm": None if margin is None else int(round(margin * 1000)),
        "speed_cap_pct": speed, "torque_cap_pct": torque, "trust_tier": tier or None,
        "action": f"{goal}, {n_steps} step{'s' if n_steps != 1 else ''}",
        "plan_hash": dry.get("plan_hash"),
        "model_id": str(pa.get("model_id") or dry.get("model_id") or "unknown"),
        "expires_at_ms": pa.get("expires_at_ms"),
        "pending_auth_message_id": pa.get("message_id") if isinstance(pa.get("message_id"), str) else None,
        "gate_mode": gate_mode,
    }
    word = "SIM" if gate_mode == "sim" else "LIVE"
    first = card["verdict"]
    if card["clearance_mm"] is not None:
        first += f" {card['clearance_mm']}mm"
    if speed is not None and torque is not None:
        first += f" {int(speed)}/{int(torque)}%"
    rows = [f"{word} MOVE? {str(card['plan_hash'])[:8]}", _fit(first),
            _fit(f"{goal} by {card['model_id']}")]
    return card, rows


def full_auto_rows(st):
    """Four glasses rows for the gate's full-auto state (GET /v1/autonomy/full-auto)."""
    if st.get("full_auto_on") is not True:
        end = st.get("last_end") if isinstance(st.get("last_end"), dict) else {}
        why = end.get("code") or end.get("reason") or "off"
        return ["FULL AUTO OFF", _fit(str(why)), "re-enter: Face ID", "on the phone"]
    left = st.get("time_left_s")
    left = int(left) if _num(left) is not None else 0
    age = _num(st.get("heartbeat_age_s"))
    timeout = _num(st.get("heartbeat_timeout_s")) or 30
    when = f"{left // 60} min left" if left >= 120 else f"{left} s left"
    phone = "phone ?" if age is None else f"phone {int(age)}s/{int(timeout)}s"
    return ["FULL AUTO ON", when, phone, "HOLD ends it"]


# ----- the plugin ----------------------------------------------------------------

def _fmt_margin(m):
    if isinstance(m, bool) or not isinstance(m, (int, float)) or not math.isfinite(m):
        return "?"
    return f"{m:.3f}"


def _fit(text):
    """Display text for one HUD row. Gate messages are shown, not approved, so a cut is fine."""
    text = " ".join(str(text).split())
    return text if len(text) <= agent_host.LINE_MAX else text[:agent_host.LINE_MAX - 1].rstrip() + "~"


class RobotPlugin:
    """Runs one SIM proposal at a time and serves as agent-host's hold sink."""

    def __init__(self, core, gate, wall_clock=time.time, card_ttl_s=CARD_TTL_S, max_wait_s=None,
                 phone_wait_s=PHONE_WAIT_MAX_S, phone_poll_s=PHONE_POLL_S):
        self.core = core
        # Real-time cap on waiting for the card; default twice the TTL plus 5 s.
        self.max_wait_s = max_wait_s
        self.gate = gate
        self.wall_clock = wall_clock
        self.card_ttl_s = card_ttl_s
        self._busy = threading.Lock()
        self.history = []  # outcomes, newest last
        self.phone_wait_s = phone_wait_s
        self.phone_poll_s = phone_poll_s
        self._full_auto_on = False
        self._full_auto_lease = None

    # agent-host calls this, only while a move is in flight.
    def hold(self, reason):
        return self.gate.hold(reason)

    def attach(self):
        self.core.hold_sink = self.hold
        return self

    def busy(self):
        return self._busy.locked()

    def propose(self, plan, session_id=None):
        """Runs one proposal to the end. Returns an outcome dict; never raises for gate errors."""
        body = plan_body(plan)  # PlanError (a ValueError) before any gate call
        if not self._busy.acquire(blocking=False):
            return {"status": "busy", "reason": "a robot proposal is already running"}
        try:
            out = self._run(body, session_id or "run-" + secrets.token_hex(4))
        finally:
            self.core.set_robot_state("idle")
            self._busy.release()
        self.history.append(out)
        return out

    # ----- steps -----

    def _alert(self, title, line, severity=2, source="robot"):
        self._notify({"kind": "alert", "title": title, "lines": [_fit(line)], "severity": severity},
                     source)

    def _card(self, title, lines, source="robot", slot=agent_host.SLOT_ROBOT, ttl_s=RESULT_TTL_S):
        self._notify({"kind": "card", "slot": slot, "title": title,
                      "lines": [_fit(x) for x in lines], "ttl_s": ttl_s}, source)

    def _notify(self, fields, source="robot"):
        req = dict(fields, source=source, session_id="robot")
        try:
            self.core.notify(agent_host.validate_notify(req))
        except agent_host.RequestError:
            pass  # a bad HUD line must never change what the gate was asked

    def _precheck(self):
        """Returns (why not SIM, why not even PHONE, health). A gate error stops both."""
        try:
            health = self.gate.health()
            status = self.gate.bob_status()
        except GateError as exc:
            return exc.code, exc.code, None
        self.core.set_gate({
            "mode": str(health.get("mode")),
            "trust_level": status.get("trust_level") if isinstance(status.get("trust_level"), int) else -1,
            "estop_latched": health.get("estop_latched") is not False,
            "checked_ms": int(self.wall_clock() * 1000),
        })
        return check_gate(health, status), phone_block(health, status), health

    def _run(self, body, session_id):
        core = self.core
        core.set_robot_state("precheck")
        if not core.state()["sensors_fresh"]:
            self._alert("SIM GATE CHECK", "glasses not live")
            return {"status": "aborted", "reason": "not_live"}
        why, phone_why, health = self._precheck()
        if why is not None and phone_why is None:
            # Not SIM at L0: the phone decides. Nothing here can make it move.
            return self._run_phone(body, session_id, str(health.get("mode")))
        if why is not None:
            self._alert("SIM GATE CHECK FAIL", why)
            return {"status": "aborted", "reason": why}
        return self._run_sim(body, session_id)

    def _run_sim(self, body, session_id):
        """SIM at L0 only: the wearer approves on the glasses and the gate simulates."""
        core = self.core
        core.set_robot_state("dry_run")
        try:
            dry = self.gate.dry_run(body)
        except GateError as exc:
            self._alert("SIM DRY-RUN FAIL", exc.code)
            return {"status": "error", "reason": exc.code}
        approved = dry.get("approved") is True
        plan_hash = dry.get("plan_hash")
        if not isinstance(plan_hash, str) or not HEX64.match(plan_hash):
            self._alert("SIM DRY-RUN FAIL", "bad plan hash")
            return {"status": "error", "reason": "bad_plan_hash", "dry_run": dry}
        hash8 = plan_hash[:8]
        pa = dry.get("pending_auth") if isinstance(dry.get("pending_auth"), dict) else {}
        pa_id = pa.get("message_id") if isinstance(pa.get("message_id"), str) else None
        failures = dry.get("failures") if isinstance(dry.get("failures"), list) else []
        if approved:
            third = f"steps {dry.get('checked_steps')}"
        else:
            third = failures[0] if failures else "not approved"
        prompt = agent_host.validate_prompt({
            "source": "robot", "session_id": session_id[:64], "agent_label": hash8,
            "title": f"SIM MOVE? {hash8}",
            "lines": [_fit(f"ok:{'true' if approved else 'false'} m:{_fmt_margin(dry.get('min_cbf_margin_m'))}"),
                      _fit(third)],
            "answers": "approve_deny" if approved else "deny_only",
            "ttl_s": self.card_ttl_s if approved else FAIL_CARD_TTL_S,
            "robot": True, "plan_hash": plan_hash, "pending_auth_message_id": pa_id,
        })

        core.set_robot_state("card_shown")
        try:
            p = core.submit(prompt)
        except agent_host.QueueFull:
            self._alert("SIM MOVE SKIPPED", "prompt queue full")
            return {"status": "aborted", "reason": "queue_full", "plan_hash": plan_hash}
        cap = self.max_wait_s if self.max_wait_s is not None else 2 * prompt["ttl_s"] + 5
        deadline = time.monotonic() + cap
        while not core.wait(p, agent_host.WAIT_SLICE_S):
            if time.monotonic() > deadline:
                core.cancel(p, "host_error")
        result = p.result
        outcome = {"plan_hash": plan_hash, "dry_run": dry, "prompt": result}
        if not approved:
            return dict(outcome, status="not_approved", reason=third)
        if result["decision"] != "allow":
            return dict(outcome, status="denied", reason=result["reason"])

        # Approved inside the TTL. Check the gate again: it may have changed
        # while the card was up. Only SIM at L0 may run from a glasses approval.
        why, _, _ = self._precheck()
        if why is not None:
            self._alert("SIM GATE CHECK FAIL", why)
            return dict(outcome, status="aborted", reason=why)

        core.set_robot_state("executing")
        try:
            ex = self.gate.execute(body)  # the same bytes the gate dry-ran
        except GateError as exc:
            core.set_robot_state("result")
            self._alert("SIM RESULT UNKNOWN", exc.code, severity=3)
            return dict(outcome, status="error", reason=exc.code)
        core.set_robot_state("result")
        outcome["execute"] = ex
        try:
            mode_after = str(self.gate.health().get("mode"))
        except GateError as exc:
            mode_after = "unknown"
            self._alert("SIM GATE CHECK", exc.code)
        outcome["mode_after"] = mode_after
        if ex.get("plan_hash") != plan_hash:
            self._alert("SIM HASH MISMATCH", f"{hash8} approved", severity=3)
            return dict(outcome, status="failed", reason="hash_mismatch")
        if mode_after != "sim":
            self._alert("SIM GATE MODE CHANGED", f"mode {mode_after}", severity=3)
        ok = ex.get("succeeded") is True
        done = f"{ex.get('completed_steps')}/{ex.get('total_steps')} steps"
        detail = ex.get("error")
        if not detail:
            records = ex.get("step_records") if isinstance(ex.get("step_records"), list) else []
            denied = [r for r in records if isinstance(r, dict) and r.get("decision") == "DENY"]
            detail = "gate DENY" if denied else f"gate mode {mode_after}"
        self._card(f"SIM {'DONE' if ok else 'FAIL'} {hash8}", [done, str(detail)])
        return dict(outcome, status="executed" if ok else "failed",
                    reason="succeeded" if ok else _fit(detail))

    # ----- PHONE flow: the phone decides with a signed AUTHORIZE -----

    def _run_phone(self, body, session_id, gate_mode):
        core = self.core
        core.set_live_hold("phone_card", True)  # any HOLD gesture goes to the gate now
        try:
            return self._phone_flow(body, session_id, gate_mode)
        finally:
            core.set_live_hold("phone_card", False)

    def _phone_flow(self, body, session_id, gate_mode):
        core = self.core
        core.set_robot_state("dry_run")
        try:
            dry = self.gate.dry_run(body)  # nothing moves on a dry run
        except GateError as exc:
            self._alert("LIVE DRY-RUN FAIL", exc.code, source="robot-phone")
            return {"status": "error", "reason": exc.code, "flow": "phone"}
        plan_hash = dry.get("plan_hash")
        if not isinstance(plan_hash, str) or not HEX64.match(plan_hash):
            self._alert("LIVE DRY-RUN FAIL", "bad plan hash", source="robot-phone")
            return {"status": "error", "reason": "bad_plan_hash", "flow": "phone"}
        plan = json.loads(body)
        card, rows = phone_card(dry, plan["goal"], len(plan["steps"]), gate_mode)
        approved = card["verdict"] == "ALLOW"
        outcome = {"flow": "phone", "plan_hash": plan_hash, "dry_run": dry, "card": card}
        if approved and card["pending_auth_message_id"] is None:
            # An older gate with no AUTHORIZE support: nobody can approve this here.
            self._alert("PHONE APPROVAL N/A", "gate has no AUTHORIZE", source="robot-phone")
            return dict(outcome, status="aborted", reason="no_pending_auth")
        failures = dry.get("failures") if isinstance(dry.get("failures"), list) else []
        if not approved:
            rows[2] = _fit(failures[0] if failures else "not approved")
        prompt = agent_host.validate_prompt({
            "source": "robot-phone", "session_id": session_id[:64], "agent_label": plan_hash[:8],
            "title": rows[0], "lines": rows[1:3],
            "answers": "approve_deny" if approved else "deny_only",
            "ttl_s": PHONE_CARD_TTL_S if approved else FAIL_CARD_TTL_S,
            "robot": True, "plan_hash": plan_hash, "phone_intent": "approve",
            "pending_auth_message_id": card["pending_auth_message_id"],
        })
        core.set_robot_state("card_shown")
        result = self._show_and_wait(prompt)
        if result is None:
            self._alert("LIVE MOVE SKIPPED", "prompt queue full", source="robot-phone")
            return dict(outcome, status="aborted", reason="queue_full")
        outcome["prompt"] = result
        if not approved:
            return dict(outcome, status="not_approved", reason=rows[2])
        if result["decision"] != "observed":
            # DENY was passed to the phone as a signal; the gate item expires on its own.
            return dict(outcome, status="denied", reason=result["reason"])
        self._card(f"ON PHONE {plan_hash[:8]}", ["Face ID to approve", "glasses: HOLD only"],
                   source="robot-phone")
        answer = self._watch_phone(card["pending_auth_message_id"], card["expires_at_ms"])
        entry = {"kind": "phone_outcome", "source": "robot-phone", "plan_hash": plan_hash,
                 "pending_auth_message_id": card["pending_auth_message_id"], **answer}
        self.core.record(entry)
        word = {"authorized": "PHONE APPROVED", "rejected": "PHONE REJECTED"}.get(
            answer["outcome"], "PHONE NO ANSWER")
        mid = answer.get("authorize_message_id")
        self._card(f"{word}", [plan_hash[:8], f"AUTHORIZE {mid[:8]}" if mid else answer["outcome"]],
                   source="robot-phone")
        return dict(outcome, status="sent_to_phone", reason=answer["outcome"], phone=answer)

    def _show_and_wait(self, prompt):
        core = self.core
        try:
            p = core.submit(prompt)
        except agent_host.QueueFull:
            return None
        cap = self.max_wait_s if self.max_wait_s is not None else 2 * prompt["ttl_s"] + 5
        deadline = time.monotonic() + cap
        while not core.wait(p, agent_host.WAIT_SLICE_S):
            if time.monotonic() > deadline:
                core.cancel(p, "host_error")
        return p.result

    def _watch_phone(self, pending_id, expires_at_ms):
        """Reads the gate's audit (GET) for the phone's answer to one PENDING_AUTH.

        Returns {"outcome": authorized | rejected | replaced | expired | unknown,
        "authorize_message_id": the AUTHORIZE message_id when the gate logged one}.
        """
        left = self.phone_wait_s
        if isinstance(expires_at_ms, int) and not isinstance(expires_at_ms, bool):
            left = min(left, max(0.0, expires_at_ms / 1000.0 - self.wall_clock()) + 5.0)
        deadline = time.monotonic() + left
        while True:
            try:
                rows = self.gate.hitl_receipts().get("receipts")
            except GateError:
                rows = None
            for rec in rows if isinstance(rows, list) else []:
                d = rec.get("details") if isinstance(rec, dict) else None
                if not isinstance(d, dict) or d.get("pending_message_id") != pending_id:
                    continue
                if rec.get("event") == "hitl.authorize" and rec.get("decision") == "ALLOW":
                    return {"outcome": "authorized", "authorize_message_id": d.get("authority"),
                            "principal": d.get("principal"), "audit_hash": rec.get("hash")}
                if rec.get("event") == "hitl.reject":
                    return {"outcome": "rejected", "authorize_message_id": d.get("authority"),
                            "principal": d.get("principal"), "audit_hash": rec.get("hash")}
            try:
                pend = self.gate.pending().get("pending")
                pend_id = (pend.get("pending_auth") or {}).get("message_id") if isinstance(pend, dict) else None
            except GateError:
                pend_id = pending_id
            if pend_id != pending_id and rows is not None:
                return {"outcome": "replaced" if pend_id else "expired", "authorize_message_id": None}
            if time.monotonic() >= deadline:
                return {"outcome": "expired" if rows is not None else "unknown",
                        "authorize_message_id": None}
            time.sleep(self.phone_poll_s)

    # ----- full auto: requested here, unlocked on the phone, ended by any HOLD -----

    def request_full_auto(self, lease_minutes=DEFAULT_LEASE_MIN):
        """Shows the full-auto card when the gate offers it. The approve gesture only asks the
        phone to open its unlock card; full auto starts after a fresh Face ID AUTHORIZE there."""
        if not self._busy.acquire(blocking=False):
            return {"status": "busy", "reason": "a robot proposal is already running"}
        try:
            return self._request_full_auto(int(lease_minutes))
        finally:
            self.core.set_robot_state("idle")
            self._busy.release()

    def _request_full_auto(self, minutes):
        core = self.core
        if not core.state()["sensors_fresh"]:
            return {"status": "aborted", "reason": "not_live"}
        try:
            st = self.gate.full_auto()
        except GateError as exc:
            self._alert("FULL AUTO N/A", exc.code, source="robot-phone")
            return {"status": "error", "reason": exc.code}
        if st.get("full_auto_on") is True:
            return {"status": "already_on", "full_auto": st}
        if st.get("offered") is not True:
            blockers = st.get("offer_blockers") if isinstance(st.get("offer_blockers"), list) else []
            self._alert("FULL AUTO NOT OFFERED", blockers[0] if blockers else "not earned",
                        source="robot-phone")
            return {"status": "not_offered", "blockers": blockers}
        # A local id for this request; the gate binds the lease itself.
        req_id = hashlib.sha256(json.dumps({"tool_name": "autonomy.lease", "lease_minutes": minutes,
                                            "at_ms": int(self.wall_clock() * 1000)},
                                           sort_keys=True).encode()).hexdigest()
        prompt = agent_host.validate_prompt({
            "source": "robot-phone", "session_id": "full-auto-" + req_id[:8], "agent_label": "FULL AUTO",
            "title": f"FULL AUTO? {minutes} min", "lines": ["frozen skills only", "phone = dead-man"],
            "answers": "approve_deny", "ttl_s": PHONE_CARD_TTL_S, "robot": True, "plan_hash": req_id,
            "phone_intent": "request_full_auto", "lease_minutes": minutes,
        })
        core.set_robot_state("card_shown")
        result = self._show_and_wait(prompt)
        if result is None:
            return {"status": "aborted", "reason": "queue_full"}
        if result["decision"] != "observed":
            return {"status": "denied", "reason": result["reason"], "prompt": result}
        self._card("FULL AUTO: CONFIRM", ["Face ID on the phone", "not on yet"], source="robot-phone")
        return {"status": "sent_to_phone", "reason": "confirm with Face ID on the phone",
                "lease_minutes": minutes, "prompt": result}

    def poll_full_auto(self):
        """One GET of the gate's full-auto state: draw it, arm HOLD while on, log changes."""
        try:
            st = self.gate.full_auto()
        except GateError as exc:
            if self._full_auto_on:
                # Keep HOLD armed: the lease may still be running at the gate.
                self._card("FULL AUTO ?", ["gate unreachable", "red E-stop if needed"],
                           source="robot-phone", slot=agent_host.SLOT_FULL_AUTO,
                           ttl_s=FULL_AUTO_CARD_TTL_S)
            return {"error": exc.code}
        on = st.get("full_auto_on") is True
        self.core.set_full_auto({k: st.get(k) for k in (
            "full_auto_on", "offered", "time_left_s", "heartbeat_age_s", "heartbeat_timeout_s",
            "lease_id", "authority", "display_line")})
        self.core.set_live_hold("full_auto", on)
        rows = full_auto_rows(st)
        if on:
            if not self._full_auto_on or st.get("lease_id") != self._full_auto_lease:
                self.core.record({"kind": "full_auto", "event": "on", "lease_id": st.get("lease_id"),
                                  "authorize_message_id": st.get("authority"),
                                  "principal": st.get("principal_id")})
            self._card(rows[0], rows[1:], source="robot-phone", slot=agent_host.SLOT_FULL_AUTO,
                       ttl_s=FULL_AUTO_CARD_TTL_S)
        elif self._full_auto_on:
            self.core.record({"kind": "full_auto", "event": "off", "lease_id": self._full_auto_lease,
                              "last_end": st.get("last_end")})
            self._card(rows[0], rows[1:], source="robot-phone", slot=agent_host.SLOT_FULL_AUTO)
        self._full_auto_on = on
        self._full_auto_lease = st.get("lease_id") if on else None
        return st

    def watch_full_auto(self, stop, interval_s=FULL_AUTO_POLL_S):
        """agent-host runs this on a thread with --robot. GET only."""
        while not stop.wait(interval_s):
            try:
                self.poll_full_auto()
            except Exception:  # noqa: BLE001 - keep watching; a HUD line is never worth a crash
                pass
