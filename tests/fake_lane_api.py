"""A stand-in for duckbatch's wander/lane_api.py, for tests/test_duck.py only.

It speaks plain HTTP to a fake rendezvous on loopback (FakeRendezvous in
test_duck.py) and keeps the same surface duck.LaneTarget expects:
connect(token_file=, user_agent=), call, notify_move, stop_now, close, and a
typed LaneBlocked value for a 429. No real lane, no real token: the token
file a test passes holds a made-up string.
"""
import http.client
import json
from urllib.parse import urlsplit

SERVER_URL = None  # set by the test before connect()


class LaneBlocked:
    def __init__(self, status=429):
        self.status = status


class FakeLane:
    def __init__(self, url, token, user_agent):
        parts = urlsplit(url)
        assert parts.hostname == "127.0.0.1", "the fake lane is loopback only"
        self.host, self.port = parts.hostname, parts.port
        self.token = token
        self.user_agent = user_agent
        self.blocked = False

    def _post(self, path, body):
        if self.blocked:
            return LaneBlocked()
        conn = http.client.HTTPConnection(self.host, self.port, timeout=3)
        try:
            conn.request("POST", path, body=json.dumps(body).encode("utf-8"), headers={
                "Content-Type": "application/json", "User-Agent": self.user_agent,
                "X-Test-Token": self.token})
            resp = conn.getresponse()
            raw = resp.read()
        finally:
            conn.close()
        if resp.status == 429:
            self.blocked = True
            return LaneBlocked()
        if resp.status != 200:
            raise OSError(f"fake lane answered {resp.status}")
        return json.loads(raw or b"null")

    def call(self, method, params):
        return self._post("/call", {"method": method, "params": params})

    def notify_move(self, vx, vy, vyaw):
        out = self._post("/move", {"vx": vx, "vy": vy, "vyaw": vyaw})
        return out if isinstance(out, LaneBlocked) else True

    def stop_now(self):
        return self._post("/stop", {})

    def close(self):
        pass


def connect(token_file, user_agent):
    with open(token_file, encoding="utf-8") as f:  # the lane library reads it, never duck.py
        token = f.read().strip()
    return FakeLane(SERVER_URL, token, user_agent)
