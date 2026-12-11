---
description: Run robot-gate's deterministic 5-stage pre-flight (dry-run, zero actuation) on a pose, nudge, point or plan before anything goes to the glasses.
argument-hint: "[pose <name|a,b,c> | relative_m dx,dy,dz | target_m x,y,z | steps <file>]"
---

# Pre-Flight Check for the Glasses Flow

Arguments: `$ARGUMENTS`

1. **Check readiness:** Run `python3 {{OG_ROOT}}/hosts/agent-host/propose_motion.py --cell-status` for the trust tier (`L0_OBSERVE` expected for the glasses flow), active pose, named poses and workspace.
2. **Preview (zero actuation):** Parse `$ARGUMENTS` into `--pose`, `--relative-m`, `--target-m` or `--steps` (default `--pose ready`) and run `propose_motion.py ... --preflight`. robot-gate dry-runs it (5-stage Envelope 0.2) and prints the verdict, clearance (mm) and planHash.
3. **Enforce the gate:** Summarize verdict, clearance and any failure in 2-4 plain lines. On `DENY`, **STOP** and revise; never bypass robot-gate via shell, ROS or serial writes.
4. **Next:** On `ALLOW`, offer `/glasses-operate` to send it to the glasses for approval (SIM). Remind the operator that pre-flight is a software check with **0 PL/SIL** credit and never replaces a hardwired **ISO 13850** E-stop.
