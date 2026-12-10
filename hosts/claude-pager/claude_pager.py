"""Claude Code hooks for the draft 0.6 glasses pager. Python 3 stdlib only.

Three thin scripts call into this module:

- guard-hook.py (PreToolUse, every tool): denies gate-admin actions. Never
  allows, asks or defers; on no match it prints nothing.
- pager-hook.py (PermissionRequest, Bash): shows short Bash commands on the
  glasses through agent-host (127.0.0.1:8773) and turns the answer into
  allow or deny. When the glasses are not live it prints nothing, so the
  terminal dialog handles the request as usual.
- notify-hook.py (Notification, Stop, PostToolUseFailure): display only.

The rules are section 6 of the W0 interface note. The guard is a tripwire
for agent mistakes, not a security boundary: a command can always hide a
port or a route from a text match. robot-gate does its own checks, and all
of this is software with no PL or SIL credit.
"""
import http.client
import json
import os
import re
import sys
from urllib.parse import urlsplit

VERSION = "0.6.0-draft"

DEFAULT_URL = "http://127.0.0.1:8773"
URL_ENV = "CLAUDE_PAGER_AGENT_HOST"  # tests and the live check point it at another loopback port
LOOPBACK_NAMES = ("127.0.0.1", "localhost", "::1")

LINE_MAX = 21          # characters per card row
PROMPT_TTL_S = 30      # how long a prompt stays on the glasses
STATE_TIMEOUT_S = 1.0  # GET /state
NOTIFY_TIMEOUT_S = 1.0  # POST /notify, fire and forget
# POST /prompt waits for the queue plus the TTL. Claude Code kills the hook at
# 150 s (settings "timeout"); we print deny well before that.
PROMPT_TIMEOUT_S = 140.0

ALLOW_PR = {"hookSpecificOutput": {"hookEventName": "PermissionRequest",
                                   "decision": {"behavior": "allow"}}}

# ----- hard deny (section 6.3) -----------------------------------------------

# Matched case-insensitively against every key and string in tool_input, and
# against its JSON form (so booleans and numbers count too).
HARD_DENY_SUBSTRINGS = (
    ":8785",
    "/v1/arm",
    "/v1/promote",
    "promote",
    "/v1/release",
    "estop/clear",
    "estop.clear",
    "estop_clear",
    "live_hardware",
    "confirm_hardware_estop",
    "x-graft-clear-token",
    "graft-clear.token",
    "graft_clear_token",
    "hardware_estop_present",
)
# Bob's live flag: `"live": true`, `live=true`, `live: 1`, or `--live`, in a
# tool call that also names bob.
_BOB_LIVE = re.compile(
    r"""(?<![a-z0-9_])live["']?\s*[:=]\s*["']?(true|1|yes|on)(?![a-z0-9_])|--live(?![a-z0-9_-])""")
_GATE_MCP = re.compile(r"^mcp__.*(graft[-_]?robotics|robot[-_]?gate)")
# software_hold is not here: it latches a HOLD on the real gate through the
# bridge, and only the gate operator can release that. Agents send HOLD only through
# agent-host (a wearer's double shake during a SIM move).
READ_ONLY_GATE_TOOLS = frozenset({
    "get_cell_status", "get_scene_marks", "explain_deny_code", "run_compliance_check",
})
GATE_ADMIN_MESSAGE = "gate admin action blocked"


def _strings(obj, out):
    if isinstance(obj, str):
        out.append(obj)
    elif isinstance(obj, dict):
        for k, v in obj.items():
            out.append(str(k))
            _strings(v, out)
    elif isinstance(obj, (list, tuple)):
        for v in obj:
            _strings(v, out)
    return out


def _haystacks(tool_input):
    parts = _strings(tool_input, [])
    try:
        parts.append(json.dumps(tool_input, ensure_ascii=False, separators=(",", ":"),
                                sort_keys=True))
    except (TypeError, ValueError):
        parts.append(repr(tool_input))
    text = "\n".join(parts).lower()
    # Also look with quotes and backslashes taken out, so `:87""85` or
    # `/v1/a\rm` still match.
    return text, re.sub(r"[\"'`\\]", "", text)


def hard_deny(tool_name, tool_input):
    """Returns the matched pattern (a short string) or None."""
    name = str(tool_name or "").lower()
    if _GATE_MCP.search(name):
        suffix = name.rsplit("__", 1)[-1]
        if suffix not in READ_ONLY_GATE_TOOLS:
            return f"tool {tool_name}"
    texts = _haystacks(tool_input)
    for text in texts:
        for pat in HARD_DENY_SUBSTRINGS:
            if pat in text:
                return pat
        if "bob" in text and _BOB_LIVE.search(text):
            return "bob live flag"
    return None


def guard_decision(event):
    """PreToolUse output dict, or None to print nothing."""
    if not isinstance(event, dict):
        return pretool_deny("guard hook could not read the tool call")
    pat = hard_deny(event.get("tool_name"), event.get("tool_input"))
    if pat is None:
        return None
    return pretool_deny(f"{GATE_ADMIN_MESSAGE} ({pat}). Agents reach robot-gate only "
                        "through agent-host; this is not something to retry.")


def pretool_deny(reason):
    return {"hookSpecificOutput": {"hookEventName": "PreToolUse",
                                   "permissionDecision": "deny",
                                   "permissionDecisionReason": reason}}


def pr_deny(message):
    return {"hookSpecificOutput": {"hookEventName": "PermissionRequest",
                                   "decision": {"behavior": "deny", "message": message}}}


# ----- agent-host client -----------------------------------------------------

def host_url():
    """agent-host base URL. Anything but an http:// loopback URL is refused."""
    url = os.environ.get(URL_ENV) or DEFAULT_URL
    parts = urlsplit(url)
    if parts.scheme != "http" or parts.hostname not in LOOPBACK_NAMES:
        raise ValueError(f"{URL_ENV} must be an http:// loopback URL")
    return parts.hostname, parts.port or 80


def _request(addr, method, path, body, timeout):
    """(status, parsed JSON or None). Raises OSError / HTTPException."""
    host, port = addr
    conn = http.client.HTTPConnection(host, port, timeout=timeout)
    try:
        headers = {}
        data = None
        if body is not None:
            data = json.dumps(body).encode("utf-8")
            headers["Content-Type"] = "application/json"
        conn.request(method, path, body=data, headers=headers)
        resp = conn.getresponse()
        raw = resp.read()
        try:
            parsed = json.loads(raw.decode("utf-8"))
        except ValueError:
            parsed = None
        return resp.status, parsed
    finally:
        conn.close()


def glasses_live(addr):
    """True only when GET /state answers 200 with link live and fresh sensors."""
    try:
        status, st = _request(addr, "GET", "/state", None, STATE_TIMEOUT_S)
    except (OSError, http.client.HTTPException):
        return False
    return (status == 200 and isinstance(st, dict) and st.get("link") == "live"
            and st.get("sensors_fresh") is True)


def post_notify(addr, body):
    """Fire and forget. Never raises."""
    try:
        _request(addr, "POST", "/notify", body, NOTIFY_TIMEOUT_S)
    except Exception:  # noqa: BLE001 - display only, never blocks the agent
        pass


# ----- card layout -----------------------------------------------------------

_PRINTABLE = re.compile(r"^[\x20-\x7e]+$")


def agent_label(session_id):
    """Last 6 letters or digits of session_id (a UUID gives 6 hex chars)."""
    chars = [c for c in str(session_id or "") if c.isascii() and c.isalnum()]
    return "".join(chars[-6:]) or "agent"


def _display(text, n=LINE_MAX):
    """For display-only cards: one line, printable ASCII, cut to n chars."""
    text = " ".join(str(text or "").split())
    text = "".join(c if " " <= c <= "~" else "?" for c in text)
    return text[:n]


def cwd_base(cwd):
    cwd = str(cwd or "")
    stripped = cwd.rstrip("/")
    if not stripped:
        return "/" if cwd.startswith("/") else ""
    return os.path.basename(stripped)


CWD_MIN_SHOWN = 8  # fewest folder-name characters a cut marker may show


def cwd_marker(base, room):
    """`cwd:<base>` in at most `room` characters, or None.

    A name that does not fit is cut and ends in `~`, so the wearer can see it
    was cut. A name that already holds a `~`, or a cut that would leave fewer
    than CWD_MIN_SHOWN characters of it, gives None (SEE SCREEN instead).
    """
    marker = f"cwd:{base}"
    if len(marker) <= room:
        return marker
    shown = room - len("cwd:") - 1
    if "~" in base or shown < CWD_MIN_SHOWN:
        return None
    return f"cwd:{base[:shown]}~"


def prompt_card(event):
    """(title, lines) for an approvable request, or (None, why) when it is not.

    Approvable means: Bash, and the whole command (printable ASCII, no
    newline, at most 42 characters) plus a `cwd:<dir>` marker fit the card
    exactly as typed. Row 4 is the host's (TERMINAL ALSO LIVE), so the
    command gets rows 2 and 3. A command that fits row 2 puts the cwd marker
    on row 3; a longer one puts it in the title. The command is never cut.
    A folder name too long for its row is cut and ends in `~` (cwd_marker).
    """
    if event.get("tool_name") != "Bash":
        return None, "not Bash"
    tool_input = event.get("tool_input")
    cmd = tool_input.get("command") if isinstance(tool_input, dict) else None
    if not isinstance(cmd, str) or not cmd.strip():
        return None, "no command"
    if not _PRINTABLE.match(cmd):
        return None, "odd characters"
    if cmd != cmd.rstrip(" "):
        # The renderer pads rows with spaces, so a trailing space is invisible.
        return None, "trailing space"
    if len(cmd) > 2 * LINE_MAX:
        return None, "command too long"
    label = agent_label(event.get("session_id"))
    base = cwd_base(event.get("cwd"))
    if not base or not _PRINTABLE.match(base):
        return None, "cwd not shown"
    if len(cmd) <= LINE_MAX:
        marker = cwd_marker(base, LINE_MAX)
        if marker is None:
            return None, "cwd name too long"
        return f"BASH {label}", [cmd, marker]
    marker = cwd_marker(base, LINE_MAX - len(label) - 1)
    if marker is None:
        return None, "cwd name too long"
    title = f"{label} {marker}"
    if cmd[LINE_MAX - 1] == " " or cmd[LINE_MAX] == " ":
        # A space at the row break would read the same as no space (row 2
        # padded, or row 3 starting blank), so the wearer could not tell
        # `a /b` from `a/b`. Show it on the screen instead.
        return None, "space at row break"
    return title, [cmd[:LINE_MAX], cmd[LINE_MAX:]]


def see_screen_card(event, why):
    label = agent_label(event.get("session_id"))
    tool = str(event.get("tool_name") or "tool").rsplit("__", 1)[-1]
    return {"source": "claude-see-screen", "session_id": _display(event.get("session_id"), 64),
            "kind": "card", "slot": 3, "title": f"SEE SCREEN {label}",
            "lines": [_display(tool), _display(why)], "ttl_s": 15}


# ----- pager (section 6.4) ---------------------------------------------------

DENY_MESSAGES = {
    "denied": "Denied on the glasses.",
    "ttl": "No answer on the glasses in time, so it is denied.",
    "stale_sensors": "The glasses stopped sending sensor data while the prompt was up, so it is denied.",
    "link_lost": "The glasses link dropped while the prompt was up, so it is denied.",
    "nonce_mismatch": "The glasses answered a different prompt, so it is denied.",
    "cancelled": "The glasses prompt was cancelled, so it is denied.",
    "host_error": "agent-host failed while the prompt was up, so it is denied.",
}
ERROR_MESSAGE = "glasses prompt error: the request is denied because the prompt may have been shown."


def pager_decision(event, addr=None, prompt_timeout=PROMPT_TIMEOUT_S):
    """PermissionRequest output dict, or None for no decision (terminal decides)."""
    if not isinstance(event, dict):
        return None                                           # 1. unreadable: fall through
    if hard_deny(event.get("tool_name"), event.get("tool_input")) is not None:
        return pr_deny(GATE_ADMIN_MESSAGE)                    # 2. never approvable
    if addr is None:
        try:
            addr = host_url()
        except ValueError:
            return None
    if not glasses_live(addr):
        return None                                           # 3. not live: terminal (E1)
    title, lines = prompt_card(event)                         # 4. eligibility (E3)
    if title is None:
        post_notify(addr, see_screen_card(event, lines))
        return None
    session_id = str(event.get("session_id") or "")[:64]
    body = {"source": "claude-pager", "session_id": session_id or "unknown",
            "agent_label": agent_label(session_id), "title": title, "lines": lines,
            "answers": "approve_deny", "ttl_s": PROMPT_TTL_S, "robot": False}
    try:                                                      # 5. long-poll
        status, resp = _request(addr, "POST", "/prompt", body, prompt_timeout)
    except ConnectionRefusedError:
        return None  # nothing was sent, so nothing can be on the glasses
    except Exception:  # noqa: BLE001 - 7. anything after the send may follow a shown prompt
        return pr_deny(ERROR_MESSAGE)
    return map_prompt_response(status, resp)


# agent-host answers these before it queues anything (bad request, too
# large, validation, queue full), so nothing can be on the glasses yet.
REFUSED_BEFORE_QUEUE = {400: None, 411: None, 413: None, 415: None, 422: None,
                        503: "queue_full"}


def map_prompt_response(status, resp):
    """6. and 7.: only a well-formed approval allows.

    A refusal agent-host gives before it queues the prompt falls through to
    the terminal (nothing was drawn). Any other non-200 reply denies, because
    the prompt may have been shown.
    """
    if status in REFUSED_BEFORE_QUEUE:
        code = REFUSED_BEFORE_QUEUE[status]
        if code is None or (isinstance(resp, dict) and resp.get("code") == code):
            return None
    if status != 200 or not isinstance(resp, dict):
        return pr_deny(ERROR_MESSAGE)
    decision, reason, shown = resp.get("decision"), resp.get("reason"), resp.get("shown")
    if decision == "allow" and shown is True and reason == "approved":
        return ALLOW_PR
    if decision == "no_decision" and shown is False:
        return None
    if decision == "deny":
        return pr_deny(DENY_MESSAGES.get(reason, "Denied by the glasses pager."))
    return pr_deny(ERROR_MESSAGE)


# ----- notify (section 6.5) --------------------------------------------------

TEST_RUN = re.compile(
    r"(^|[^A-Za-z])(test|pytest|unittest|run_all\.sh|check_sim\.mjs|ctest|go test|cargo test"
    r"|npm (run )?test)([^A-Za-z]|$)")


def notify_body(event):
    """The /notify body for a display-only event, or None."""
    if not isinstance(event, dict):
        return None
    name = event.get("hook_event_name")
    sid = _display(event.get("session_id"), 64) or "unknown"
    label = agent_label(event.get("session_id"))
    if name == "Notification":
        msg = _display(event.get("message"))
        return {"source": "claude-notify", "session_id": sid, "kind": "card", "slot": 3,
                "title": f"CLAUDE {label}", "lines": [msg] if msg else [], "ttl_s": 60}
    if name == "Stop":
        return {"source": "claude-stop", "session_id": sid, "kind": "card", "slot": 3,
                "title": f"DONE {label}", "lines": [], "ttl_s": 15}
    if name == "PostToolUseFailure":
        if event.get("tool_name") != "Bash" or event.get("is_interrupt") is True:
            return None
        tool_input = event.get("tool_input")
        cmd = tool_input.get("command") if isinstance(tool_input, dict) else None
        if not isinstance(cmd, str) or not TEST_RUN.search(cmd):
            return None
        first = str(event.get("error") or "").strip().splitlines()
        return {"source": "claude-failure", "session_id": sid, "kind": "alert",
                "title": f"TEST FAIL {label}", "lines": [_display(first[0])] if first else [],
                "severity": 2}
    return None


def notify(event, addr=None):
    body = notify_body(event)
    if body is None:
        return
    if addr is None:
        try:
            addr = host_url()
        except ValueError:
            return
    post_notify(addr, body)


# ----- script entry points ---------------------------------------------------

def _read_event(stream):
    try:
        return json.loads(stream.read())
    except (ValueError, UnicodeDecodeError, OSError):
        return None


def _emit(obj):
    if obj is not None:
        sys.stdout.write(json.dumps(obj, separators=(",", ":")))
        sys.stdout.flush()


def main_guard():
    try:
        out = guard_decision(_read_event(sys.stdin))
    except Exception:  # noqa: BLE001 - fail closed
        out = pretool_deny("guard hook error")
    _emit(out)
    return 0


def main_pager():
    event = _read_event(sys.stdin)
    try:
        out = pager_decision(event)
    except Exception:  # noqa: BLE001
        # Steps 1 to 4 cannot raise past their own handlers; if something
        # does, deny, because a prompt may already be up.
        out = pr_deny(ERROR_MESSAGE)
    _emit(out)
    return 0


def main_notify():
    try:
        notify(_read_event(sys.stdin))
    except Exception:  # noqa: BLE001 - display only
        pass
    return 0
