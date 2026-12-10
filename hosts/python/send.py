#!/usr/bin/env python3
"""Sends captions, notes, alerts, cards, radar and prompt frames to open glasses.

Works with real Bluetooth LE glasses (`pip install bleak`), with the local
browser simulator bridge (`--sim-url http://127.0.0.1:8765`, stdlib only), or
offline to inspect exact wire frames (`--dry-run`, stdlib only).

Examples:
    echo "Hello" | python3 send.py
    some-program | python3 send.py --note
    python3 send.py --about
    python3 send.py --alert doorbell --severity urgent --bearing -40 "Front door"
    printf "ROOM: ROW D\\nSIG -61dBm  PA:OK\\nSTATUS: PASS\\n" | \\
        python3 send.py --card --slot 2 --sim-url http://127.0.0.1:8765
    python3 send.py --radar --speaker 2 --take-turns \\
        "1:-38:Alex|2:0:Priya*|3:42:Marcus|T:NEXT 18s" --dry-run
    printf "RUN? claude\\nls -la\\ncwd:project\\nTERMINAL ALSO LIVE\\n" | \\
        python3 send.py --prompt --prompt-id 7 --prompt-ttl 30 --dry-run
    python3 send.py --decode-event 02415050524f5645203720312074617020

Kind 8 (Prompt) and the Events grammar are draft 0.6. No firmware or
simulator draws kind 8 yet, so simulator runs use the Card fallback.

The wire format is documented in ../../docs/PROTOCOL.md.
"""
import argparse
import asyncio
import json
import sys
import urllib.error
import urllib.request

SERVICE = "8e7f1a50-0871-4a2c-9d4b-6a1b5c0e0001"
CAPTIONS = "8e7f1a50-0871-4a2c-9d4b-6a1b5c0e0002"
SENSORS = "8e7f1a50-0871-4a2c-9d4b-6a1b5c0e0003"
ABOUT = "8e7f1a50-0871-4a2c-9d4b-6a1b5c0e0005"
EVENTS = "8e7f1a50-0871-4a2c-9d4b-6a1b5c0e0006"

LIVE, FINAL, CLEAR, NOTE, ALERT, CARD, RADAR = 1, 2, 3, 4, 5, 6, 7
PROMPT = 8  # draft 0.6, no renderer yet
UNKNOWN_BEARING = 0x80
DEFAULT_MTU = 247

KIND_NAMES = {
    LIVE: "LIVE",
    FINAL: "FINAL",
    CLEAR: "CLEAR",
    NOTE: "NOTE",
    ALERT: "ALERT",
    CARD: "CARD",
    RADAR: "RADAR",
    PROMPT: "PROMPT",
}

ALERT_CODES = {
    "generic": 0,
    "alarm": 1,
    "smoke": 1,
    "siren": 2,
    "doorbell": 3,
    "knock": 4,
    "name": 5,
    "baby": 6,
    "dog": 7,
    "loud_room": 8,
    "loud-room": 8,
}

ALERT_CODE_NAMES = {
    0: "generic",
    1: "alarm",
    2: "siren",
    3: "doorbell",
    4: "knock",
    5: "name",
    6: "baby",
    7: "dog",
    8: "loud_room",
}

SEVERITY_CODES = {
    "info": 0,
    "notice": 1,
    "urgent": 2,
    "critical": 3,
}

SLOT_ALIASES = {
    "ephemeral": 0,
    "followup": 1,
    "commission": 2,
    "status": 3,
}

TTL_CODES = {
    "sticky": 0,
    "6s": 1,
    "15s": 2,
    "60s": 3,
}


def encode_bearing(deg):
    """Encodes signed degrees to a 2-degree step int8 byte (0x80 = unknown)."""
    if deg is None:
        return UNKNOWN_BEARING
    steps = int(round(float(deg) / 2.0))
    steps = max(-127, min(127, steps))
    return steps & 0xFF


def decode_bearing(byte):
    """Decodes a bearing byte back to signed degrees, or None if 0x80."""
    byte = int(byte) & 0xFF
    if byte == UNKNOWN_BEARING:
        return None
    signed = byte - 256 if byte >= 128 else byte
    return signed * 2


def parse_alert_code(raw):
    if raw is None:
        return 0
    key = str(raw).strip().lower()
    if key in ALERT_CODES:
        return ALERT_CODES[key]
    try:
        val = int(key, 0)
    except ValueError:
        valid = ", ".join(ALERT_CODE_NAMES.values())
        raise argparse.ArgumentTypeError(
            f"Unknown alert code {raw!r}. Use 0..8 or one of: {valid}"
        )
    if not 0 <= val <= 8:
        raise argparse.ArgumentTypeError("Alert code must be between 0 and 8.")
    return val


def parse_severity(raw):
    key = str(raw).strip().lower()
    if key in SEVERITY_CODES:
        return SEVERITY_CODES[key]
    try:
        val = int(key, 0)
    except ValueError:
        raise argparse.ArgumentTypeError(
            f"Unknown severity {raw!r}. Use info, notice, urgent, critical (or 0..3)."
        )
    if not 0 <= val <= 3:
        raise argparse.ArgumentTypeError("Severity must be between 0 and 3.")
    return val


def parse_slot(raw):
    key = str(raw).strip().lower()
    if key in SLOT_ALIASES:
        return SLOT_ALIASES[key]
    try:
        val = int(key, 0)
    except ValueError:
        raise argparse.ArgumentTypeError(
            f"Invalid slot {raw!r}. Use 0..15 (or ephemeral, followup, commission, status)."
        )
    if not 0 <= val <= 15:
        raise argparse.ArgumentTypeError("Card slot must be between 0 and 15.")
    return val


def parse_ttl(raw):
    key = str(raw).strip().lower()
    if key in TTL_CODES:
        return TTL_CODES[key]
    try:
        val = int(key, 0)
    except ValueError:
        raise argparse.ArgumentTypeError(
            f"Unknown TTL {raw!r}. Use sticky, 6s, 15s, 60s (or 0..3)."
        )
    if not 0 <= val <= 3:
        raise argparse.ArgumentTypeError("TTL code must be between 0 and 3.")
    return val


def parse_speaker(raw):
    try:
        val = int(str(raw).strip(), 0)
    except ValueError:
        raise argparse.ArgumentTypeError(f"Invalid speaker {raw!r}. Use 0..255.")
    if not 0 <= val <= 255:
        raise argparse.ArgumentTypeError("Speaker must be between 0 and 255.")
    return val


def parse_target_kinds(raw):
    parts = [p.strip() for p in str(raw).split(",") if p.strip()]
    if not parts:
        raise argparse.ArgumentTypeError("Expected comma-separated kind numbers, e.g. 1,2,3,4.")
    kinds = set()
    for p in parts:
        try:
            v = int(p, 0)
        except ValueError:
            raise argparse.ArgumentTypeError(f"Invalid kind number {p!r}.")
        if not 0 <= v <= 255:
            raise argparse.ArgumentTypeError(f"Kind number out of range: {v}.")
        kinds.add(v)
    return kinds


def parse_about_kinds(about_raw):
    """Extracts the supported kind set from ABOUT JSON (Rule 4 default: {1,2,3})."""
    if not about_raw:
        return {LIVE, FINAL, CLEAR}
    if isinstance(about_raw, dict):
        data = about_raw
    else:
        try:
            data = json.loads(about_raw)
        except (TypeError, ValueError):
            return {LIVE, FINAL, CLEAR}
    kinds = data.get("kinds") if isinstance(data, dict) else None
    if not isinstance(kinds, list):
        return {LIVE, FINAL, CLEAR}
    parsed = set()
    for k in kinds:
        try:
            parsed.add(int(k))
        except (TypeError, ValueError):
            pass
    return parsed or {LIVE, FINAL, CLEAR}


def frames(kind, text, room=244, arg1=0, bearing=UNKNOWN_BEARING, flags=0):
    """Splits text into frames of at most `room` bytes, never inside a character."""
    room = max(20, int(room))
    data = text.encode("utf-8") if text else b""
    if int(kind) == PROMPT and len(data) > room - 4:
        raise PromptError("kind 8 (Prompt) is never fragmented; use prompt_frames() for fallback")
    base_flags = int(flags) & ~0x01
    prefix = bytes([int(kind) & 0xFF, int(arg1) & 0xFF, int(bearing) & 0xFF])
    if not data:
        return [prefix + bytes([base_flags])]
    out = []
    while data:
        cut = min(len(data), room - 4)
        while 0 < cut < len(data) and (data[cut] & 0xC0) == 0x80:
            cut -= 1
        if cut == 0:
            cut = min(len(data), 4)
        piece, data = data[:cut], data[cut:]
        frame_flags = base_flags | (0x01 if data else 0x00)
        out.append(prefix + bytes([frame_flags]) + piece)
    return out


def downgrade_for_kinds(kind, arg1, bearing, flags, text, supported_kinds):
    """Applies Protocol Rule 4 graceful downgrade when target lacks `kind`.

    Returns `(kind, arg1, bearing, flags, text, reason)` or `None` if the frame
    should be skipped for this target.
    """
    if kind in supported_kinds:
        return (kind, arg1, bearing, flags, text, None)

    fallback_kind = NOTE if NOTE in supported_kinds else (FINAL if FINAL in supported_kinds else None)
    if fallback_kind is None:
        return None

    if kind == NOTE:
        return (
            FINAL,
            0,
            UNKNOWN_BEARING,
            0,
            text,
            "target lacks kind 4 (NOTE); downgraded to kind 2 (FINAL)",
        )

    if kind == ALERT:
        if flags & 0x08:  # clear_alert
            return None
        label = (text or "").strip()
        if not label:
            label = ALERT_CODE_NAMES.get(arg1, "alert").replace("_", " ").upper()
        downgraded_text = label if label.startswith("[ALERT]") else f"[ALERT] {label}"
        return (
            fallback_kind,
            0,
            UNKNOWN_BEARING,
            0,
            downgraded_text,
            f"target lacks kind 5 (ALERT); downgraded to kind {fallback_kind}",
        )

    if kind == CARD:
        if flags & 0x04:  # clear_slot
            return None
        if flags & 0x02:  # glance_only: skip so we do not spam captions
            return None
        parts = [line.strip() for line in (text or "").splitlines() if line.strip()]
        if not parts:
            return None
        summary = " | ".join(parts)
        return (
            fallback_kind,
            0,
            UNKNOWN_BEARING,
            0,
            summary,
            f"target lacks kind 6 (CARD); downgraded to kind {fallback_kind} single-line summary",
        )

    if kind == RADAR:
        return None

    return None


# ---------------------------------------------------------------------------
# Draft 0.6: caption kind 8 (Prompt). Simulator only; firmware 0.5.0 drops it.
# ---------------------------------------------------------------------------

PROMPT_LINE_MAX = 21
PROMPT_FRAME_MAX = 124
PROMPT_TTLS = (15, 30, 60, 120)  # flags bits 4-5
PROMPT_ANSWERS = {"approve_deny": 0, "deny_only": 2}
PROMPT_CARD_SLOT = 4
PROMPT_FLAG_MORE = 0x01
PROMPT_FLAG_CLEAR = 0x02


class PromptError(ValueError):
    """A kind 8 frame that must not be sent or must be dropped."""


def _prompt_payload(title, lines):
    rows = [title] + list(lines)
    if len(rows) != 4:
        raise PromptError("a prompt is exactly 4 lines: title plus 3 body lines")
    for row in rows:
        row = "" if row is None else str(row)
        if "\n" in row:
            raise PromptError("prompt lines must not contain a newline")
        if len(row) > PROMPT_LINE_MAX:
            raise PromptError(f"prompt line longer than {PROMPT_LINE_MAX} characters: {row!r}")
    return "\n".join("" if r is None else str(r) for r in rows)


def prompt_flags(ttl_s=30, answers="approve_deny", clear=False):
    if ttl_s not in PROMPT_TTLS:
        raise PromptError(f"prompt TTL must be one of {PROMPT_TTLS} seconds")
    if answers not in PROMPT_ANSWERS:
        raise PromptError(f"prompt answers must be one of {sorted(PROMPT_ANSWERS)}")
    return (
        (PROMPT_FLAG_CLEAR if clear else 0)
        | (PROMPT_ANSWERS[answers] << 2)
        | (PROMPT_TTLS.index(ttl_s) << 4)
    )


def encode_prompt(prompt_id, title, lines, ttl_s=30, answers="approve_deny", bearing=None):
    """Encodes one kind 8 show frame. Never fragmented; raises PromptError if it cannot fit."""
    if not 1 <= int(prompt_id) <= 255:
        raise PromptError("prompt_id must be 1..255 for a show frame")
    payload = _prompt_payload(title, lines).encode("utf-8")
    frame = bytes([PROMPT, int(prompt_id), encode_bearing(bearing), prompt_flags(ttl_s, answers)]) + payload
    if len(frame) > PROMPT_FRAME_MAX:
        raise PromptError(f"prompt frame is {len(frame)} bytes; the limit is {PROMPT_FRAME_MAX}")
    return frame


def encode_prompt_clear(prompt_id=0):
    """`[8, prompt_id, 0x80, 0x02]`: remove prompt `prompt_id`, or any prompt when 0."""
    if not 0 <= int(prompt_id) <= 255:
        raise PromptError("prompt_id must be 0..255")
    return bytes([PROMPT, int(prompt_id), UNKNOWN_BEARING, PROMPT_FLAG_CLEAR])


def decode_prompt(frame):
    """Decodes a kind 8 frame the way glasses must. Raises PromptError for a frame to drop."""
    frame = bytes(frame)
    if len(frame) < 4 or frame[0] != PROMPT:
        raise PromptError("not a kind 8 frame")
    prompt_id, bearing, flags = frame[1], frame[2], frame[3]
    if flags & PROMPT_FLAG_MORE:
        raise PromptError("kind 8 is never fragmented: frame with the more bit set is dropped")
    if len(frame) > PROMPT_FRAME_MAX:
        raise PromptError("kind 8 frame longer than 124 bytes is dropped")
    ttl_s = PROMPT_TTLS[(flags >> 4) & 0x03]
    answers = "approve_deny" if ((flags >> 2) & 0x03) == 0 else "deny_only"
    if flags & PROMPT_FLAG_CLEAR:
        return {"clear": True, "prompt_id": prompt_id}
    if prompt_id == 0:
        raise PromptError("prompt_id 0 is only valid with clear_prompt")
    try:
        text = frame[4:].decode("utf-8")
    except UnicodeDecodeError:
        raise PromptError("prompt payload is not valid UTF-8")
    rows = text.split("\n")
    if len(rows) != 4 or any(len(r) > PROMPT_LINE_MAX for r in rows):
        raise PromptError("prompt payload must be 4 lines of at most 21 characters")
    return {
        "clear": False,
        "prompt_id": prompt_id,
        "bearing": decode_bearing(bearing),
        "answers": answers,
        "ttl_s": ttl_s,
        "title": rows[0],
        "lines": rows[1:],
    }


def prompt_mode(supported_kinds):
    """How a host draws a prompt for these glasses: "kind8", "card4" or "note"."""
    if PROMPT in supported_kinds:
        return "kind8"
    if CARD in supported_kinds:
        return "card4"
    return "note"


def card_prompt_ttl(ttl_s):
    """`(card_ttl_code, answer_s)` for a prompt drawn as a Card.

    The Card must stay on screen for as long as the host accepts an answer,
    so it gets the shortest Card TTL that is at least the prompt TTL
    (code 2 = 15 s for a 15 s prompt, code 3 = 60 s otherwise), and the
    host stops accepting answers at `answer_s`: the prompt TTL, capped at the
    60 s Card TTL. The host clears the slot as soon as the prompt ends.
    """
    ttl_s = int(ttl_s)
    if ttl_s <= 15:
        return 2, ttl_s
    return 3, min(ttl_s, 60)


NOTE_VISIBLE_S = 20  # firmware HUD_CAPTION_TTL_MS: a Note line shows for 20 s


def prompt_answer_s(mode, ttl_s):
    """How long a host may accept answers to a prompt drawn in `mode`.

    Never longer than the prompt stays drawn: kind 8 keeps the prompt TTL,
    the Card fallback is capped at its Card TTL (card_prompt_ttl), and the
    Note fallback at the 20 s a Note line stays up.
    """
    if mode == "card4":
        return card_prompt_ttl(ttl_s)[1]
    if mode == "note":
        return min(int(ttl_s), NOTE_VISIBLE_S)
    return int(ttl_s)


def prompt_frames(prompt_id, title, lines, supported_kinds, ttl_s=30,
                  answers="approve_deny", mtu=DEFAULT_MTU):
    """Returns `(mode, frames)` for showing a prompt, following the draft 0.6 fallback.

    kind8 needs 8 in ABOUT.kinds and a frame that fits in one write (MTU - 3).
    Otherwise Card kind 6 in slot 4 when 6 is supported, else one Note line.
    """
    if not 1 <= int(prompt_id) <= 255:
        raise PromptError("prompt_id must be 1..255 for a show frame")
    payload = _prompt_payload(title, lines)
    prompt_flags(ttl_s, answers)  # validates TTL and answers in every mode
    mode = prompt_mode(supported_kinds)
    if mode == "kind8":
        frame = encode_prompt(prompt_id, title, lines, ttl_s, answers)
        if len(frame) <= max(20, int(mtu) - 3):
            return mode, [frame]
        mode = "card4" if CARD in supported_kinds else "note"
    if mode == "card4":
        card_flags = card_prompt_ttl(ttl_s)[0] << 3  # glance_only 0
        return mode, frames(CARD, payload, room=max(20, int(mtu) - 3), arg1=PROMPT_CARD_SLOT,
                            flags=card_flags)
    body = lines[0] if lines else ""
    note = f"{title}: {body}" if body else str(title)
    return mode, frames(NOTE, note, room=max(20, int(mtu) - 3))


def prompt_clear_frames(mode, prompt_id=0):
    """Frames that take a prompt off the glasses for the given prompt mode."""
    if mode == "kind8":
        return [encode_prompt_clear(prompt_id)]
    if mode == "card4":
        return [bytes([CARD, PROMPT_CARD_SLOT, UNKNOWN_BEARING, 0x04])]
    return []


def reconnect_reset_frames(supported_kinds):
    """On every reconnect: clear any kind 8 prompt (if supported) and card slot 4."""
    out = []
    if PROMPT in supported_kinds:
        out.append(encode_prompt_clear(0))
    if CARD in supported_kinds:
        out.append(bytes([CARD, PROMPT_CARD_SLOT, UNKNOWN_BEARING, 0x04]))
    return out


# ---------------------------------------------------------------------------
# Draft 0.6: Events characteristic ...0006 (glasses to host).
# ---------------------------------------------------------------------------

EVENT_SOUND, EVENT_INPUT, EVENT_GESTURE = 1, 2, 3
EVENT_LABEL_MAX = 48
EVENT_VERBS = ("APPROVE", "DENY", "HOLD")
EVENT_MODIFIERS = {
    # "double" and "swipe" come from glasses with taps but no head motion
    # (Even Realities G2 through hosts/even-g2); see docs/PROTOCOL.md.
    EVENT_INPUT: ("tap", "long", "triple", "double", "swipe"),
    EVENT_GESTURE: ("nod", "shake"),
}


def _canonical_uint(token, max_digits, max_value):
    if not token or len(token) > max_digits or not token.isascii() or not token.isdigit():
        return None
    if len(token) > 1 and token[0] == "0":
        return None  # leading zeros are a bad number; never guess
    value = int(token)
    return value if value <= max_value else None


def parse_pager_label(label, event_kind):
    """Parses `<APPROVE|DENY|HOLD> <prompt_id> <seq> [modifier]`. Returns a dict or None."""
    parts = label.split(" ")
    if len(parts) not in (3, 4):
        return None
    verb = parts[0]
    if verb not in EVENT_VERBS:
        return None
    prompt_id = _canonical_uint(parts[1], 3, 255)
    seq = _canonical_uint(parts[2], 5, 65535)
    if prompt_id is None or seq is None:
        return None
    if verb == "HOLD" and prompt_id != 0:
        return None
    if verb != "HOLD" and prompt_id == 0:
        return None
    modifier = None
    if len(parts) == 4:
        modifier = parts[3]
        if modifier not in EVENT_MODIFIERS[event_kind]:
            return None
    return {"verb": verb, "prompt_id": prompt_id, "seq": seq, "modifier": modifier}


def decode_event(data):
    """Decodes one Events notify `[event_kind u8, UTF-8 label]`.

    Returns a dict, or None for an event a host must ignore (unknown kind,
    bad label, label over 48 bytes, or anything outside the pager grammar).
    Sound events (kind 1) carry free text and are not pager input.
    """
    data = bytes(data)
    if len(data) < 1:
        return None
    event_kind, raw = data[0], data[1:]
    if len(raw) > EVENT_LABEL_MAX:
        return None
    try:
        label = raw.decode("utf-8")
    except UnicodeDecodeError:
        return None
    if event_kind == EVENT_SOUND:
        return {"event_kind": event_kind, "type": "sound", "label": label}
    if event_kind not in EVENT_MODIFIERS:
        return None
    if not label.isascii():
        return None
    parsed = parse_pager_label(label, event_kind)
    if parsed is None:
        return None
    parsed.update({
        "event_kind": event_kind,
        "type": "input" if event_kind == EVENT_INPUT else "gesture",
        "label": label,
    })
    return parsed


def encode_event(event_kind, label):
    """Encodes an Events notify (used by simulators and tests)."""
    raw = str(label).encode("utf-8")
    if len(raw) > EVENT_LABEL_MAX:
        raise ValueError(f"event label is {len(raw)} bytes; the limit is {EVENT_LABEL_MAX}")
    return bytes([int(event_kind) & 0xFF]) + raw


def parse_about_inputs(about_raw):
    """Returns `(events, inputs)` from ABOUT JSON: event kinds and input names the glasses send.

    Both are empty sets when About is missing or older. Unknown values are kept
    out; hosts ignore fields and names they do not know.
    """
    data = about_raw
    if not isinstance(data, dict):
        try:
            data = json.loads(about_raw) if about_raw else {}
        except (TypeError, ValueError):
            data = {}
    if not isinstance(data, dict):
        return set(), set()
    raw_events = data.get("events")
    raw_inputs = data.get("inputs")
    known_events = (EVENT_SOUND, EVENT_INPUT, EVENT_GESTURE)
    known_inputs = EVENT_MODIFIERS[EVENT_INPUT] + EVENT_MODIFIERS[EVENT_GESTURE]
    events = {
        k for k in (raw_events if isinstance(raw_events, list) else [])
        if isinstance(k, int) and not isinstance(k, bool) and k in known_events
    }
    inputs = {
        n for n in (raw_inputs if isinstance(raw_inputs, list) else [])
        if isinstance(n, str) and n in known_inputs
    }
    return events, inputs


def describe_frame(frame):
    kind, arg1, bearing, flags = frame[0], frame[1], frame[2], frame[3]
    kname = KIND_NAMES.get(kind, f"CUSTOM({kind})")
    bval = decode_bearing(bearing)
    bstr = "unknown(0x80)" if bval is None else f"{bval:+d}deg(0x{bearing:02x})"
    payload = frame[4:].decode("utf-8", "replace")
    out = (
        f"kind={kind}({kname}) arg1={arg1} bearing={bstr} "
        f"flags=0x{flags:02x} bytes={len(frame)} text={payload!r}"
    )
    if kind == PROMPT:
        try:
            d = decode_prompt(frame)
            out += " clear" if d["clear"] else f" ttl={d['ttl_s']}s answers={d['answers']}"
        except PromptError as exc:
            out += f" DROPPED({exc})"
    return out


def build_parser():
    p = argparse.ArgumentParser(
        description=(
            "Send Protocol v1.1 frames (plus draft 0.6 kind 8 Prompt) to open glasses "
            "(BLE, simulator bridge, or dry-run)."
        )
    )
    mode = p.add_argument_group("frame kind (default: final caption)")
    mode.add_argument("--live", action="store_true", help="send kind=1 LIVE caption")
    mode.add_argument("--final", action="store_true", help="send kind=2 FINAL caption (default)")
    mode.add_argument("--clear", action="store_true", help="send kind=3 CLEAR frame")
    mode.add_argument("--note", action="store_true", help="send kind=4 NOTE")
    mode.add_argument(
        "--alert",
        nargs="?",
        const=0,
        default=None,
        type=parse_alert_code,
        metavar="CODE",
        help="send kind=5 ALERT (CODE: generic|alarm|siren|doorbell|knock|name|baby|dog|loud_room or 0..8)",
    )
    mode.add_argument("--card", action="store_true", help="send kind=6 CARD (newline-delimited)")
    mode.add_argument("--radar", action="store_true", help="send kind=7 RADAR (pipe-delimited tokens)")
    mode.add_argument(
        "--prompt",
        action="store_true",
        help="send kind=8 PROMPT (draft 0.6, no renderer yet): title + 3 lines, newline-delimited",
    )
    mode.add_argument("--about", action="store_true", help="read and print the glasses ABOUT JSON")
    mode.add_argument(
        "--decode-event",
        default=None,
        metavar="HEX",
        help="decode one Events (...0006) notify given as hex, print JSON, and exit",
    )
    mode.add_argument(
        "--listen-events",
        action="store_true",
        help="BLE only: subscribe to Events (...0006) and print each decoded event as JSON",
    )

    prompt_g = p.add_argument_group("PROMPT options (kind=8, draft 0.6)")
    prompt_g.add_argument(
        "--prompt-id",
        default=None,
        type=parse_speaker,
        help="prompt_id 1..255 (default 1; 0 with --clear-prompt clears any prompt)",
    )
    prompt_g.add_argument(
        "--prompt-ttl",
        default=30,
        type=int,
        choices=PROMPT_TTLS,
        help="prompt TTL in seconds: 15, 30, 60 or 120 (default: 30)",
    )
    prompt_g.add_argument(
        "--deny-only",
        action="store_true",
        help="answers = deny only (flags bits 2-3 = 2)",
    )
    prompt_g.add_argument(
        "--clear-prompt",
        action="store_true",
        help="send clear_prompt (flags bit 1) for --prompt-id (default 0 = any prompt)",
    )

    alert_g = p.add_argument_group("ALERT options (kind=5)")
    alert_g.add_argument(
        "--severity",
        default="info",
        type=parse_severity,
        help="alert severity: info|notice|urgent|critical (default: info)",
    )
    alert_g.add_argument(
        "--clear-alert",
        action="store_true",
        help="set clear_alert flag (bit 3) to dismiss an active alert",
    )

    card_g = p.add_argument_group("CARD options (kind=6)")
    card_g.add_argument(
        "--slot",
        default=0,
        type=parse_slot,
        help="card slot 0..15 (1=followup, 2=commission, 3=status, 4..15=plugin; default: 0)",
    )
    card_g.add_argument(
        "--glance",
        action="store_true",
        help="set glance_only flag (bit 1): reveal on head-up pitch or idle",
    )
    card_g.add_argument(
        "--ttl",
        default="sticky",
        type=parse_ttl,
        help="card TTL: sticky|6s|15s|60s (default: sticky)",
    )
    card_g.add_argument(
        "--clear-slot",
        action="store_true",
        help="set clear_slot flag (bit 2) to clear this card slot",
    )

    radar_g = p.add_argument_group("RADAR options (kind=7)")
    radar_g.add_argument("--take-turns", action="store_true", help="set take_turns_on flag (bit 1)")
    radar_g.add_argument("--your-turn", action="store_true", help="set your_turn flag (bit 2)")
    radar_g.add_argument("--warn-5s", action="store_true", help="set warn_5s flag (bit 3)")

    hdr_g = p.add_argument_group("header and transport options")
    hdr_g.add_argument(
        "--speaker",
        default=0,
        type=parse_speaker,
        help="speaker number 0..255 for captions or active_speaker for RADAR (default: 0)",
    )
    hdr_g.add_argument(
        "--bearing",
        default=None,
        type=float,
        help="signed bearing in degrees (+right, -left); omit for unknown (0x80)",
    )
    hdr_g.add_argument(
        "--sim-url",
        default=None,
        metavar="URL",
        help="push frames to hosts/sim/bridge.py instead of BLE (e.g. http://127.0.0.1:8765)",
    )
    hdr_g.add_argument(
        "--dry-run",
        action="store_true",
        help="print exact hex frames and Rule 4 fallback behavior without BLE or bleak",
    )
    hdr_g.add_argument(
        "--mtu",
        default=DEFAULT_MTU,
        type=int,
        help=f"MTU size used for --dry-run / --sim-url chunking (default: {DEFAULT_MTU})",
    )
    hdr_g.add_argument(
        "--target-kinds",
        default=None,
        type=parse_target_kinds,
        help="override target ABOUT.kinds for Rule 4 testing (e.g. 1,2,3,4)",
    )
    hdr_g.add_argument(
        "--text",
        default=None,
        help="message text (alternative to positional text or stdin)",
    )
    hdr_g.add_argument(
        "message",
        nargs="*",
        help="optional message text; if omitted, reads from stdin",
    )
    return p


def resolve_spec(args):
    """Determines (kind, arg1, bearing, flags, is_clear_only) from CLI args."""
    selected = []
    if args.live:
        selected.append(LIVE)
    if args.final:
        selected.append(FINAL)
    if args.clear:
        selected.append(CLEAR)
    if args.note:
        selected.append(NOTE)
    if args.alert is not None or args.clear_alert:
        selected.append(ALERT)
    if args.card or args.clear_slot:
        selected.append(CARD)
    if args.radar or args.take_turns or args.your_turn or args.warn_5s:
        selected.append(RADAR)
    if args.prompt or args.clear_prompt:
        selected.append(PROMPT)

    if len(selected) > 1:
        names = ", ".join(KIND_NAMES[k] for k in selected)
        sys.exit(f"Choose only one frame kind at a time (got: {names}).")

    kind = selected[0] if selected else FINAL
    bearing = encode_bearing(args.bearing)

    if kind == ALERT:
        arg1 = int(args.alert) if args.alert is not None else 0
        flags = ((args.severity & 0x03) << 1) | (0x08 if args.clear_alert else 0x00)
        return kind, arg1, bearing, flags, bool(args.clear_alert)

    if kind == CARD:
        arg1 = args.slot
        flags = (
            (0x02 if args.glance else 0x00)
            | (0x04 if args.clear_slot else 0x00)
            | ((args.ttl & 0x03) << 3)
        )
        return kind, arg1, bearing, flags, bool(args.clear_slot)

    if kind == RADAR:
        arg1 = args.speaker
        flags = (
            (0x02 if args.take_turns else 0x00)
            | (0x04 if args.your_turn else 0x00)
            | (0x08 if args.warn_5s else 0x00)
        )
        return kind, arg1, bearing, flags, False

    if kind == PROMPT:
        pid = args.prompt_id if args.prompt_id is not None else (0 if args.clear_prompt else 1)
        return PROMPT, pid, UNKNOWN_BEARING, 0, bool(args.clear_prompt)

    if kind == CLEAR:
        return CLEAR, 0, UNKNOWN_BEARING, 0, True

    if kind == NOTE:
        return NOTE, 0, bearing, 0, False

    return kind, args.speaker, bearing, 0, False


def cli_text_payload(args, kind):
    """Returns explicit text from --text / positional args, or None to read stdin."""
    if args.text is not None:
        raw = args.text
        return raw.replace("\\n", "\n") if kind in (CARD, PROMPT) else raw
    if args.message:
        if kind in (CARD, PROMPT):
            return "\n".join(part.replace("\\n", "\n") for part in args.message)
        return " ".join(args.message)
    return None


def sim_get_health(sim_url):
    url = f"{sim_url.rstrip('/')}/health"
    req = urllib.request.Request(url, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.URLError as exc:
        sys.exit(
            f"Could not reach simulator bridge at {url}: {exc}\n"
            "Start it with: python3 hosts/sim/bridge.py"
        )


def sim_post_frames(sim_url, encoded_frames):
    url = f"{sim_url.rstrip('/')}/frame"
    if len(encoded_frames) == 1:
        body = {"hex": encoded_frames[0].hex()}
    else:
        body = {"frames": [f.hex() for f in encoded_frames]}
    payload = json.dumps(body).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")
        sys.exit(f"Simulator bridge returned HTTP {exc.code}: {detail}")
    except urllib.error.URLError as exc:
        sys.exit(f"Failed posting frame to {url}: {exc}")


def prompt_cli_frames(args, prompt_id, text, supported, mtu):
    """Returns `(mode, frames)` for --prompt / --clear-prompt, or exits with the reason."""
    try:
        if args.clear_prompt:
            mode = prompt_mode(supported)
            return mode, prompt_clear_frames(mode, prompt_id)
        rows = (text or "").replace("\r", "").split("\n")
        if len(rows) > 4:
            raise PromptError("a prompt is at most 4 lines: title plus 3 body lines")
        rows += [""] * (4 - len(rows))
        answers = "deny_only" if args.deny_only else "approve_deny"
        return prompt_frames(prompt_id, rows[0], rows[1:], supported,
                             ttl_s=args.prompt_ttl, answers=answers, mtu=mtu)
    except PromptError as exc:
        sys.exit(f"Prompt not sent: {exc}")


def emit_prompt_dry_run(args, prompt_id, text, target_kinds):
    tiers = (
        [("target", target_kinds)]
        if target_kinds is not None
        else [
            ("draft 0.6 (kinds [1..8])", {LIVE, FINAL, CLEAR, NOTE, ALERT, CARD, RADAR, PROMPT}),
            ("v0.5.0 (kinds [1..7])", {LIVE, FINAL, CLEAR, NOTE, ALERT, CARD, RADAR}),
            ("v0.4.0 (kinds [1,2,3,4])", {LIVE, FINAL, CLEAR, NOTE}),
        ]
    )
    for name, kinds in tiers:
        mode, encoded = prompt_cli_frames(args, prompt_id, text, kinds, args.mtu)
        print(f"[dry-run] {name}: prompt_mode={mode}")
        if not encoded:
            print("  (nothing to send)")
        for idx, frame in enumerate(encoded, 1):
            print(f"  frame {idx}/{len(encoded)}: {frame.hex()}")
            print(f"    {describe_frame(frame)}")


def emit_dry_run(kind, arg1, bearing, flags, text, room, target_kinds):
    default_v11 = {LIVE, FINAL, CLEAR, NOTE, ALERT, CARD, RADAR}
    active_kinds = target_kinds if target_kinds is not None else default_v11
    resolved = downgrade_for_kinds(kind, arg1, bearing, flags, text, active_kinds)
    if resolved is None:
        print(
            f"[dry-run] skipped {KIND_NAMES.get(kind, kind)} "
            f"(unsupported by target kinds {sorted(active_kinds)})"
        )
        return

    rk, ra, rb, rf, rtext, reason = resolved
    if reason:
        print(f"[dry-run] Rule 4 fallback: {reason}")
    encoded = frames(rk, rtext, room=room, arg1=ra, bearing=rb, flags=rf)
    for idx, frame in enumerate(encoded, 1):
        print(f"frame {idx}/{len(encoded)}: {frame.hex()}")
        print(f"  {describe_frame(frame)}")

    if target_kinds is None and kind > NOTE:
        v04 = downgrade_for_kinds(kind, arg1, bearing, flags, text, {LIVE, FINAL, CLEAR, NOTE})
        if v04 is None:
            print("  v0.4.0 fallback (kinds [1,2,3,4]): skipped")
        else:
            fk, fa, fb, ff, ftext, _ = v04
            f_encoded = frames(fk, ftext, room=room, arg1=fa, bearing=fb, flags=ff)
            print(
                f"  v0.4.0 fallback (kinds [1,2,3,4]): "
                f"{' '.join(f.hex() for f in f_encoded)} ({describe_frame(f_encoded[0])})"
            )


def iter_messages(args, kind, is_clear_only):
    """Yields text payloads synchronously for --dry-run and --sim-url."""
    explicit = cli_text_payload(args, kind)
    if explicit is not None:
        yield explicit
        return
    if is_clear_only and (
        sys.stdin.isatty() or args.clear or args.clear_alert or args.clear_slot or args.clear_prompt
    ):
        yield ""
        return
    if kind in (CARD, PROMPT):
        content = sys.stdin.read().rstrip("\r\n")
        if content:
            yield content
        return
    for line in sys.stdin:
        stripped = line.strip()
        if stripped:
            yield stripped


def run_dry_run(args):
    if args.about:
        sample = {
            "link": 1,
            "firmware": "0.5.0-dry-run",
            "screen": [128, 64],
            "motion": True,
            "mics": "row",
            "camera": True,
            "kinds": sorted(args.target_kinds) if args.target_kinds else [1, 2, 3, 4, 5, 6, 7],
            "ai": ["voice-direction", "face-distance"],
        }
        print(json.dumps(sample))
        return

    kind, arg1, bearing, flags, is_clear_only = resolve_spec(args)
    room = max(20, args.mtu - 3)
    for text in iter_messages(args, kind, is_clear_only):
        if kind == PROMPT:
            emit_prompt_dry_run(args, arg1, text, args.target_kinds)
            continue
        emit_dry_run(kind, arg1, bearing, flags, text, room, args.target_kinds)


def run_sim_url(args):
    health = sim_get_health(args.sim_url)
    about = health.get("about")
    if args.about:
        print(json.dumps(about) if about is not None else "No ABOUT reported by bridge.")
        return

    supported = args.target_kinds if args.target_kinds is not None else parse_about_kinds(about)
    kind, arg1, bearing, flags, is_clear_only = resolve_spec(args)
    room = max(20, args.mtu - 3)
    warned = False

    for text in iter_messages(args, kind, is_clear_only):
        if kind == PROMPT:
            mode, encoded = prompt_cli_frames(args, arg1, text, supported, args.mtu)
            print(f"prompt_mode={mode}", file=sys.stderr)
            if encoded:
                sim_post_frames(args.sim_url, encoded)
            continue
        resolved = downgrade_for_kinds(kind, arg1, bearing, flags, text, supported)
        if resolved is None:
            if not warned:
                print(
                    f"Skipping {KIND_NAMES.get(kind, kind)} (not supported by target kinds {sorted(supported)}).",
                    file=sys.stderr,
                )
                warned = True
            continue
        rk, ra, rb, rf, rtext, reason = resolved
        if reason and not warned:
            print(f"Rule 4 fallback: {reason}", file=sys.stderr)
            warned = True
        encoded = frames(rk, rtext, room=room, arg1=ra, bearing=rb, flags=rf)
        sim_post_frames(args.sim_url, encoded)


async def run_ble(args):
    try:
        from bleak import BleakClient, BleakScanner
    except ImportError:
        sys.exit(
            "bleak is not installed. Run `pip install bleak` for Bluetooth LE, "
            "or use `--sim-url http://127.0.0.1:8765` / `--dry-run` with zero dependencies."
        )

    kind, arg1, bearing, flags, is_clear_only = resolve_spec(args)
    print("Looking for glasses...", file=sys.stderr)
    device = await BleakScanner.find_device_by_filter(
        lambda d, ad: SERVICE in [u.lower() for u in ad.service_uuids],
        timeout=20,
    )
    if not device:
        sys.exit("No glasses found. Are they powered, and not already connected to a phone?")

    async with BleakClient(device) as glasses:
        print(f"Connected to {device.name}.", file=sys.stderr)
        about = None
        try:
            about = (await glasses.read_gatt_char(ABOUT)).decode("utf-8", "replace")
        except Exception:
            pass  # older glasses have no About
        if args.about:
            print(about or "These glasses do not say (older firmware).")
            return

        if args.listen_events:
            def on_event(_sender, data):
                decoded = decode_event(data)
                if decoded is None:
                    print(f"ignored event {bytes(data).hex()}", file=sys.stderr)
                else:
                    print(json.dumps(decoded), flush=True)

            await glasses.start_notify(EVENTS, on_event)
            print("Listening for Events. Ctrl-C to stop.", file=sys.stderr)
            while True:
                await asyncio.sleep(3600)

        supported = args.target_kinds if args.target_kinds is not None else parse_about_kinds(about)
        room = max(20, getattr(glasses, "mtu_size", DEFAULT_MTU) - 3)
        warned = False

        async def send_one(text):
            nonlocal warned
            if kind == PROMPT:
                mtu = getattr(glasses, "mtu_size", DEFAULT_MTU)
                mode, encoded = prompt_cli_frames(args, arg1, text, supported, mtu)
                print(f"prompt_mode={mode}", file=sys.stderr)
                for frame in encoded:
                    await glasses.write_gatt_char(CAPTIONS, frame, response=False)
                return
            resolved = downgrade_for_kinds(kind, arg1, bearing, flags, text, supported)
            if resolved is None:
                if not warned:
                    print(
                        f"These glasses do not support {KIND_NAMES.get(kind, kind)}; skipping.",
                        file=sys.stderr,
                    )
                    warned = True
                return
            rk, ra, rb, rf, rtext, reason = resolved
            if reason and not warned:
                print(reason, file=sys.stderr)
                warned = True
            for frame in frames(rk, rtext, room=room, arg1=ra, bearing=rb, flags=rf):
                await glasses.write_gatt_char(CAPTIONS, frame, response=False)

        explicit = cli_text_payload(args, kind)
        if explicit is not None:
            await send_one(explicit)
            return
        if is_clear_only:
            await send_one("")
            return

        loop = asyncio.get_running_loop()
        if kind in (CARD, PROMPT):
            content = await loop.run_in_executor(None, sys.stdin.read)
            content = content.rstrip("\r\n")
            if content:
                await send_one(content)
            return

        while True:
            line = await loop.run_in_executor(None, sys.stdin.readline)
            if not line:
                break
            if not line.strip():
                continue
            await send_one(line.strip())

        if kind in (LIVE, FINAL, NOTE):
            await glasses.write_gatt_char(
                CAPTIONS, bytes([CLEAR, 0, UNKNOWN_BEARING, 0]), response=False
            )


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.decode_event is not None:
        try:
            raw = bytes.fromhex(args.decode_event.replace(" ", ""))
        except ValueError:
            sys.exit("--decode-event expects hex bytes, e.g. 0241505052...")
        decoded = decode_event(raw)
        print(json.dumps(decoded) if decoded is not None else "ignored (not a valid draft 0.6 event)")
        return
    if args.listen_events and (args.dry_run or args.sim_url):
        sys.exit("--listen-events needs real BLE glasses; the simulator bridge serves /input instead.")
    if args.dry_run:
        run_dry_run(args)
    elif args.sim_url:
        run_sim_url(args)
    else:
        asyncio.run(run_ble(args))


if __name__ == "__main__":
    main()
