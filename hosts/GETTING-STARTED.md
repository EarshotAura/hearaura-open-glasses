# Getting started: glasses, Claude Code and a robot arm (draft 0.6)

One page from nothing to approving robot plans on your glasses, then
climbing robot-gate's trust ladder. Everything robot-related here starts in
SIM. The software HOLD and every trust level carry 0 PL/SIL. None of it
replaces a hardwired E-stop, and you need one within reach before any real
arm moves.

The gestures for every input (G2, open glasses, the simulator) are in one
table: [GESTURES.md](GESTURES.md).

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

The commands match the Graft Robotics plugin (robot-gate's Claude Code
plugin and Gemini CLI extension): the same verbs, the same `propose_motion`
inputs, the same ALLOW/DENY verdict with clearance and planHash. The
difference is where approval happens: a Motion Approval card on the glasses,
and SIM only.

```bash
python3 hosts/up.py install-command "$PROJECT_DIR"   # your test project, as in claude-pager/INSTALL.md
```

| Graft Robotics plugin | Glasses (Claude Code) | Glasses (Gemini CLI) | What it does |
|---|---|---|---|
| `/graft-robotics:operate` | `/glasses-operate` | `/glasses:operate` | plain-English goal, pre-flight, approve on the glasses, run in SIM |
| `/graft-robotics:preflight` | `/glasses-preflight` | `/glasses:preflight` | dry-run only: verdict, clearance, planHash; zero actuation |
| `/graft-robotics:diagnose` | `/glasses-diagnose` | `/glasses:diagnose` | read-only status and the next step on the trust ladder |
| `/graft-robotics:hold` | swipe up (G2) or double shake | same | software HOLD during a move; `/graft-robotics:hold` works too |

```
/glasses-operate look at the inspection mat and come back
```

Without an agent, `propose_motion.py` takes the plugin's `propose_motion`
inputs:

```bash
python3 hosts/agent-host/propose_motion.py --cell-status
python3 hosts/agent-host/propose_motion.py --pose home,inspect_mat,home --preflight
python3 hosts/agent-host/propose_motion.py --pose home,inspect_mat,home --goal look_at_mat
python3 hosts/agent-host/propose_motion.py --relative-m 0,0,0.02     # nudge from the active pose
python3 hosts/agent-host/propose_motion.py --target-m 0.16,0,0.12
python3 hosts/agent-host/propose_motion.py --steps plan.json
```

```
Pre-flight ALLOW · clearance 90 mm · planHash afdffc0b · 3 steps
Glasses APPROVED (double_tap).
executed in SIM: 3/3 steps, nothing moved on hardware.
```

On `DENY` it stops; revise the plan, never work around the gate. Plans may
use arm motion tools only (`arm.reach`, `arm.move_to`, `arm.home`,
`arm.pick`, `arm.place`, `arm.state`, `status.report`).

## 4. Climb the trust ladder

```bash
python3 hosts/agent-host/trust.py --decision-log ~/.local/state/og-glasses/decisions.jsonl   # up.py's log
```

It reads robot-gate (GET only) and prints the level you are at, the clean
runs you have and need, and the next steps in order. It never records a
run, promotes, arms or releases anything; you do those in robot-gate's
console (`http://127.0.0.1:8785/console`) after checking the hardware by
hand:

| Level | Allows | To move up |
|---|---|---|
| `L0_OBSERVE` | no motion; sim and dry-runs (the glasses robot flow lives here) | 1 clean run |
| `L1_ATOMIC_ASSIST` | one real action at a time, 30% speed, 50% force, approval every step | 3 clean runs |
| `L2_SUPERVISED_CHAIN` | multi-step tasks, 60% speed, approval per chain | 5 clean runs and a frozen skill file |
| `L3_AUTONOMOUS_FROZEN` | frozen skills only, needs the watchdog heartbeat | |

Every promotion asks you to confirm the hardwired E-stop, checks every
servo the gate reports for your robot against that robot's own limits (for
the 6-servo SO-ARM101 arm: at least 10.5 V, under 60 C), and moves one level
at a time. Any fault demotes and the count
starts again. Promotion does not put the gate in live mode; that is a
separate start of robot-gate, also yours.

The glasses robot flow is SIM at L0 by design. Above L0 its pre-check stops
on purpose, and real moves go through the console or Claude Code with
`/graft-robotics:operate`, E-stop in reach.

## 5. A duck instead of the arm (practice first)

agent-host can drive a Microduck in place of the arm: one skill at a time,
a short capped walk, a stop on swipe up, and a glance card with the duck's
state. Start with the practice duck; it needs no hardware and no token:

```bash
python3 hosts/up.py sim --duck
python3 hosts/agent-host/propose_motion.py --duck --skill nod
```

Every duck card says `PRACTICE` or `REAL` and `no gate`. Double tap is go,
swipe down is no, swipe up sends the duck's stop (`robot.stop`: it stops
and stays standing). A sound such as a doorbell can stop the duck; it never
moves it. The stop is software with no PL or SIL credit. With a real duck,
keep a hand ready to pick the duck up.

`up.py` only starts the practice duck. A real duck needs the operator's own
token file and flags, and a checklist session: see the duck section of
[agent-host/README.md](agent-host/README.md#real-duck-session-operator-only).
