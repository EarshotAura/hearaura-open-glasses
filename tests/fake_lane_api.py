"""A stand-in for duckbatch's wander/lane_api.py, for the duck tests only.

It speaks plain HTTP to a fake rendezvous on loopback (FakeRendezvous in
test_duck.py) and keeps the surface duck.LaneTarget uses from the real one:
connect(token_file, peer_id, client) -> Lane; call, notify_move, stop_now,
latest, blocked, down, clock, close; LaneBlocked and LaneDown as falsy values
(never exceptions); LaneError when connect fails. Like the real library, once
a 429 has come back nothing more goes out, except that stop_now tries once
each time it is called. No real lane, no real token: the token file a test
passes holds a made-up string.
"""
import http.client
import json
import time
from urllib.parse import urlsplit

SERVER_URL = None  # set by the test before connect()
LIBRARY = "duckbatch-lane/0.1 (fake)"


class LaneBlocked:
    def __init__(self, method, retry_after_s=None, status=429):
        self.method, self.retry_after_s, self.status = method, retry_after_s, status

    def __bool__(self):
        return False


class LaneDown:
    def __init__(self, method, reason):
        self.method, self.reason = method, reason

    def __bool__(self):
        return False

    def __str__(self):
        return f"LANE DOWN: {self.method}: {self.reason}"


class LaneError(Exception):
    def __init__(self, message, result=None):
        super().__init__(message)
        self.result = result


def user_agent(client):
    return f"{client} {LIBRARY}"


class Lane:
    def __init__(self, url, token, peer_id, client):
        parts = urlsplit(url)
        assert parts.hostname == "127.0.0.1", "the fake lane is loopback only"
        self.host, self.port = parts.hostname, parts.port
        self._token = token
        self.peer_id = peer_id
        self.user_agent = user_agent(client)
        self.blocked = None
        self.down = None
        self.clock = time.monotonic
        self.frame = None  # (state, arrived): a test may put a robot.state frame here

    def _post(self, path, body, method):
        conn = http.client.HTTPConnection(self.host, self.port, timeout=3)
        try:
            conn.request("POST", path, body=json.dumps(body).encode("utf-8"), headers={
                "Content-Type": "application/json", "User-Agent": self.user_agent,
                "X-Test-Token": self._token})
            resp = conn.getresponse()
            raw = resp.read()
        except OSError as exc:
            self.down = str(exc)
            return LaneDown(method, self.down)
        finally:
            conn.close()
        if resp.status == 429:
            self.blocked = LaneBlocked(method)
            return self.blocked
        if resp.status != 200:
            return LaneDown(method, f"HTTP {resp.status}")
        return json.loads(raw or b"null")

    def _refusal(self, method):
        if self.blocked is not None:
            return LaneBlocked(method)
        if self.down is not None:
            return LaneDown(method, self.down)
        return None

    def call(self, method, params=None):
        refused = self._refusal(method)  # falsy: never chain it with `or`
        if refused is not None:
            return refused
        return self._post("/call", {"method": method, "params": params or {}}, method)

    def notify_move(self, vx, vy=0.0, vyaw=0.0):
        refused = self._refusal("robot.move")
        if refused is not None:
            return refused
        out = self._post("/move", {"vx": vx, "vy": vy, "vyaw": vyaw}, "robot.move")
        return out if isinstance(out, (LaneBlocked, LaneDown)) else True

    def stop_now(self):
        # Tries once even while blocked, as the real library does.
        out = self._post("/stop", {}, "robot.stop")
        return out if isinstance(out, (LaneBlocked, LaneDown)) else True

    def latest(self, method):
        if method != "robot.state" or self.frame is None:
            return None, None
        return self.frame

    def close(self):
        self.down = self.down or "closed"


def connect(token_file, peer_id, client):
    with open(token_file, encoding="utf-8") as f:  # the lane library reads it, never duck.py
        token = f.read().strip()
    if not peer_id:
        raise LaneError("no peer")
    return Lane(SERVER_URL, token, peer_id, client)
