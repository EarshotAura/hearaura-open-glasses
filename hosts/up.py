#!/usr/bin/env python3
"""One command to start, check and stop the glasses agent stack. Standard library only.

    python3 hosts/up.py sim            # browser simulator as the glasses
    python3 hosts/up.py g2             # Even Realities G2 through the community gateway
    python3 hosts/up.py sim --duck     # the practice duck in place of the arm (no hardware)
    python3 hosts/up.py status         # what is running, the gate, the trust level, recent decisions
    python3 hosts/up.py stop
    python3 hosts/up.py install-command "$PROJECT_DIR"   # adds /glasses-operate, -preflight, -diagnose

`sim` and `g2` start a bridge and agent-host on 127.0.0.1, with the decision
log on. When robot-gate answers in mode sim, agent-host also gets --robot,
so `propose_motion.py` and `/glasses-operate` can send SIM plans to the glasses. With --duck,
agent-host gets --duck instead (the practice duck only; a real duck needs the
operator's own flags, see hosts/agent-host/README.md). Nothing here
switches the gate's mode, records trust runs, promotes, arms or releases:
`hosts/agent-host/trust.py` says what those steps are, and they stay yours.

Logs and pid files live in ~/.local/state/og-glasses (mode 700).
"""
import argparse
import http.client
import json
import os
import signal
import stat
import subprocess
import sys
import time
from urllib.parse import urlsplit

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STATE = os.path.expanduser(os.environ.get("OG_STATE", "~/.local/state/og-glasses"))
AGENT_HOST = ("127.0.0.1", 8773)
GATE = "http://127.0.0.1:8785"
SIM_PORT, G2_PORT = 8765, 8767
DEFAULT_GATEWAY = "http://127.0.0.1:8775"
DEFAULT_KEY = os.path.expanduser("~/.config/g2-gateway.key")
COMMANDS_DIR = os.path.join(ROOT, "hosts", "commands")
PROCS = ("bridge", "agent-host")


def say(msg=""):
    print(msg, flush=True)


def get_json(host, port, path, headers=None, timeout=2.0):
    conn = http.client.HTTPConnection(host, port, timeout=timeout)
    try:
        conn.request("GET", path, headers=headers or {})
        resp = conn.getresponse()
        data = resp.read()
        if resp.status != 200:
            raise OSError(f"GET {path} returned {resp.status}")
        return json.loads(data or b"{}")
    finally:
        conn.close()


def url_parts(url):
    p = urlsplit(url)
    if p.scheme != "http" or p.hostname not in ("127.0.0.1", "localhost", "::1"):
        raise SystemExit(f"{url} must be an http:// loopback URL")
    return p.hostname, p.port or 80


def port_busy(port):
    import socket
    with socket.socket() as s:
        s.settimeout(0.3)
        return s.connect_ex(("127.0.0.1", port)) == 0


def pid_file(name):
    return os.path.join(STATE, name + ".pid")


def read_pid(name):
    try:
        with open(pid_file(name)) as f:
            pid = int(f.read().strip())
        os.kill(pid, 0)
        return pid
    except (OSError, ValueError):
        return None


def gate_info(gate=GATE):
    try:
        host, port = url_parts(gate)
        health = get_json(host, port, "/v1/health")
        status = get_json(host, port, "/v1/bob/status")
        return health, status
    except (OSError, ValueError, http.client.HTTPException):
        return None, None


def start(name, argv, log_path):
    with open(log_path, "ab") as log:
        proc = subprocess.Popen(argv, stdout=log, stderr=log, stdin=subprocess.DEVNULL,
                                cwd=ROOT, start_new_session=True)
    with open(pid_file(name), "w") as f:
        f.write(str(proc.pid))
    return proc


def wait_state(timeout=8.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        try:
            return get_json(*AGENT_HOST, "/state")
        except (OSError, ValueError, http.client.HTTPException):
            time.sleep(0.2)
    return None


def agent_host_argv(args, bridge_port, decision_log, robot):
    """agent-host's command line. --duck is the practice duck only and never comes with --robot."""
    ah = [sys.executable, "hosts/agent-host/agent_host.py",
          "--bridge", f"http://127.0.0.1:{bridge_port}", "--decision-log", decision_log]
    if args.duck:
        return ah + ["--duck"]
    if robot:
        ah += ["--robot", "--gate", args.gate]
    return ah


def cmd_up(args):
    os.makedirs(STATE, mode=0o700, exist_ok=True)
    os.chmod(STATE, 0o700)
    if read_pid("agent-host") or port_busy(AGENT_HOST[1]):
        say(f"agent-host is already running on 127.0.0.1:{AGENT_HOST[1]}.")
        say("Stop it first: python3 hosts/up.py stop (or stop the one you started by hand).")
        return 1
    bridge_port = SIM_PORT if args.mode == "sim" else G2_PORT
    if port_busy(bridge_port):
        say(f"Port {bridge_port} is in use; the {args.mode} bridge needs it. Stop what is using it first.")
        return 1

    # The gate decides whether the robot part is on. The duck replaces it (one stop path).
    robot = False
    if args.duck:
        say("Duck: on, PRACTICE (the practice duck in agent-host, no hardware). The arm flow is off.")
    elif args.no_robot:
        say("Robot: off (--no-robot).")
    else:
        health, status = gate_info(args.gate)
        if health is None:
            say(f"Robot: off. robot-gate is not answering at {args.gate}; start it to send SIM plans.")
        elif health.get("mode") != "sim":
            say(f"Robot: off. robot-gate is in mode {health.get('mode')}; the glasses robot flow is SIM only.")
        else:
            robot = True
            say(f"Robot: on, SIM only. robot-gate {health.get('version')} mode sim, "
                f"{status.get('trust_level_name', '?')}.")
            if int(status.get("trust_level") or 0) != 0:
                say("  Note: trust is above L0, so the glasses robot flow will stop at its pre-check (by design).")

    if args.mode == "sim":
        bridge = [sys.executable, "hosts/sim/bridge.py", "--sim", "--port", str(bridge_port)]
    else:
        key = os.path.expanduser(args.gateway_key_file)
        if not os.path.isfile(key):
            say(f"G2: no gateway key at {key}. Follow hosts/even-g2/README.md to make one and start the gateway.")
            return 1
        if os.stat(key).st_mode & (stat.S_IRWXG | stat.S_IRWXO):
            say(f"G2: {key} is readable by other users; run: chmod 600 {key}")
            return 1
        with open(key, encoding="utf-8") as f:
            api_key = f.read().strip()
        try:
            st = get_json(*url_parts(args.gateway), "/api/status", headers={"X-API-Key": api_key})
            g = st.get("glasses") if isinstance(st.get("glasses"), dict) else {}
            say(f"G2: gateway answering, glasses {g.get('phase', '?')}"
                f"{' (ready)' if g.get('ready') else ''}.")
        except (OSError, ValueError, http.client.HTTPException) as exc:
            say(f"G2: gateway not answering at {args.gateway} ({exc}). Starting anyway; the bridge keeps "
                "retrying. Start the gateway as in hosts/even-g2/README.md.")
        bridge = [sys.executable, "hosts/even-g2/g2_bridge.py", "--port", str(bridge_port),
                  "--gateway", args.gateway, "--gateway-key-file", key]

    decision_log = os.path.expanduser(args.decision_log or os.path.join(STATE, "decisions.jsonl"))
    start("bridge", bridge, os.path.join(STATE, "bridge.log"))
    time.sleep(0.8)
    ah = agent_host_argv(args, bridge_port, decision_log, robot)
    start("agent-host", ah, os.path.join(STATE, "agent-host.log"))
    st = wait_state()
    if st is None:
        say(f"agent-host did not come up; see {os.path.join(STATE, 'agent-host.log')}")
        cmd_stop(args)
        return 1

    say("")
    say(f"Running: {args.mode} bridge on :{bridge_port}, agent-host on :{AGENT_HOST[1]}.")
    say(f"Decision log: {decision_log}")
    if args.mode == "sim":
        say("Open the simulator from the address in the bridge log (it holds a private token):")
        if sys.stdout.isatty():
            for line in open(os.path.join(STATE, "bridge.log"), encoding="utf-8", errors="replace"):
                if "#t=" in line:
                    say("  " + line.strip())
        else:
            say(f"  grep -o 'http://[^ ]*#t=[^ ]*' {os.path.join(STATE, 'bridge.log')} | tail -1")
        say("Keep that tab in front: hidden tabs stop sending, and prompts go to the terminal.")
    else:
        say("On the glasses: double tap approves, swipe down denies, swipe up is a software HOLD.")
        if args.duck:
            say("With the duck, swipe up sends the duck's stop (robot.stop; it stays standing).")
    say("")
    say("Try it:")
    if robot:
        say("  python3 hosts/agent-host/propose_motion.py --pose home,ready,home   # Motion Approval card (SIM)")
    if args.duck:
        say("  python3 hosts/agent-host/propose_motion.py --duck --skill nod     # duck card (PRACTICE)")
    say("  python3 hosts/up.py status")
    say("  python3 hosts/agent-host/trust.py                              # the trust ladder, next step")
    return 0


def cmd_status(args):
    for name in PROCS:
        pid = read_pid(name)
        say(f"{name:11} {'running, pid ' + str(pid) if pid else 'not started by up.py'}")
    try:
        st = get_json(*AGENT_HOST, "/state")
        say(f"glasses     link {st.get('link')}, {st.get('transport')}, liveness {st.get('liveness')}, "
            f"fresh {st.get('sensors_fresh')}")
        if st.get("visible_prompt"):
            say(f"on screen   prompt {st['visible_prompt'].get('prompt_id')}")
        for d in (st.get("recent_decisions") or [])[-3:]:
            say(f"decision    {d.get('title', '')}: {d.get('decision')} ({d.get('source') or d.get('reason')})")
    except (OSError, ValueError, http.client.HTTPException):
        say("glasses     agent-host not answering on :8773")
    health, status = gate_info(args.gate)
    if health is None:
        say(f"robot-gate  not answering at {args.gate}")
    else:
        held = health.get("estop_latched") or status.get("hold_latched")
        say(f"robot-gate  {health.get('version')} mode {health.get('mode')}, {status.get('trust_level_name')}"
            f"{', HOLD LATCHED' if held else ''}")
    return 0


def cmd_stop(args):
    stopped = 0
    for name in reversed(PROCS):
        pid = read_pid(name)
        if pid:
            try:
                os.killpg(pid, signal.SIGTERM)
            except OSError:
                try:
                    os.kill(pid, signal.SIGTERM)
                except OSError:
                    pass
            stopped += 1
        try:
            os.unlink(pid_file(name))
        except OSError:
            pass
    say(f"Stopped {stopped} process{'es' if stopped != 1 else ''}.")
    return 0


def command_sources():
    """The glasses-* command templates (hosts/commands/*.md): name -> (description, hint, body)."""
    out = {}
    for fn in sorted(os.listdir(COMMANDS_DIR)):
        if not fn.endswith(".md"):
            continue
        with open(os.path.join(COMMANDS_DIR, fn), encoding="utf-8") as f:
            text = f.read().replace("{{OG_ROOT}}", ROOT)
        _, front, body = text.split("---", 2)
        meta = {}
        for line in front.strip().splitlines():
            k, _, v = line.partition(":")
            meta[k.strip()] = v.strip().strip('"')
        out[fn[:-3]] = (meta.get("description", ""), meta.get("argument-hint", ""), body.lstrip("\n"), text)
    return out


def gemini_toml(description, body):
    """A Gemini CLI custom command: $ARGUMENTS becomes {{args}}."""
    body = body.replace("$ARGUMENTS", "{{args}}").replace("\\", "\\\\").replace('"""', '\\"""')
    desc = description.replace("\\", "\\\\").replace('"', '\\"')
    return f'description = "{desc}"\nprompt = """\n{body}"""\n'


def cmd_install(args):
    project = os.path.abspath(os.path.expanduser(args.project))
    if not os.path.isdir(project):
        say(f"{project} is not a folder")
        return 1
    claude_dir = os.path.join(project, ".claude", "commands")
    gemini_dir = os.path.join(project, ".gemini", "commands", "glasses")
    os.makedirs(claude_dir, exist_ok=True)
    os.makedirs(gemini_dir, exist_ok=True)
    names = []
    for name, (desc, _hint, body, full) in command_sources().items():
        with open(os.path.join(claude_dir, name + ".md"), "w", encoding="utf-8") as f:
            f.write(full)
        short = name[len("glasses-"):]
        with open(os.path.join(gemini_dir, short + ".toml"), "w", encoding="utf-8") as f:
            f.write(gemini_toml(desc, body))
        names.append(short)
    say(f"Installed in {project}:")
    say("  Claude Code: " + ", ".join("/glasses-" + n for n in names))
    say("  Gemini CLI:  " + ", ".join("/glasses:" + n for n in names))
    say("Try: /glasses-operate look at the inspection mat and come back")
    say("HOLD: swipe up / double shake on the glasses, or /graft-robotics:hold (both software, 0 PL/SIL).")
    return 0


def build_parser():
    p = argparse.ArgumentParser(description="Start, check and stop the glasses agent stack.")
    p.add_argument("--gate", default=GATE, help="robot-gate URL, loopback (default %(default)s)")
    sub = p.add_subparsers(dest="cmd", required=True)
    for mode in ("sim", "g2"):
        s = sub.add_parser(mode, help=f"start with the {'browser simulator' if mode == 'sim' else 'Even G2'}")
        s.set_defaults(mode=mode)
        s.add_argument("--no-robot", action="store_true", help="leave the robot flow off")
        s.add_argument("--duck", action="store_true",
                       help="the practice duck in place of the arm flow (practice only, no hardware)")
        s.add_argument("--decision-log", help="default: ~/.local/state/og-glasses/decisions.jsonl")
        if mode == "g2":
            s.add_argument("--gateway", default=DEFAULT_GATEWAY)
            s.add_argument("--gateway-key-file", default=DEFAULT_KEY)
    sub.add_parser("status")
    sub.add_parser("stop")
    i = sub.add_parser("install-command", help="add the /glasses-* commands to a project (Claude Code and Gemini CLI)")
    i.add_argument("project")
    return p


def main(argv=None):
    args = build_parser().parse_args(argv)
    if args.cmd in ("sim", "g2"):
        return cmd_up(args)
    return {"status": cmd_status, "stop": cmd_stop, "install-command": cmd_install}[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
