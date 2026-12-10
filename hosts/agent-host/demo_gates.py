"""Two loopback gate stand-ins for demo.sh (stdlib only). Not used by agent-host.

GateRelay sits between agent-host's robot.py and a gate. It forwards only
the routes the demo needs and records every request it sees, so the demo
can prove what reached the gate:

- GET /v1/health, GET /v1/bob/status, POST /v1/plan/dry-run and
  POST /v1/plan/execute are forwarded.
- POST /v1/hold is forwarded only when the relay was built with
  allow_hold=True. Otherwise it is refused with 403 and never forwarded.
  The demo builds the relay in front of the REAL gate with
  allow_hold=False, so an automated run cannot latch a HOLD there, even if
  the simulated link dropped during a move.
- Every other route is refused with 403 and never forwarded.
- Only Content-Type and Accept are forwarded. No auth or token header from
  the caller ever reaches the gate.
- execute_delay_s holds an execute request before forwarding it. That
  keeps a move "in flight" long enough for a double shake in the HOLD
  step; robot-gate's own plan/execute returns in milliseconds.

StubGate is a minimal robot-gate 0.7.3 look-alike for the HOLD step: mode
sim, trust level 0, an approved-plan map keyed by the plan hash, and a HOLD
latch that refuses later execute steps. It drives nothing.

HOLD is a software request with no PL or SIL credit. It is not an emergency
stop and never replaces the hardwired one.
"""
import hashlib
import http.client
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

HEALTH, STATUS = "/v1/health", "/v1/bob/status"
DRY_RUN, EXECUTE, HOLD = "/v1/plan/dry-run", "/v1/plan/execute", "/v1/hold"
FORWARDED = frozenset({("GET", HEALTH), ("GET", STATUS), ("POST", DRY_RUN), ("POST", EXECUTE)})
MAX_BODY = 16384


def _reply(h, status, obj):
    data = json.dumps(obj, separators=(",", ":")).encode("utf-8")
    h.send_response(status)
    h.send_header("Content-Type", "application/json")
    h.send_header("Content-Length", str(len(data)))
    h.end_headers()
    h.wfile.write(data)


def _read_body(h):
    try:
        n = int(h.headers.get("Content-Length") or 0)
    except ValueError:
        n = -1
    if n < 0 or n > MAX_BODY:
        return None
    return h.rfile.read(n)


class GateRelay:
    """Loopback relay to one gate. See the module docstring."""

    def __init__(self, upstream_url, allow_hold=False, execute_delay_s=0.0):
        parts = urlsplit(upstream_url)
        if parts.scheme != "http" or parts.hostname not in ("127.0.0.1", "localhost", "::1"):
            raise ValueError("the upstream gate must be an http:// loopback URL")
        self.up_host, self.up_port = parts.hostname, parts.port or 80
        self.allow_hold = bool(allow_hold)
        self.execute_delay_s = float(execute_delay_s)
        self.lock = threading.Lock()
        self.log = []  # {"t", "method", "path", "forwarded", "status", "headers"}, in arrival order
        self.sent = []  # (method, path) in the order they were sent upstream
        relay = self

        class H(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *a):
                pass

            def do_GET(self):
                relay._handle(self, "GET", None)

            def do_POST(self):
                relay._handle(self, "POST", _read_body(self))

            def do_PUT(self):
                relay._handle(self, "PUT", _read_body(self))

            def do_DELETE(self):
                relay._handle(self, "DELETE", None)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.server.daemon_threads = True
        self.port = self.server.server_address[1]
        self.url = f"http://127.0.0.1:{self.port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()

    def _allowed(self, method, path):
        if (method, path) in FORWARDED:
            return True
        return self.allow_hold and (method, path) == ("POST", HOLD)

    def _handle(self, h, method, body):
        path = urlsplit(h.path).path
        entry = {"t": time.time(), "method": method, "path": path, "forwarded": False,
                 "status": None, "headers": sorted(k.lower() for k in h.headers.keys())}
        with self.lock:
            self.log.append(entry)
        if not self._allowed(method, path):
            entry["status"] = 403
            _reply(h, 403, {"error": f"demo relay refuses {method} {path}", "code": "relay_refused"})
            return
        if method == "POST" and body is None:
            entry["status"] = 413
            _reply(h, 413, {"error": "body too large", "code": "too_large"})
            return
        if (method, path) == ("POST", EXECUTE) and self.execute_delay_s > 0:
            time.sleep(self.execute_delay_s)
        headers = {"Accept": "application/json"}
        if method == "POST":
            headers["Content-Type"] = "application/json"
        conn = http.client.HTTPConnection(self.up_host, self.up_port, timeout=30)
        with self.lock:
            self.sent.append((method, path))
        try:
            conn.request(method, path, body=body, headers=headers)
            resp = conn.getresponse()
            raw = resp.read()
            status = resp.status
        except (OSError, http.client.HTTPException) as exc:
            entry["status"] = 502
            _reply(h, 502, {"error": f"upstream: {exc}", "code": "upstream"})
            return
        finally:
            conn.close()
        entry["forwarded"] = True
        entry["status"] = status
        h.send_response(status)
        h.send_header("Content-Type", "application/json")
        h.send_header("Content-Length", str(len(raw)))
        h.end_headers()
        h.wfile.write(raw)

    def calls(self, forwarded_only=False):
        with self.lock:
            return [(e["method"], e["path"]) for e in self.log
                    if e["forwarded"] or not forwarded_only]

    def sent_order(self):
        with self.lock:
            return list(self.sent)

    def refused(self):
        with self.lock:
            return [(e["method"], e["path"]) for e in self.log if not e["forwarded"]]


def plan_hash(raw):
    canon = json.dumps(json.loads(raw), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canon.encode("utf-8")).hexdigest()


class StubGate:
    """Minimal robot-gate look-alike in mode sim. Drives nothing."""

    def __init__(self):
        self.lock = threading.Lock()
        self.approved = set()
        self.hold_latched = False
        self.hold_reasons = []
        self.requests = []
        self.headers_seen = []  # lower-case header names of every request
        stub = self

        class H(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *a):
                pass

            def do_GET(self):
                stub._serve(self, "GET", None)

            def do_POST(self):
                stub._serve(self, "POST", _read_body(self))

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.server.daemon_threads = True
        self.url = "http://127.0.0.1:%d" % self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()

    def health(self):
        return {"ok": True, "version": "stub", "mode": "sim", "estop_latched": self.hold_latched,
                "watchdog": {"configured": False, "is_hardware_estop": False,
                             "software_hold_latched": False}}

    def status(self):
        return {"trust_level": 0, "trust_level_name": "L0_OBSERVE", "hardware_eligible": False,
                "hold_latched": self.hold_latched, "is_hardware_estop": False,
                "last_move": {"mode": "sim", "executed_on_hardware": False}}

    def _serve(self, h, method, raw):
        path = urlsplit(h.path).path
        with self.lock:
            self.requests.append((method, path))
            self.headers_seen.append(sorted(k.lower() for k in h.headers.keys()))
            if (method, path) == ("GET", HEALTH):
                _reply(h, 200, self.health())
            elif (method, path) == ("GET", STATUS):
                _reply(h, 200, self.status())
            elif (method, path) == ("POST", DRY_RUN):
                body = json.loads(raw)
                ph = plan_hash(raw)
                self.approved.add(ph)
                _reply(h, 200, {"approved": True, "plan_hash": ph, "embodiment": "stub",
                                "checked_steps": len(body["steps"]), "swept_samples_checked": 0,
                                "failures": [], "min_cbf_margin_m": 0.05,
                                "mujoco_status": "not_configured", "ts_utc": "stub"})
            elif (method, path) == ("POST", EXECUTE):
                body = json.loads(raw)
                ph = plan_hash(raw)
                n = len(body["steps"])
                rep = {"succeeded": False, "plan_hash": ph, "goal": body.get("goal"),
                       "completed_steps": 0, "total_steps": n, "step_records": [],
                       "error": None, "recovery_hint": ""}
                if ph not in self.approved:
                    rep["error"] = "plan was not dry-run approved or changed after dry-run"
                elif self.hold_latched:
                    rep["step_records"] = [{"step_name": body["steps"][0].get("name", "step"),
                                            "attempts": 1, "decision": "DENY",
                                            "postcondition_passed": False,
                                            "failures": ["software gateway hold latched"]}]
                else:
                    rep.update(succeeded=True, completed_steps=n)
                _reply(h, 200, rep)
            elif (method, path) == ("POST", HOLD):
                reason = (json.loads(raw) or {}).get("reason")
                self.hold_reasons.append(reason)
                self.hold_latched = True
                _reply(h, 200, {"hold_latched": True, "estop_latched": True, "is_hardware_estop": False,
                                "latch_kind": "software_boundary_latch", "reason": reason, "mode": "sim"})
            else:
                _reply(h, 404, {"detail": "not found"})
