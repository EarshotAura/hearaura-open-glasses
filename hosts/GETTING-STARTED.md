# Getting started: glasses, Claude Code and a robot arm (draft 0.6)

One page from nothing to approving robot plans on your glasses, then
climbing robot-gate's trust ladder. Everything robot-related here starts in
SIM. The software HOLD and every trust level carry 0 PL/SIL. None of it
replaces a hardwired E-stop, and you need one within reach before any real
arm moves.

## 1. Start (one command)

You need Python 3 and, for the robot part, robot-gate running in mode sim on
127.0.0.1:8785.

```bash
python3 hosts/up.py sim     # browser simulator as the glasses (no hardware)
python3 hosts/up.py g2      # Even Realities G2 (set up hosts/even-g2/README.md first)
```

It starts a bridge and agent-host on 127.0.0.1, turns on the decision log,
and turns on the robot flow when robot-gate answers in mode sim. For `sim`
it tells you where the simulator address is; open it and keep the tab in
front.

```bash
python3 hosts/up.py status  # glasses link, the gate, trust level, last decisions
python3 hosts/up.py stop
```

## 2. Claude Code prompts on the glasses

Follow [claude-pager/INSTALL.md](claude-pager/INSTALL.md) once: a test
project, its hook settings (you install those), and
`claude --setting-sources project --permission-mode manual`. Short Bash
commands then show on the glasses for approval.

## 3. Ask the arm in plain words

```bash
python3 hosts/up.py install-command ~/projects/pager-test
```

In that project's Claude Code session:

```
/arm look at the inspection mat and come back
```

Claude reads the arm's named poses and workspace, builds a plan (arm motion
tools only), and sends it with `propose.py`. robot-gate dry-runs it, the
card shows on the glasses with `SIM no hardware`, and you approve or deny
there. Approved plans run in simulation. Swipe up (G2) or double shake
(open glasses) during the move sends a software HOLD.

Without Claude:

```bash
python3 hosts/agent-host/propose.py --list-poses
python3 hosts/agent-host/propose.py --poses home,inspect_mat,home --goal look_at_mat
```

## 4. Climb the trust ladder

```bash
python3 hosts/agent-host/trust.py --decision-log ~/projects/pager-test/decisions.jsonl
```

It reads robot-gate (GET only) and prints the level you are at, the clean
runs you have and need, and the next steps in order. It never records a
run, promotes, arms or releases anything; you do those in robot-gate's
console (`http://127.0.0.1:8785/console`) after checking the hardware by
hand:

| Level | Allows | To move up |
|---|---|---|
| L0 OBSERVE | no motion; sim and dry-runs (the glasses robot flow lives here) | 1 clean run |
| L1 ATOMIC ASSIST | one real action at a time, 30% speed, 50% force, approval every step | 3 clean runs |
| L2 SUPERVISED CHAIN | multi-step tasks, 60% speed, approval per chain | 5 clean runs and a frozen skill file |
| L3 AUTONOMOUS FROZEN | frozen skills only, needs the watchdog heartbeat | |

Every promotion asks you to confirm the hardwired E-stop, checks all 6
servos, and moves one level at a time. Any fault demotes and the count
starts again. Promotion does not put the gate in live mode; that is a
separate start of robot-gate, also yours.

The glasses robot flow is SIM at L0 by design. Above L0 its pre-check stops
on purpose, and real moves go through the console or Claude Code with
`/graft-robotics:operate`, E-stop in reach.
