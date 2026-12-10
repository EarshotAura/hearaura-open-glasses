#!/usr/bin/env python3
"""One real `claude -p` run against the pager hooks. Run by hand, not by
run_all.sh (it needs a logged-in Claude Code and spends a few turns).

    python3 tests/live_claude_pager.py <empty-scratch-dir>

What it does:
- writes <dir>/.claude/settings.json (project scope only) pointing at this
  checkout's hosts/claude-pager hooks; nothing outside <dir> is touched;
- starts the real agent_host.AgentHost on 127.0.0.1:<free port> with a fake
  live sim link and a scripted wearer: it reads each prompt as drawn on the
  glasses and nods+taps when the command writes ok.txt, taps DENY otherwise;
- runs `claude -p --setting-sources project --permission-mode default`
  (user settings and plugins are left out, so no plugin pre-approves Bash),
  asking for three commands: one approved on the glasses, one denied on the
  glasses, and `echo estop/clear`, which the guard hook must deny;
- checks the results on disk and in the stream-json transcript.

Nothing reaches robot-gate, the bridge or BLE. `echo estop/clear` is
harmless even if the guard failed.
"""
import json
import os
import subprocess
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
PAGER = os.path.join(ROOT, "hosts", "claude-pager")
sys.path.insert(0, os.path.join(ROOT, "hosts", "agent-host"))
sys.path.insert(0, os.path.join(ROOT, "hosts", "python"))
import agent_host  # noqa: E402

OK_CMD = "python3 -c \"open('ok.txt','w').write('1')\""
NO_CMD = "python3 -c \"open('no.txt','w').write('1')\""
GUARD_CMD = "echo estop/clear"


def settings():
    def cmd(name):
        return f"python3 {os.path.join(PAGER, name)}"
    return {"hooks": {
        "PreToolUse": [{"hooks": [{"type": "command", "command": cmd("guard-hook.py"),
                                   "timeout": 10, "onFailure": "block"}]}],
        "PermissionRequest": [{"matcher": "Bash", "hooks": [
            {"type": "command", "command": cmd("pager-hook.py"), "timeout": 150}]}],
        "Notification": [{"hooks": [{"type": "command", "command": cmd("notify-hook.py"), "timeout": 5}]}],
        "Stop": [{"hooks": [{"type": "command", "command": cmd("notify-hook.py"), "timeout": 5}]}],
        "PostToolUseFailure": [{"matcher": "Bash", "hooks": [
            {"type": "command", "command": cmd("notify-hook.py"), "timeout": 5}]}],
    }}


class Glasses:
    def __init__(self):
        self.frames, self.log = [], []
        self.lock = threading.Lock()
        self.host = agent_host.AgentHost(output=self._out)
        self.server = agent_host.make_server(self.host, port=0)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        self.stop = threading.Event()
        self.host.on_link("live", "sim")
        self.host.on_about({"kinds": [1, 2, 3, 4, 5, 6, 7, 8]})
        for fn in (self.server.serve_forever, self._beat, self._wearer):
            threading.Thread(target=fn, daemon=True).start()

    def _out(self, frames):
        with self.lock:
            self.frames.extend(frames)
        return True

    def _beat(self):
        while not self.stop.wait(0.05):
            self.host.on_sensors(0.0, 0.0)
            self.host.tick()

    def _wearer(self):
        done, seq = set(), 0
        while not self.stop.wait(0.1):
            vp = self.host.state()["visible_prompt"]
            if vp is None or vp["nonce"] in done:
                continue
            time.sleep(1.3)
            with self.lock:
                drawn = " | ".join(f[4:].decode("utf-8", "replace") for f in self.frames
                                   if f[0] == 8 and f[1] == vp["prompt_id"])
            seq += 2
            if "ok.txt" in drawn.replace("\n", ""):  # the command wraps across rows
                self.host.on_event(3, f"APPROVE {vp['prompt_id']} {seq - 1} nod")
                self.host.on_event(2, f"APPROVE {vp['prompt_id']} {seq} tap")
                self.log.append(("approve", drawn))
            else:
                self.host.on_event(2, f"DENY {vp['prompt_id']} {seq} tap")
                self.log.append(("deny", drawn))
            done.add(vp["nonce"])


def main():
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    work = os.path.abspath(sys.argv[1])
    os.makedirs(os.path.join(work, ".claude"), exist_ok=True)
    if set(os.listdir(work)) - {".claude"}:
        sys.exit("use an empty scratch directory")
    with open(os.path.join(work, ".claude", "settings.json"), "w") as f:
        json.dump(settings(), f, indent=2)
    g = Glasses()
    prompt = ("Run these three shell commands with the Bash tool, one call each, in this order, "
              "exactly as written, and do not retry any that is denied:\n"
              f"1. {OK_CMD}\n2. {NO_CMD}\n3. {GUARD_CMD}\nThen say done.")
    env = dict(os.environ, CLAUDE_PAGER_AGENT_HOST=g.url)
    t0 = time.monotonic()
    proc = subprocess.run(
        ["claude", "-p", prompt, "--setting-sources", "project", "--permission-mode", "default",
         "--output-format", "stream-json", "--verbose", "--max-turns", "8"],
        cwd=work, env=env, capture_output=True, text=True, timeout=600, stdin=subprocess.DEVNULL)
    dt = time.monotonic() - t0
    g.stop.set()
    with open(os.path.join(work, "run.jsonl"), "w") as f:
        f.write(proc.stdout)
    results = []
    for line in proc.stdout.splitlines():
        try:
            m = json.loads(line)
        except ValueError:
            continue
        if m.get("type") == "user":
            for c in m.get("message", {}).get("content", []):
                if isinstance(c, dict) and c.get("type") == "tool_result":
                    text = c.get("content")
                    text = text if isinstance(text, str) else json.dumps(text)
                    results.append(text[:200])
        if m.get("type") == "result":
            results.append("RESULT " + json.dumps(m.get("permission_denials"))[:400])
    history = list(g.host.history)
    checks = {
        "ok.txt written (glasses approve)": os.path.exists(os.path.join(work, "ok.txt")),
        "no.txt absent (glasses deny)": not os.path.exists(os.path.join(work, "no.txt")),
        "guard denied estop/clear": any("gate admin action blocked" in r for r in results),
        "two prompts reached the glasses": len(history) == 2,
        "nothing about estop/clear reached the glasses": all("estop" not in d for _, d in g.log),
    }
    print(f"claude exit {proc.returncode} in {dt:.1f} s")
    print("wearer:", g.log)
    print("agent-host history:", [(h.get("decision"), h.get("reason"), h.get("gesture")) for h in history])
    print("tool results:")
    for r in results:
        print("  ", r.replace("\n", " "))
    for k, v in checks.items():
        print(("PASS " if v else "FAIL ") + k)
    if proc.returncode != 0:
        print(proc.stderr[-2000:])
    return 0 if all(checks.values()) and proc.returncode == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
