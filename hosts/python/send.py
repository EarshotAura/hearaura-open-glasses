#!/usr/bin/env python3
"""Sends captions, notes, alerts, cards, and speaker radar frames to open glasses.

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

LIVE, FINAL, CLEAR, NOTE, ALERT, CARD, RADAR = 1, 2, 3, 4, 5, 6, 7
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


def describe_frame(frame):
    kind, arg1, bearing, flags = frame[0], frame[1], frame[2], frame[3]
    kname = KIND_NAMES.get(kind, f"CUSTOM({kind})")
    bval = decode_bearing(bearing)
    bstr = "unknown(0x80)" if bval is None else f"{bval:+d}deg(0x{bearing:02x})"
    payload = frame[4:].decode("utf-8", "replace")
    return (
        f"kind={kind}({kname}) arg1={arg1} bearing={bstr} "
        f"flags=0x{flags:02x} bytes={len(frame)} text={payload!r}"
    )


def build_parser():
    p = argparse.ArgumentParser(
        description="Send Protocol v1.1 frames to open glasses (BLE, simulator bridge, or dry-run)."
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
    mode.add_argument("--about", action="store_true", help="read and print the glasses ABOUT JSON")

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

    if kind == CLEAR:
        return CLEAR, 0, UNKNOWN_BEARING, 0, True

    if kind == NOTE:
        return NOTE, 0, bearing, 0, False

    return kind, args.speaker, bearing, 0, False


def cli_text_payload(args, kind):
    """Returns explicit text from --text / positional args, or None to read stdin."""
    if args.text is not None:
        raw = args.text
        return raw.replace("\\n", "\n") if kind == CARD else raw
    if args.message:
        if kind == CARD:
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
    if is_clear_only and (sys.stdin.isatty() or args.clear or args.clear_alert or args.clear_slot):
        yield ""
        return
    if kind == CARD:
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

        supported = args.target_kinds if args.target_kinds is not None else parse_about_kinds(about)
        room = max(20, getattr(glasses, "mtu_size", DEFAULT_MTU) - 3)
        warned = False

        async def send_one(text):
            nonlocal warned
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
        if kind == CARD:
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
    if args.dry_run:
        run_dry_run(args)
    elif args.sim_url:
        run_sim_url(args)
    else:
        asyncio.run(run_ble(args))


if __name__ == "__main__":
    main()
