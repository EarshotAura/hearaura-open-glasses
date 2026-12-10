#!/usr/bin/env python3
"""Local HTTP + SSE simulator bridge (and optional BLE forwarder) for open glasses.

Uses only the Python 3 standard library by default. Serves the browser simulator
files in this directory, accepts Protocol v1.1 frames over HTTP POST /frame,
broadcasts them to all open browser tabs over Server-Sent Events (GET /events),
and optionally forwards them over Bluetooth LE to real glasses (`--ble`, requires
`pip install bleak`).

Usage:
    python3 hosts/sim/bridge.py
    python3 hosts/sim/bridge.py --host 127.0.0.1 --port 8765
    python3 hosts/sim/bridge.py --sim
    python3 hosts/sim/bridge.py --ble

Endpoints:
    GET  /         Serves hosts/sim/ static files (index.html, protocol.js, ...)
    GET  /events   Server-Sent Events stream of wire frames
    POST /frame    Accepts structured JSON or {"hex": "..."} / {"frames": [...]}
    GET  /health   JSON status (sim_clients, ble_connected, about, input)
    GET  /input    Server-Sent Events stream of glasses input (draft 0.6):
                   named events link, about, sensors, event. With --ble it
                   carries the glasses' Sensors and Events notifies; with
                   --sim it carries what the browser simulator posts.
    POST /input    Only with --sim. Needs the per-run token that bridge.py
                   prints as http://127.0.0.1:8765/#t=<token> in the header
                   X-Sim-Token, and Content-Type: application/json. Refused
                   (409) while real BLE glasses are connected.

The token is never served to pages: the browser reads it from the URL
fragment, which is not sent to the server. /input sends no CORS headers, so
only pages from this bridge's own origin can post to it.
"""
import argparse
import asyncio
import base64
import hmac
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import queue
import secrets
import struct
import sys
import threading
import time
from urllib.parse import urlsplit

SERVICE = "8e7f1a50-0871-4a2c-9d4b-6a1b5c0e0001"
CAPTIONS = "8e7f1a50-0871-4a2c-9d4b-6a1b5c0e0002"
SENSORS = "8e7f1a50-0871-4a2c-9d4b-6a1b5c0e0003"
ABOUT = "8e7f1a50-0871-4a2c-9d4b-6a1b5c0e0005"
EVENTS = "8e7f1a50-0871-4a2c-9d4b-6a1b5c0e0006"

LIVE, FINAL, CLEAR, NOTE, ALERT, CARD, RADAR = 1, 2, 3, 4, 5, 6, 7
UNKNOWN_BEARING = 0x80
DEFAULT_MTU = 247
MAX_POST_BYTES = 65536
MAX_INPUT_BYTES = 4096
MAX_EVENT_LABEL_BYTES = 48
SENSOR_REPORT_LENGTHS = (8, 12, 16)
# The simulator posts a 10 Hz heartbeat; after this long without one the
# sim link is reported down.
SIM_LINK_TIMEOUT_S = 1.5
SIM_DIR = Path(__file__).resolve().parent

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

TTL_CODES = {
    "sticky": 0,
    "6s": 1,
    "15s": 2,
    "60s": 3,
}


def default_sim_about(legacy_v04=False):
    if legacy_v04:
        return {
            "link": 1,
            "firmware": "0.4.0-sim",
            "screen": [128, 64],
            "motion": True,
            "mics": "row",
            "camera": True,
            "kinds": [1, 2, 3, 4],
            "ai": ["voice-direction", "face-distance"],
        }
    return {
        "link": 1,
        "firmware": "0.5.0-sim",
        "screen": [128, 64],
        "motion": True,
        "mics": "row",
        "camera": True,
        "kinds": [1, 2, 3, 4, 5, 6, 7],
        "ai": ["voice-direction", "face-distance"],
    }


def _is_int(value):
    return isinstance(value, int) and not isinstance(value, bool)


def _is_number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def encode_bearing(deg):
    """Encodes signed degrees to a 2-degree step int8 byte (0x80 = unknown)."""
    if deg is None:
        return UNKNOWN_BEARING
    if not _is_number(deg):
        raise ValueError("bearing must be a number in degrees or null")
    steps = int(round(float(deg) / 2.0))
    steps = max(-127, min(127, steps))
    return steps & 0xFF


def decode_bearing(byte):
    """Decodes a bearing byte to signed degrees, or None if 0x80."""
    byte = int(byte) & 0xFF
    if byte == UNKNOWN_BEARING:
        return None
    signed = byte - 256 if byte >= 128 else byte
    return signed * 2


def chunk_frames(kind, arg1, bearing, flags, text, room=244):
    """Splits UTF-8 text into MTU-sized frames, never inside a UTF-8 character."""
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


def parse_hex_frame(hex_str):
    if not isinstance(hex_str, str):
        raise ValueError("hex frame must be a string")
    cleaned = "".join(hex_str.split())
    if cleaned.lower().startswith("0x"):
        cleaned = cleaned[2:]
    if not cleaned:
        raise ValueError("hex frame cannot be empty")
    try:
        raw = bytes.fromhex(cleaned)
    except ValueError as exc:
        raise ValueError(f"invalid hex frame: {exc}") from exc
    if len(raw) < 4:
        raise ValueError(f"frame must be at least 4 bytes (got {len(raw)})")
    return raw


def decode_frame(raw):
    return {
        "hex": raw.hex(),
        "kind": raw[0],
        "arg1": raw[1],
        "bearing": decode_bearing(raw[2]),
        "flags": raw[3],
        "text": raw[4:].decode("utf-8", "replace"),
    }


def _resolve_flags_from_dict(kind, payload):
    if "flags" in payload and payload["flags"] is not None:
        flags = payload["flags"]
        if not _is_int(flags) or not 0 <= flags <= 255:
            raise ValueError("flags must be an integer 0..255")
        return flags

    flags = 0
    if kind == ALERT:
        sev = payload.get("severity", 0)
        if isinstance(sev, str):
            key = sev.strip().lower()
            if key not in SEVERITY_CODES:
                raise ValueError(f"unknown severity {sev!r}")
            sev = SEVERITY_CODES[key]
        elif not _is_int(sev) or not 0 <= sev <= 3:
            raise ValueError("severity must be 0..3 or info|notice|urgent|critical")
        flags |= (sev & 0x03) << 1
        if payload.get("clear_alert"):
            flags |= 0x08
    elif kind == CARD:
        if payload.get("glance") or payload.get("glance_only"):
            flags |= 0x02
        if payload.get("clear_slot"):
            flags |= 0x04
        ttl = payload.get("ttl", 0)
        if isinstance(ttl, str):
            key = ttl.strip().lower()
            if key not in TTL_CODES:
                raise ValueError(f"unknown ttl {ttl!r}")
            ttl = TTL_CODES[key]
        elif not _is_int(ttl) or not 0 <= ttl <= 3:
            raise ValueError("ttl must be 0..3 or sticky|6s|15s|60s")
        flags |= (ttl & 0x03) << 3
    elif kind == RADAR:
        if payload.get("take_turns") or payload.get("take_turns_on"):
            flags |= 0x02
        if payload.get("your_turn"):
            flags |= 0x04
        if payload.get("warn_5s"):
            flags |= 0x08
    return flags


def parse_frame_request(payload, default_mtu=DEFAULT_MTU):
    """Validates a POST /frame JSON object and returns a list of wire byte frames."""
    if not isinstance(payload, dict):
        raise ValueError("JSON body must be an object")

    if "frames" in payload and payload["frames"] is not None:
        items = payload["frames"]
        if not isinstance(items, list) or not items:
            raise ValueError("frames must be a non-empty list of hex strings")
        return [parse_hex_frame(item) for item in items]

    if "hex" in payload and payload["hex"] is not None:
        return [parse_hex_frame(payload["hex"])]

    if "kind" not in payload:
        raise ValueError("provide 'kind' (structured frame) or 'hex' / 'frames'")

    kind = payload["kind"]
    if not _is_int(kind) or not 0 <= kind <= 255:
        raise ValueError("kind must be an integer 0..255")

    if "arg1" in payload and payload["arg1"] is not None:
        arg1 = payload["arg1"]
    elif kind == CARD and "slot" in payload:
        arg1 = payload["slot"]
    elif kind == ALERT and ("alert_code" in payload or "code" in payload):
        arg1 = payload.get("alert_code", payload.get("code"))
        if isinstance(arg1, str):
            key = arg1.strip().lower()
            if key not in ALERT_CODES:
                raise ValueError(f"unknown alert_code {arg1!r}")
            arg1 = ALERT_CODES[key]
    elif "speaker" in payload and payload["speaker"] is not None:
        arg1 = payload["speaker"]
    else:
        arg1 = 0

    if not _is_int(arg1) or not 0 <= arg1 <= 255:
        raise ValueError("arg1 must be an integer 0..255")
    if kind == CARD and not 0 <= arg1 <= 15:
        raise ValueError("CARD slot (arg1) must be 0..15")

    bearing_byte = encode_bearing(payload.get("bearing"))
    flags = _resolve_flags_from_dict(kind, payload)

    text = payload.get("text", "")
    if text is None:
        text = ""
    if not isinstance(text, str):
        raise ValueError("text must be a string")

    mtu = payload.get("mtu", default_mtu)
    if not _is_int(mtu) or mtu < 23:
        raise ValueError("mtu must be an integer >= 23")

    return chunk_frames(kind, arg1, bearing_byte, flags, text, room=max(20, mtu - 3))


def parse_about_kinds(about):
    if not isinstance(about, dict):
        return {LIVE, FINAL, CLEAR}
    kinds = about.get("kinds")
    if not isinstance(kinds, list):
        return {LIVE, FINAL, CLEAR}
    out = set()
    for k in kinds:
        if _is_int(k):
            out.add(k)
    return out or {LIVE, FINAL, CLEAR}


def downgrade_wire_frames(raw_frames, supported_kinds, room=244):
    """Applies Protocol Rule 4 downgrade before writing to real BLE glasses."""
    if not raw_frames:
        return []
    first = raw_frames[0]
    kind = first[0]
    if kind in supported_kinds:
        return raw_frames

    arg1 = first[1]
    flags = raw_frames[-1][3] & ~0x01
    text = b"".join(f[4:] for f in raw_frames).decode("utf-8", "replace")
    fallback_kind = NOTE if NOTE in supported_kinds else (FINAL if FINAL in supported_kinds else None)
    if fallback_kind is None:
        return []

    if kind == NOTE:
        return chunk_frames(FINAL, 0, UNKNOWN_BEARING, 0, text, room=room)

    if kind == ALERT:
        if flags & 0x08:  # clear_alert
            return []
        label = text.strip() or ALERT_CODE_NAMES.get(arg1, "alert").replace("_", " ").upper()
        out_text = label if label.startswith("[ALERT]") else f"[ALERT] {label}"
        return chunk_frames(fallback_kind, 0, UNKNOWN_BEARING, 0, out_text, room=room)

    if kind == CARD:
        if flags & 0x04:  # clear_slot
            return []
        if flags & 0x02:  # glance_only
            return []
        parts = [line.strip() for line in text.splitlines() if line.strip()]
        if not parts:
            return []
        return chunk_frames(fallback_kind, 0, UNKNOWN_BEARING, 0, " | ".join(parts), room=room)

    return []


def _now_ms():
    return int(time.time() * 1000)


def sensors_input_event(raw, t_ms=None):
    """The /input `sensors` SSE data for one Sensors report (8 or more bytes)."""
    raw = bytes(raw)
    if len(raw) < 8:
        raise ValueError("a Sensors report is at least 8 bytes")
    yaw, pitch, roll, voice = struct.unpack_from("<hhhh", raw, 0)
    return {
        "t_ms": _now_ms() if t_ms is None else int(t_ms),
        "yaw_cd": yaw,
        "pitch_cd": pitch,
        "roll_cd": roll,
        "voice_bearing_cd": voice,
        "len": len(raw),
        "raw_b64": base64.b64encode(raw).decode("ascii"),
    }


def events_input_event(raw, t_ms=None):
    """The /input `event` SSE data for one Events notify [event_kind, label]."""
    raw = bytes(raw)
    if not raw:
        raise ValueError("an Events notify is at least 1 byte")
    return {
        "t_ms": _now_ms() if t_ms is None else int(t_ms),
        "event_kind": raw[0],
        "label": raw[1:].decode("utf-8", "replace"),
    }


def parse_input_request(payload):
    """Validates a POST /input body. Returns (sse_event_name, data_without_t_ms).

    The bridge does not parse the pager grammar: the glasses decide nothing
    and neither does the bridge. agent-host applies the rules.
    """
    if not isinstance(payload, dict):
        raise ValueError("JSON body must be an object")
    kind = payload.get("type")
    if kind == "sensors":
        b64 = payload.get("raw_b64")
        if not isinstance(b64, str):
            raise ValueError("raw_b64 must be a base64 string")
        try:
            raw = base64.b64decode(b64.encode("ascii"), validate=True)
        except (ValueError, UnicodeEncodeError) as exc:
            raise ValueError(f"raw_b64 is not valid base64: {exc}") from exc
        if len(raw) not in SENSOR_REPORT_LENGTHS:
            raise ValueError(f"a Sensors report is 8, 12 or 16 bytes (got {len(raw)})")
        data = sensors_input_event(raw, t_ms=0)
        del data["t_ms"]
        return "sensors", data
    if kind == "event":
        event_kind = payload.get("event_kind")
        if not _is_int(event_kind) or not 0 <= event_kind <= 255:
            raise ValueError("event_kind must be an integer 0..255")
        label = payload.get("label")
        if not isinstance(label, str):
            raise ValueError("label must be a string")
        if len(label.encode("utf-8")) > MAX_EVENT_LABEL_BYTES:
            raise ValueError(f"label must be at most {MAX_EVENT_LABEL_BYTES} UTF-8 bytes")
        return "event", {"event_kind": event_kind, "label": label}
    raise ValueError("type must be 'sensors' or 'event'")


class EventHub:
    """Thread-safe Server-Sent Events pub/sub hub."""

    def __init__(self):
        self._lock = threading.Lock()
        self._clients = set()

    def subscribe(self):
        q = queue.Queue(maxsize=256)
        with self._lock:
            self._clients.add(q)
        return q

    def unsubscribe(self, q):
        with self._lock:
            self._clients.discard(q)

    def count(self):
        with self._lock:
            return len(self._clients)

    def broadcast(self, event_dict, event_name=None):
        data = json.dumps(event_dict, separators=(",", ":"))
        head = f"event: {event_name}\n" if event_name else ""
        self._publish(f"{head}data: {data}\n\n".encode("utf-8"))

    def _publish(self, payload):
        with self._lock:
            clients = list(self._clients)
        for q in clients:
            try:
                q.put_nowait(payload)
            except queue.Full:
                try:
                    q.get_nowait()
                except queue.Empty:
                    pass
                try:
                    q.put_nowait(payload)
                except queue.Full:
                    pass


class BleForwarder:
    """Optional background BLE forwarder using bleak (lazy-imported)."""

    def __init__(self, scan_timeout=20.0, on_input=None):
        try:
            from bleak import BleakClient, BleakScanner
        except ImportError:
            sys.exit(
                "bleak is required for --ble mode. Install it with `pip install bleak`, "
                "or run bridge.py without --ble for simulator-only mode."
            )
        self._BleakClient = BleakClient
        self._BleakScanner = BleakScanner
        self._scan_timeout = float(scan_timeout)
        # on_input(event_name, data) re-emits Sensors and Events notifies and
        # link changes on GET /input. Real-BLE notify is unverified until a
        # board exists.
        self._on_input = on_input
        self._lock = threading.Lock()
        self._connected = False
        self._device_name = None
        self._about = None
        self._mtu = DEFAULT_MTU
        self._client = None
        self._loop = None
        self._stop_event = threading.Event()
        self._ready = threading.Event()
        self._thread = threading.Thread(target=self._run_loop, name="ble-forwarder", daemon=True)

    def start(self):
        self._thread.start()
        self._ready.wait(timeout=2.0)

    def stop(self):
        self._stop_event.set()
        if self._loop is not None and not self._loop.is_closed():
            try:
                self._loop.call_soon_threadsafe(self._loop.stop)
            except RuntimeError:
                pass

    def status(self):
        with self._lock:
            return {
                "ble_connected": self._connected,
                "ble_device": self._device_name,
                "about": self._about,
            }

    def send_frames(self, raw_frames):
        with self._lock:
            if not self._connected or self._client is None or self._loop is None:
                return False
            supported = parse_about_kinds(self._about)
            room = max(20, self._mtu - 3)
        to_send = downgrade_wire_frames(raw_frames, supported, room=room)
        if not to_send:
            return False
        fut = asyncio.run_coroutine_threadsafe(self._write_frames(to_send), self._loop)
        try:
            return bool(fut.result(timeout=5.0))
        except Exception as exc:
            print(f"[ble] write error: {exc}", file=sys.stderr)
            return False

    async def _write_frames(self, frames_to_send):
        client = self._client
        if client is None or not client.is_connected:
            return False
        for frame in frames_to_send:
            await client.write_gatt_char(CAPTIONS, frame, response=False)
        return True

    def _emit(self, name, data):
        if self._on_input is not None:
            try:
                self._on_input(name, data)
            except Exception as exc:  # never let a listener kill the BLE loop
                print(f"[ble] input listener error: {exc}", file=sys.stderr)

    async def _subscribe_inputs(self, client):
        """Subscribes to Sensors and Events notifies when the glasses have them."""

        def on_sensors(_char, data):
            try:
                self._emit("sensors", sensors_input_event(data))
            except ValueError:
                pass  # short report: ignore, as PROTOCOL.md says hosts do

        def on_events(_char, data):
            try:
                self._emit("event", events_input_event(data))
            except ValueError:
                pass

        for uuid, handler in ((SENSORS, on_sensors), (EVENTS, on_events)):
            try:
                await client.start_notify(uuid, handler)
            except Exception as exc:
                print(f"[ble] no notify on {uuid}: {exc}", file=sys.stderr)

    def _run_loop(self):
        self._loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self._loop)
        self._ready.set()
        try:
            self._loop.run_until_complete(self._ble_task())
        except RuntimeError:
            pass
        finally:
            self._loop.close()

    async def _ble_task(self):
        while not self._stop_event.is_set():
            try:
                print("[ble] scanning for open glasses...", file=sys.stderr)
                device = await self._BleakScanner.find_device_by_filter(
                    lambda d, ad: SERVICE in [u.lower() for u in ad.service_uuids],
                    timeout=self._scan_timeout,
                )
                if not device:
                    await asyncio.sleep(2.0)
                    continue
                async with self._BleakClient(device) as client:
                    about_obj = {"link": 1, "kinds": [1, 2, 3]}
                    try:
                        raw_about = (await client.read_gatt_char(ABOUT)).decode("utf-8", "replace")
                        parsed = json.loads(raw_about)
                        if isinstance(parsed, dict):
                            about_obj = parsed
                    except Exception:
                        pass
                    with self._lock:
                        self._client = client
                        self._connected = True
                        self._device_name = device.name or str(device.address)
                        self._about = about_obj
                        self._mtu = getattr(client, "mtu_size", DEFAULT_MTU)
                    print(f"[ble] connected to {self._device_name}", file=sys.stderr)
                    self._emit("link", {"state": "live", "transport": "ble", "t_ms": _now_ms()})
                    self._emit("about", {"about": about_obj, "t_ms": _now_ms()})
                    await self._subscribe_inputs(client)
                    while client.is_connected and not self._stop_event.is_set():
                        await asyncio.sleep(0.5)
            except Exception as exc:
                print(f"[ble] connection loop error: {exc}", file=sys.stderr)
            finally:
                with self._lock:
                    was_connected = self._connected
                    self._client = None
                    self._connected = False
                    self._device_name = None
                if was_connected:
                    self._emit("link", {"state": "down", "transport": "ble", "t_ms": _now_ms()})
            if not self._stop_event.is_set():
                await asyncio.sleep(2.0)


class BridgeServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, server_address, handler_cls, hub, default_about, default_mtu=DEFAULT_MTU, ble=None,
                 input_hub=None, sim_token=None):
        self.hub = hub
        self.default_about = default_about
        self.default_mtu = default_mtu
        self.ble = ble
        self.input_hub = input_hub if input_hub is not None else EventHub()
        # None means POST /input does not exist (bridge started without --sim).
        self.sim_token = sim_token
        self.stop_event = threading.Event()
        self._sim_lock = threading.Lock()
        self._sim_last_input = None  # time.monotonic() of the last accepted POST /input
        self._sim_live = False
        super().__init__(server_address, handler_cls)
        if sim_token is not None:
            threading.Thread(target=self._sim_link_watch, name="sim-link-watch", daemon=True).start()

    def ble_connected(self):
        return bool(self.ble is not None and self.ble.status()["ble_connected"])

    def current_about(self):
        if self.ble is not None:
            st = self.ble.status()
            if st["about"] is not None:
                return st["about"]
        return self.default_about

    def link_snapshot(self):
        if self.ble_connected():
            return {"state": "live", "transport": "ble", "t_ms": _now_ms()}
        with self._sim_lock:
            live = self._sim_live
        transport = "sim" if self.sim_token is not None else "ble"
        return {"state": "live" if live else "down", "transport": transport, "t_ms": _now_ms()}

    def emit_input(self, name, data):
        self.input_hub.broadcast(data, event_name=name)

    def note_sim_input(self):
        with self._sim_lock:
            self._sim_last_input = time.monotonic()
            went_live = not self._sim_live
            self._sim_live = True
        if went_live:
            self.emit_input("link", {"state": "live", "transport": "sim", "t_ms": _now_ms()})
            self.emit_input("about", {"about": self.default_about, "t_ms": _now_ms()})

    def check_sim_link(self, now=None):
        """Reports the sim link down once the heartbeat has been quiet too long."""
        now = time.monotonic() if now is None else now
        with self._sim_lock:
            went_down = (self._sim_live and self._sim_last_input is not None
                         and now - self._sim_last_input > SIM_LINK_TIMEOUT_S)
            if went_down:
                self._sim_live = False
        # While real glasses are connected the link is theirs; the BLE
        # forwarder reports it, and a quiet simulator changes nothing.
        if went_down and not self.ble_connected():
            self.emit_input("link", {"state": "down", "transport": "sim", "t_ms": _now_ms()})
        return went_down

    def _sim_link_watch(self):
        while not self.stop_event.wait(0.25):
            self.check_sim_link()


class BridgeHandler(SimpleHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(SIM_DIR), **kwargs)

    def end_headers(self):
        # /input is same-origin only: no CORS headers, so a page from another
        # origin cannot read the stream or pass the preflight a POST needs.
        if urlsplit(self.path).path != "/input":
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Content-Type")
        super().end_headers()

    def _send_json(self, status, obj):
        body = json.dumps(obj, separators=(",", ":")).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_OPTIONS(self):
        self.send_response(204)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_GET(self):
        path = urlsplit(self.path).path
        if path == "/health":
            self._handle_health()
            return
        if path == "/events":
            self._handle_events()
            return
        if path == "/input":
            self._handle_input_stream()
            return
        super().do_GET()

    def do_POST(self):
        path = urlsplit(self.path).path
        if path == "/frame":
            self._handle_post_frame()
            return
        if path == "/input":
            self._handle_post_input()
            return
        self._send_json(404, {"ok": False, "error": f"unknown endpoint {path}"})

    def _handle_health(self):
        ble_connected = False
        ble_device = None
        about = self.server.default_about
        if self.server.ble is not None:
            st = self.server.ble.status()
            ble_connected = st["ble_connected"]
            ble_device = st["ble_device"]
            if st["about"] is not None:
                about = st["about"]
        link = self.server.link_snapshot()
        self._send_json(
            200,
            {
                "ok": True,
                "sim_clients": self.server.hub.count(),
                "ble_connected": ble_connected,
                "ble_device": ble_device,
                "about": about,
                # Never the token itself: pages get it only from the URL fragment.
                "input": {
                    "sim_post": self.server.sim_token is not None and not ble_connected,
                    "link": link["state"],
                    "transport": link["transport"],
                    "listeners": self.server.input_hub.count(),
                },
            },
        )

    def _handle_events(self):
        self._stream(self.server.hub)

    def _handle_input_stream(self):
        link = self.server.link_snapshot()
        about = {"about": self.server.current_about(), "t_ms": _now_ms()}
        first = (
            f"event: link\ndata: {json.dumps(link, separators=(',', ':'))}\n\n"
            f"event: about\ndata: {json.dumps(about, separators=(',', ':'))}\n\n"
        ).encode("utf-8")
        self._stream(self.server.input_hub, first=first)

    def _stream(self, hub, first=b""):
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "keep-alive")
        self.send_header("X-Accel-Buffering", "no")
        self.end_headers()

        q = hub.subscribe()
        self.close_connection = True
        try:
            self.wfile.write(b": connected\n\n" + first)
            self.wfile.flush()
            last_ping = time.monotonic()
            while not self.server.stop_event.is_set():
                try:
                    msg = q.get(timeout=1.0)
                    self.wfile.write(msg)
                    self.wfile.flush()
                    last_ping = time.monotonic()
                except queue.Empty:
                    now = time.monotonic()
                    if now - last_ping >= 15.0:
                        self.wfile.write(b": keepalive\n\n")
                        self.wfile.flush()
                        last_ping = now
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass
        finally:
            hub.unsubscribe(q)

    def _handle_post_frame(self):
        raw_len = self.headers.get("Content-Length")
        if raw_len is None:
            self._send_json(400, {"ok": False, "error": "missing Content-Length header"})
            return
        try:
            length = int(raw_len)
        except ValueError:
            self._send_json(400, {"ok": False, "error": "invalid Content-Length header"})
            return
        if length < 0 or length > MAX_POST_BYTES:
            self._send_json(413, {"ok": False, "error": f"payload must be 0..{MAX_POST_BYTES} bytes"})
            return

        body = self.rfile.read(length)
        try:
            payload = json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, ValueError) as exc:
            self._send_json(400, {"ok": False, "error": f"invalid JSON: {exc}"})
            return

        try:
            raw_frames = parse_frame_request(payload, default_mtu=self.server.default_mtu)
        except ValueError as exc:
            self._send_json(400, {"ok": False, "error": str(exc)})
            return

        source_id = payload.get("sourceId") if isinstance(payload, dict) and isinstance(payload.get("sourceId"), str) else None
        ts = int(time.time() * 1000)
        hex_frames = []
        for raw in raw_frames:
            info = decode_frame(raw)
            hex_frames.append(info["hex"])
            event = {
                "hex": info["hex"],
                "frames": [info["hex"]],
                "kind": info["kind"],
                "arg1": info["arg1"],
                "bearing": info["bearing"],
                "flags": info["flags"],
                "text": info["text"],
                "ts": ts,
            }
            if source_id is not None:
                event["sourceId"] = source_id
            self.server.hub.broadcast(event)

        ble_sent = False
        if self.server.ble is not None:
            ble_sent = self.server.ble.send_frames(raw_frames)

        self._send_json(
            200,
            {
                "ok": True,
                "frames": hex_frames,
                "sim_clients": self.server.hub.count(),
                "ble_sent": ble_sent,
            },
        )

    def _refuse_input(self, status, obj):
        # The body may be unread; close so it is never parsed as a request.
        body = json.dumps(obj, separators=(",", ":")).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)
        self.close_connection = True

    def _handle_post_input(self):
        server = self.server
        if server.sim_token is None:
            self._refuse_input(404, {"ok": False, "error": "POST /input exists only when bridge.py runs with --sim"})
            return
        given = self.headers.get("X-Sim-Token", "")
        if not hmac.compare_digest(given.encode("utf-8", "replace"), server.sim_token.encode("utf-8")):
            self._refuse_input(403, {"ok": False, "error": "missing or wrong X-Sim-Token"})
            return
        if server.ble_connected():
            self._refuse_input(409, {"ok": False, "error": "real BLE glasses are connected; simulator input is refused"})
            return
        ctype = (self.headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()
        if ctype != "application/json":
            self._refuse_input(415, {"ok": False, "error": "Content-Type must be application/json"})
            return
        raw_len = self.headers.get("Content-Length")
        try:
            length = int(raw_len)
        except (TypeError, ValueError):
            self._refuse_input(400, {"ok": False, "error": "missing or invalid Content-Length header"})
            return
        if length < 0 or length > MAX_INPUT_BYTES:
            self._refuse_input(413, {"ok": False, "error": f"payload must be 0..{MAX_INPUT_BYTES} bytes"})
            return
        body = self.rfile.read(length)
        try:
            payload = json.loads(body.decode("utf-8"))
            name, data = parse_input_request(payload)
        except (UnicodeDecodeError, ValueError) as exc:
            self._refuse_input(400, {"ok": False, "error": str(exc)})
            return
        server.note_sim_input()
        data = dict(data, t_ms=_now_ms())
        server.emit_input(name, data)
        self._send_json(200, {"ok": True})

    def log_message(self, fmt, *args):
        if args and isinstance(args[0], str) and args[0].startswith("GET /health "):
            return
        # The simulator heartbeat posts ten times a second: log only refusals.
        if (args and isinstance(args[0], str) and args[0].startswith(("POST /input ", "GET /input "))
                and len(args) > 1 and str(args[1]).startswith("2")):
            return
        sys.stderr.write(f"[bridge] {self.address_string()} - {fmt % args}\n")


def build_parser():
    p = argparse.ArgumentParser(
        description="Serve the open-glasses browser simulator and bridge HTTP /frame -> SSE /events (and optional BLE)."
    )
    p.add_argument("--host", default="127.0.0.1", help="bind address (default: 127.0.0.1)")
    p.add_argument(
        "--port",
        default=None,
        type=int,
        help="HTTP port (default: 8765, auto-picks next free port up to 8799 if busy)",
    )
    p.add_argument(
        "--ble",
        action="store_true",
        help="also connect to real glasses over BLE (requires bleak) and forward frames",
    )
    p.add_argument(
        "--ble-timeout",
        default=20.0,
        type=float,
        help="BLE scan timeout in seconds when --ble is enabled (default: 20)",
    )
    p.add_argument(
        "--mtu",
        default=DEFAULT_MTU,
        type=int,
        help=f"MTU used when chunking structured JSON frames (default: {DEFAULT_MTU})",
    )
    p.add_argument(
        "--sim",
        action="store_true",
        help="accept simulator input on POST /input (per-run token printed below; refused while BLE glasses are connected)",
    )
    p.add_argument(
        "--v04",
        action="store_true",
        help="advertise legacy v0.4.0 ABOUT.kinds [1,2,3,4] on /health when BLE is not connected",
    )
    return p


def bind_bridge_server(host, requested_port, hub, default_about, default_mtu, ble, input_hub=None, sim_token=None):
    import errno as _errno

    if requested_port is not None:
        ports = [requested_port]
    else:
        ports = list(range(8765, 8800))

    last_err = None
    for port in ports:
        try:
            server = BridgeServer(
                (host, port),
                BridgeHandler,
                hub=hub,
                default_about=default_about,
                default_mtu=default_mtu,
                ble=ble,
                input_hub=input_hub,
                sim_token=sim_token,
            )
            if requested_port is None and port != 8765:
                print(f"Port 8765 is already in use; bound to http://{host}:{port}/ instead.", file=sys.stderr)
            return server, port
        except OSError as exc:
            last_err = exc
            if exc.errno != _errno.EADDRINUSE or requested_port is not None:
                break

    if requested_port is not None and last_err and last_err.errno == _errno.EADDRINUSE:
        sys.exit(f"Error: {host}:{requested_port} is already in use. Try --port {requested_port + 1} (or omit --port to auto-select).")
    raise last_err


def main(argv=None):
    args = build_parser().parse_args(argv)
    hub = EventHub()
    input_hub = EventHub()
    sim_token = secrets.token_urlsafe(24) if args.sim else None
    ble = None
    if args.ble:
        ble = BleForwarder(
            scan_timeout=args.ble_timeout,
            on_input=lambda name, data: input_hub.broadcast(data, event_name=name),
        )
        ble.start()

    try:
        server, bound_port = bind_bridge_server(
            args.host,
            args.port,
            hub=hub,
            default_about=default_sim_about(legacy_v04=args.v04),
            default_mtu=max(23, args.mtu),
            ble=ble,
            input_hub=input_hub,
            sim_token=sim_token,
        )
    except BaseException:
        if ble is not None:
            ble.stop()
        raise

    url = f"http://{args.host}:{bound_port}/"
    print(f"Open glasses simulator bridge running at {url}", file=sys.stderr)
    print(f"  Static root: {SIM_DIR}", file=sys.stderr)
    print(f"  SSE stream:  {url}events", file=sys.stderr)
    print(f"  POST frame:  {url}frame", file=sys.stderr)
    print(f"  Health:      {url}health", file=sys.stderr)
    print(f"  Input SSE:   {url}input", file=sys.stderr)
    if sim_token is not None:
        print("  Sim input:   open this URL so the simulator can post head pose and taps", file=sys.stderr)
        print(f"               {url}#t={sim_token}", file=sys.stderr)
    if args.ble:
        print("  BLE forward: enabled (scanning in background)", file=sys.stderr)

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping bridge...", file=sys.stderr)
    finally:
        server.stop_event.set()
        if ble is not None:
            ble.stop()
        server.server_close()


if __name__ == "__main__":
    main()
