---
description: Read-only diagnostics for the glasses stack (bridge, agent-host, glasses link, robot-gate, trust ladder, recent decisions), with the next step on the trust ladder.
argument-hint: "[glasses | gate | trust | decisions]"
---

# Read-Only Glasses Stack Diagnostics (`L0_OBSERVE`)

Focus: `$ARGUMENTS`

- **Strict Invariant:** Read-only. Never start, stop or reconfigure robot-gate, never record trust runs, promote, arm, release or clear a HOLD, and never send motion.
- **1. Snapshot:** Run `python3 {{OG_ROOT}}/hosts/up.py status`: processes, glasses link (`transport`, `liveness`: `sensors` or `heartbeat`), the prompt on screen, the last decisions, and robot-gate's mode, trust tier and HOLD.
- **2. Trust ladder:** Run `python3 {{OG_ROOT}}/hosts/agent-host/trust.py` (add `--decision-log <file>` if the operator uses one): tier, clean runs at this tier, demotions, last event, and the ordered next steps.
- **3. Report:** A short root-cause checklist with safe next commands, e.g. `python3 {{OG_ROOT}}/hosts/up.py sim` or `g2`, or reopening the simulator tab. Promotion steps (Log Clean Run, the hardwired E-stop test, Promote +1 in `http://127.0.0.1:8785/console`) are the operator's; say so plainly. Remind them that software checks carry **0 PL/SIL** credit and never replace a hardwired **ISO 13850** E-stop.
