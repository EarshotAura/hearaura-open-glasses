#!/usr/bin/env python3
"""Even Realities G2 adapter for agent-host (draft 0.6). Standard library only.

agent-host talks to glasses through a bridge: it reads `GET /input` (a
Server-Sent Events stream of link, about, sensors/heartbeat and event) and
posts wire frames to `POST /frame`. This file is that bridge for an Even
Realities G2, so agent-host, the Claude Code pager and the robot flow run
unchanged:

    agent-host --bridge http://127.0.0.1:8767  ->  g2_bridge.py  ->  G2 gateway  ->  G2

The G2 side is the community gateway men-g2-ble-gateway (MIT,
github.com/gpsnmeajp/men-g2-ble-gateway). It talks to the glasses over
Bluetooth from this machine and offers `POST /api/display`, `GET /api/status`
and a WebSocket `/ws` of `glasses.touch` and `connection.state` events. It is
reverse-engineered, not from Even, and a firmware update can break it. While
it runs, the Even phone app cannot use the glasses.

What the G2 can and cannot do here:

- Text: yes. Cards, alerts and captions are drawn as plain text with
  `POST /api/display {"text": ...}`.
- Taps: double tap, swipe up and swipe down from either temple or the R1
  ring. Single tap is ignored on purpose (too easy to make by accident).
  Long press does not reach the gateway.
- Head motion: no. The gateway exposes none, so there is no nod or shake.
  About says `motion: false`, and liveness comes from a 10 Hz heartbeat sent
  only while the gateway reports the glasses ready and our page is in front.
  That proves the Bluetooth link is up, not that anyone is wearing them.

Input mapping (Events kind 2, docs/PROTOCOL.md):

| G2 gesture | Event | agent-host does |
|---|---|---|
| double tap | `APPROVE <id> <seq> double` | approves the visible prompt once it has been up 1 s |
| swipe down | `DENY <id> <seq> swipe` | denies the visible prompt |
| swipe up | `HOLD 0 <seq> swipe` | software HOLD, only during a robot move |
| single tap | nothing | |

Only touches from the glasses or the ring count. The gateway's test
endpoint (`POST /api/touch`, source "http") is refused, so no program on
this machine can approve a prompt by faking a tap through the gateway.

Robot cards that say APPROVE ON PHONE (a live gate, or a full-auto request)
are decided on the phone with a signed AUTHORIZE and Face ID. A double tap
on one is passed on by agent-host as an observation that brings the phone's
card forward; it never approves anything. This bridge never talks to
robot-gate at all. While full auto is on, the FULL AUTO card (slot 7) shows
time left and the phone heartbeat age, and swipe up sends the HOLD that
ends it.

HOLD is a software request through robot-gate with no PL or SIL credit. It
is not an emergency stop and does not replace one.

Usage:
    python3 hosts/even-g2/g2_bridge.py --gateway http://127.0.0.1:8775
    python3 hosts/agent-host/agent_host.py --bridge http://127.0.0.1:8767
"""
import argparse
import base64
import collections
import http.client
import json
import logging
import os
import queue
import socket
import struct
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "python"))
import send  # noqa: E402

log = logging.getLogger("g2-bridge")

BIND_HOST = "127.0.0.1"
DEFAULT_PORT = 8767
DEFAULT_GATEWAY = "http://127.0.0.1:8775"
DEFAULT_AGENT_HOST = "http://127.0.0.1:8773"
LOOPBACK_NAMES = ("127.0.0.1", "localhost", "::1")
HEARTBEAT_S = 0.1          # 10 Hz while the glasses are ready and our page is in front
STATUS_POLL_S = 1.0        # GET /api/status; two misses in a row is link down
STATUS_STALE_S = 3.0
SSE_PING_S = 5.0           # keeps agent-host's 20 s read timeout away while down
GATEWAY_TEXT_MAX = 1000    # bytes, gateway limit for one text field
RENDER_TICK_S = 0.25       # TTL expiry check
SLOTS_PROMPT = (4, 5)      # pager prompts in slot 4, robot proposals in slot 5
SLOT_FULL_AUTO = 7         # agent_host.SLOT_FULL_AUTO: FULL AUTO state while it is on
# agent_host.footer() values, with and without "<n> more".
PROMPT_FOOTERS = ("TERMINAL ALSO LIVE", "SIM no hardware", "APPROVE ON PHONE")
PROMPT_FOOTER_PREFIXES = ("TERMINAL LIVE ", "SIM no hw ", "ON PHONE ")
PHONE_FOOTERS = ("APPROVE ON PHONE", "ON PHONE ")
CARD_TTL_S = {0: None, 1: 6.0, 2: 15.0, 3: 60.0}
ALERT_TTL_S = (4.0, 4.0, 8.0, 8.0)  # by severity 0..3
CAPTION_TTL_S = 20.0

ABOUT = {
    "link": 1,
    "firmware": "even-g2 via men-g2-ble-gateway",
    "screen": [576, 288],
    "motion": False,
    "mics": "pair",
    "camera": False,
    "kinds": [1, 2, 3, 4, 5, 6, 7],
    "ai": [],
    "events": [send.EVENT_INPUT],
    "inputs": ["double", "swipe"],
}

GESTURES = {
    "double_tap": ("APPROVE", "double"),
    "swipe_down": ("DENY", "swipe"),
    "swipe_up": ("HOLD", "swipe"),
}
APPROVE_HINT = "2x tap: approve   swipe down: deny"
PHONE_HINT = "2x tap: show on phone   swipe down: deny"
HOLD_HINT = "swipe up: HOLD (software, not an E-stop)"


def loopback(url, what):
    parts = urlsplit(url)
    if parts.scheme != "http" or parts.hostname not in LOOPBACK_NAMES:
        raise ValueError(f"{what} must be an http:// loopback URL")
    return parts.hostname, parts.port or 80


def is_hardware_source(source):
    """Real touches carry the G2's numeric source (1 right temple, 2 R1 ring,
    3 left temple in Even's SDK); injected ones say "http"."""
    return isinstance(source, int) and not isinstance(source, bool)


def ascii_text(text):
    """The G2 font drops characters it lacks; keep to printable ASCII."""
    return "".join(c if " " <= c <= "~" or c == "\n" else "?" for c in str(text))


# ----- frames -> screen ------------------------------------------------------------

class Screen:
    """Keeps what the protocol frames asked to show and renders it as text.

    View priority follows docs/PROTOCOL.md: an alert on top, then a prompt
    card (slots 4 and 5), then the newest other card, then captions.
    """

    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self.cards = {}        # slot -> (rows, expires_at or None, updated_at, glance_only)
        self.alert = None      # (text, severity, expires_at)
        self.caption = None    # (text, expires_at)
        self.live = None       # (text, expires_at)
        self._partial = None   # (kind, arg1, flags, bytes) for multi-frame payloads

    def apply(self, frame):
        frame = bytes(frame)
        if len(frame) < 4:
            return
        kind, arg1, _bearing, flags = frame[0], frame[1], frame[2], frame[3]
        data = frame[4:]
        if self._partial is not None:
            pk, pa, pf, buf = self._partial
            if pk == kind and pa == arg1:
                data = buf + data
            self._partial = None
        if flags & 0x01:
            self._partial = (kind, arg1, flags, data)
            return
        text = data.decode("utf-8", "replace")
        now = self.clock()
        if kind == send.CARD:
            self._card(arg1, flags, text, now)
        elif kind == send.ALERT:
            self._alert(arg1, flags, text, now)
        elif kind in (send.FINAL, send.NOTE):
            self.caption = (text, now + CAPTION_TTL_S)
            self.live = None
        elif kind == send.LIVE:
            self.live = (text, now + CAPTION_TTL_S)
        elif kind == send.CLEAR:
            self.caption = self.live = None
        # Radar (7) and Prompt (8) are not drawn: About lists kinds 1 to 7,
        # so agent-host sends prompts as cards, and the radar strip is
        # caption decoration this text screen leaves out.

    def _card(self, slot, flags, text, now):
        if slot > 15:
            return
        if flags & 0x04:
            self.cards.pop(slot, None)
            return
        ttl = CARD_TTL_S[(flags >> 3) & 0x03]
        rows = text.split("\n")
        self.cards[slot] = (rows, None if ttl is None else now + ttl, now, bool(flags & 0x02))

    def _alert(self, code, flags, text, now):
        if flags & 0x08:
            self.alert = None
            return
        severity = (flags >> 1) & 0x03
        label = text or send.ALERT_CODE_NAMES.get(code, "alert").upper()
        self.alert = (label, severity, now + ALERT_TTL_S[severity])

    def _expire(self, now):
        for slot, (_rows, exp, _upd, _g) in list(self.cards.items()):
            if exp is not None and now >= exp:
                del self.cards[slot]
        if self.alert is not None and now >= self.alert[2]:
            self.alert = None
        if self.caption is not None and now >= self.caption[1]:
            self.caption = None
        if self.live is not None and now >= self.live[1]:
            self.live = None

    def prompt_slot(self):
        """The slot of a card that is waiting for an answer, or None."""
        for slot in SLOTS_PROMPT:
            card = self.cards.get(slot)
            if card and card[0] and (card[0][-1] in PROMPT_FOOTERS
                                     or card[0][-1].startswith(PROMPT_FOOTER_PREFIXES)):
                return slot
        return None

    def render(self):
        now = self.clock()
        self._expire(now)
        out = []
        if self.alert is not None:
            out.append(f"!! {self.alert[0]}")
        slot = self.prompt_slot()
        if slot is not None:
            rows = self.cards[slot][0]
            out += rows
            out.append(PHONE_HINT if rows[-1].startswith(PHONE_FOOTERS) else APPROVE_HINT)
        else:
            others = [(upd, s) for s, (_r, _e, upd, _g) in self.cards.items()]
            if others:
                # Newest card first; glance-only ones only when nothing else.
                plain = [x for x in others if not self.cards[x[1]][3]]
                pick = max(plain or others)[1]
                out += self.cards[pick][0]
        if 5 in self.cards or SLOT_FULL_AUTO in self.cards:
            out.append(HOLD_HINT)  # slot 5 is the robot's; slot 7 is FULL AUTO
        if self.caption is not None or self.live is not None:
            if out:
                out.append("")
            if self.caption is not None:
                out.append(self.caption[0])
            if self.live is not None:
                out.append(self.live[0])
        text = ascii_text("\n".join(out))
        data = text.encode("utf-8")[:GATEWAY_TEXT_MAX]
        return data.decode("utf-8", "ignore")


# ----- minimal WebSocket client (RFC 6455, text frames only) -------------------------

class WebSocket:
    def __init__(self, host, port, path, headers=None, timeout=10.0):
        self.sock = socket.create_connection((host, port), timeout=timeout)
        key = base64.b64encode(os.urandom(16)).decode()
        lines = [f"GET {path} HTTP/1.1", f"Host: {host}:{port}", "Upgrade: websocket",
                 "Connection: Upgrade", f"Sec-WebSocket-Key: {key}", "Sec-WebSocket-Version: 13"]
        for k, v in (headers or {}).items():
            lines.append(f"{k}: {v}")
        self.sock.sendall(("\r\n".join(lines) + "\r\n\r\n").encode())
        self.rfile = self.sock.makefile("rb")
        status = self.rfile.readline().decode("latin-1")
        if " 101 " not in status:
            raise OSError(f"websocket upgrade refused: {status.strip()}")
        while self.rfile.readline() not in (b"\r\n", b"\n", b""):
            pass
        self.sock.settimeout(None)

    def _read_exact(self, n):
        data = self.rfile.read(n)
        if len(data) != n:
            raise EOFError("websocket closed")
        return data

    def _send(self, opcode, payload=b""):
        mask = os.urandom(4)
        head = bytes([0x80 | opcode])
        n = len(payload)
        if n < 126:
            head += bytes([0x80 | n])
        elif n < 65536:
            head += bytes([0x80 | 126]) + struct.pack(">H", n)
        else:
            head += bytes([0x80 | 127]) + struct.pack(">Q", n)
        body = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
        self.sock.sendall(head + mask + body)

    def recv(self):
        """Returns the next text message as str. Raises EOFError on close."""
        message = b""
        while True:
            b0, b1 = self._read_exact(2)
            opcode, fin = b0 & 0x0F, b0 & 0x80
            n = b1 & 0x7F
            if n == 126:
                n = struct.unpack(">H", self._read_exact(2))[0]
            elif n == 127:
                n = struct.unpack(">Q", self._read_exact(8))[0]
            mask = self._read_exact(4) if b1 & 0x80 else None
            payload = self._read_exact(n)
            if mask:
                payload = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
            if opcode == 0x8:
                raise EOFError("websocket closed by peer")
            if opcode == 0x9:
                self._send(0xA, payload)
                continue
            if opcode == 0xA:
                continue
            if opcode in (0x1, 0x0):
                message += payload
                if fin:
                    return message.decode("utf-8", "replace")

    def close(self):
        try:
            self._send(0x8)
        except OSError:
            pass
        try:
            self.sock.close()
        except OSError:
            pass


# ----- gateway client -------------------------------------------------------------

class Gateway:
    def __init__(self, url, api_key=None):
        self.host, self.port = loopback(url, "--gateway")
        self.api_key = api_key

    def _headers(self):
        h = {"Content-Type": "application/json"}
        if self.api_key:
            h["X-API-Key"] = self.api_key
        return h

    def _request(self, method, path, body=None):
        conn = http.client.HTTPConnection(self.host, self.port, timeout=3)
        try:
            raw = None if body is None else json.dumps(body).encode("utf-8")
            conn.request(method, path, body=raw, headers=self._headers())
            resp = conn.getresponse()
            data = resp.read()
            if resp.status != 200:
                raise OSError(f"{path} returned {resp.status}")
            return json.loads(data or b"{}")
        finally:
            conn.close()

    def status(self):
        return self._request("GET", "/api/status")

    def display(self, text):
        if text:
            return self._request("POST", "/api/display", {"text": text})
        return self._request("POST", "/api/display", {"clear": True})

    def websocket(self):
        headers = {"X-API-Key": self.api_key} if self.api_key else {}
        return WebSocket(self.host, self.port, "/ws", headers=headers)


# ----- the bridge -----------------------------------------------------------------

class G2Bridge:
    """Glasses state plus the agent-host facing streams."""

    def __init__(self, gateway, agent_host_url=DEFAULT_AGENT_HOST, clock=time.monotonic):
        self.gateway = gateway
        self.ah_host, self.ah_port = loopback(agent_host_url, "--agent-host")
        self.clock = clock
        self.screen = Screen(clock)
        self.lock = threading.RLock()
        self.subscribers = []          # queue.Queue per /input stream
        self.phase = "idle"            # gateway connection.state phase
        self.foreground = True         # our page is in front on the glasses
        self.ws_up = False
        self.status_ok_at = None
        self.live = False
        self.shown = None              # last text sent to the gateway
        self.counts = collections.Counter()
        self.stop = threading.Event()

    # -- link ------------------------------------------------------------------
    def _compute_live(self, now):
        return (self.ws_up and self.phase == "ready" and self.foreground
                and self.status_ok_at is not None and now - self.status_ok_at <= STATUS_STALE_S)

    def update_link(self):
        with self.lock:
            live = self._compute_live(self.clock())
            if live == self.live:
                return
            self.live = live
            log.info("glasses link %s (phase=%s ws=%s foreground=%s)",
                     "live" if live else "down", self.phase, self.ws_up, self.foreground)
            self._publish("link", {"state": "live" if live else "down", "transport": "g2"})
            if live:
                self._publish("about", {"about": ABOUT})
                self.shown = None  # redraw after a reconnect
        if live:
            self.redraw()

    def on_gateway_event(self, msg):
        kind, data = msg.get("kind"), msg.get("data") or {}
        if kind == "connection.state":
            with self.lock:
                self.phase = str(data.get("phase") or "idle")
            self.update_link()
        elif kind == "status.snapshot":
            glasses = data.get("glasses") if isinstance(data.get("glasses"), dict) else data
            if isinstance(glasses, dict) and glasses.get("phase"):
                with self.lock:
                    self.phase = str(glasses["phase"])
            self.update_link()
        elif kind == "glasses.touch":
            self.on_touch(str(data.get("gesture") or ""), data.get("source"))

    def on_touch(self, gesture, source=None):
        if gesture == "foreground_exit" or gesture in ("system_exit", "abnormal_exit"):
            with self.lock:
                self.foreground = False
            self.update_link()
            return
        if gesture == "foreground_enter":
            with self.lock:
                self.foreground = True
            self.update_link()
            return
        mapped = GESTURES.get(gesture)
        with self.lock:
            self.counts[gesture] += 1
            live = self.live
        if not is_hardware_source(source):
            # The gateway's POST /api/touch injects test gestures with
            # source "http". Those must never answer a prompt: any program
            # holding the gateway key could approve its own requests.
            with self.lock:
                self.counts["refused_injected"] += 1
            log.warning("touch %s refused: source %r is not the glasses or the ring",
                        gesture, source)
            return
        if mapped is None:
            log.info("touch %s (source %s): not an input here", gesture, source)
            return
        if not live:
            log.info("touch %s ignored: glasses link not live", gesture)
            return
        verb, modifier = mapped
        if verb == "HOLD":
            pid = 0
        else:
            pid = self._visible_prompt_id()
            if pid is None:
                log.info("touch %s: no prompt on the glasses", gesture)
                return
        self._publish_event(verb, pid, modifier, gesture)

    def _visible_prompt_id(self):
        """Asks agent-host which prompt is on screen. Never called under its lock:
        agent-host calls us (POST /frame) while holding it, and this runs on the
        WebSocket reader thread instead."""
        conn = http.client.HTTPConnection(self.ah_host, self.ah_port, timeout=2)
        try:
            conn.request("GET", "/state")
            resp = conn.getresponse()
            state = json.loads(resp.read() or b"{}")
        except (OSError, ValueError, http.client.HTTPException) as exc:
            log.warning("agent-host /state: %s", exc)
            return None
        finally:
            conn.close()
        v = state.get("visible_prompt")
        return v.get("prompt_id") if isinstance(v, dict) else None

    # -- agent-host streams -------------------------------------------------------
    def subscribe(self):
        q = queue.Queue(maxsize=1024)
        with self.lock:
            self.subscribers.append(q)
            q.put(("link", {"state": "live" if self.live else "down", "transport": "g2"}))
            if self.live:
                q.put(("about", {"about": ABOUT}))
        return q

    def unsubscribe(self, q):
        with self.lock:
            if q in self.subscribers:
                self.subscribers.remove(q)

    def _publish(self, name, data):
        with self.lock:
            for q in list(self.subscribers):
                try:
                    q.put_nowait((name, data))
                except queue.Full:
                    log.warning("an /input reader is too slow; dropping it")
                    self.subscribers.remove(q)

    def _publish_event(self, verb, pid, modifier, gesture):
        with self.lock:
            for q in list(self.subscribers):
                seq = getattr(q, "seq", 0)
                q.seq = (seq + 1) % 65536
                label = f"{verb} {pid} {seq} {modifier}"
                try:
                    q.put_nowait(("event", {"event_kind": send.EVENT_INPUT, "label": label}))
                except queue.Full:
                    self.subscribers.remove(q)
            log.info("touch %s -> %s %s %s", gesture, verb, pid, modifier)

    # -- frames from agent-host -------------------------------------------------------
    def on_frames(self, frames):
        with self.lock:
            for f in frames:
                self.screen.apply(f)
        self.redraw()

    def redraw(self):
        with self.lock:
            if not self.live:
                return
            text = self.screen.render()
            if text == self.shown:
                return
            self.shown = text
        try:
            self.gateway.display(text)
        except (OSError, ValueError, http.client.HTTPException) as exc:
            log.warning("display failed: %s", exc)
            with self.lock:
                self.shown = None

    # -- background loops -------------------------------------------------------------
    def run_status(self):
        while not self.stop.is_set():
            try:
                st = self.gateway.status()
                glasses = st.get("glasses") if isinstance(st, dict) else None
                with self.lock:
                    self.status_ok_at = self.clock()
                    if isinstance(glasses, dict):
                        self.phase = "ready" if glasses.get("ready") else str(glasses.get("phase") or "idle")
            except (OSError, ValueError, http.client.HTTPException) as exc:
                log.debug("gateway status: %s", exc)
            self.update_link()
            self.stop.wait(STATUS_POLL_S)

    def run_websocket(self):
        while not self.stop.is_set():
            ws = None
            try:
                ws = self.gateway.websocket()
                with self.lock:
                    self.ws_up = True
                self.update_link()
                while not self.stop.is_set():
                    try:
                        msg = json.loads(ws.recv())
                    except ValueError:
                        continue
                    if isinstance(msg, dict):
                        self.on_gateway_event(msg)
            except (OSError, EOFError) as exc:
                log.info("gateway websocket: %s", exc)
            finally:
                if ws is not None:
                    ws.close()
                with self.lock:
                    self.ws_up = False
                self.update_link()
            self.stop.wait(1.0)

    def run_ticks(self):
        last_beat = 0.0
        while not self.stop.is_set():
            now = self.clock()
            self.update_link()
            if self.live and now - last_beat >= HEARTBEAT_S:
                last_beat = now
                self._publish("heartbeat", {})
            self.redraw()  # card and alert TTLs
            self.stop.wait(HEARTBEAT_S)

    def start(self):
        for target in (self.run_status, self.run_websocket, self.run_ticks):
            threading.Thread(target=target, daemon=True).start()


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        log.debug("%s %s", self.address_string(), fmt % args)

    def _json(self, status, obj):
        body = json.dumps(obj).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        bridge = self.server.bridge
        path = urlsplit(self.path).path
        if path == "/health":
            with bridge.lock:
                self._json(200, {"live": bridge.live, "phase": bridge.phase, "ws": bridge.ws_up,
                                 "foreground": bridge.foreground, "about": ABOUT,
                                 "touches": dict(bridge.counts), "shown": bridge.shown})
            return
        if path != "/input":
            self._json(404, {"error": "not found"})
            return
        q = bridge.subscribe()
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "close")
        self.end_headers()
        self.close_connection = True
        try:
            while not bridge.stop.is_set():
                try:
                    name, data = q.get(timeout=SSE_PING_S)
                    chunk = f"event: {name}\ndata: {json.dumps(data, separators=(',', ':'))}\n\n"
                except queue.Empty:
                    chunk = ": ping\n\n"
                self.wfile.write(chunk.encode("utf-8"))
                self.wfile.flush()
        except OSError:
            pass
        finally:
            bridge.unsubscribe(q)

    def do_POST(self):
        bridge = self.server.bridge
        if urlsplit(self.path).path != "/frame":
            self._json(404, {"error": "not found"})
            return
        try:
            n = int(self.headers.get("Content-Length") or 0)
            if n <= 0 or n > 65536:
                raise ValueError("bad length")
            body = json.loads(self.rfile.read(n))
            frames = [bytes.fromhex(h) for h in body["frames"]]
        except (ValueError, KeyError, TypeError) as exc:
            self._json(400, {"error": str(exc)})
            return
        bridge.on_frames(frames)
        self._json(200, {"ok": True, "frames": len(frames)})


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, port, bridge):
        self.bridge = bridge
        super().__init__((BIND_HOST, port), Handler)

    def handle_error(self, request, client_address):
        exc = sys.exc_info()[1]
        if isinstance(exc, (ConnectionResetError, BrokenPipeError)):
            log.debug("client %s went away", client_address)
            return
        super().handle_error(request, client_address)


def read_api_key(path):
    if not path:
        return None
    with open(path, encoding="utf-8") as f:
        return f.read().strip() or None


def build_parser():
    p = argparse.ArgumentParser(description="Even Realities G2 bridge for agent-host. "
                                "Binds 127.0.0.1 only.")
    p.add_argument("--port", type=int, default=DEFAULT_PORT,
                   help="port for agent-host's --bridge (default %(default)s)")
    p.add_argument("--gateway", default=DEFAULT_GATEWAY,
                   help="men-g2-ble-gateway URL, loopback only (default %(default)s)")
    p.add_argument("--gateway-key-file", metavar="FILE",
                   help="file holding the gateway's --api-key (sent as X-API-Key)")
    p.add_argument("--agent-host", default=DEFAULT_AGENT_HOST,
                   help="agent-host URL, to read which prompt is on screen (default %(default)s)")
    p.add_argument("-v", "--verbose", action="store_true")
    return p


def main(argv=None):
    args = build_parser().parse_args(argv)
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO,
                        format="%(asctime)s g2-bridge %(levelname)s %(message)s")
    try:
        gateway = Gateway(args.gateway, read_api_key(args.gateway_key_file))
        bridge = G2Bridge(gateway, args.agent_host)
    except (ValueError, OSError) as exc:
        sys.exit(str(exc))
    server = Server(args.port, bridge)
    bridge.start()
    log.info("listening on http://%s:%d (gateway %s)", BIND_HOST, args.port, args.gateway)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        bridge.stop.set()
        server.server_close()


if __name__ == "__main__":
    main()
