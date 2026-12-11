---
description: Run a plain-English robot goal through Graft Robotics robot-gate in SIM, approved on the glasses with a Motion Approval card (0 PL/SIL).
argument-hint: "<plain-English goal, e.g. 'look at the inspection mat', 'nudge up 2 cm', 'go to ready and back'>"
---

# Plain-English Robot Operation, Approved on the Glasses

Goal: `$ARGUMENTS`

- **Boundary (`0 PL/SIL`, Single-Bus-Owner):** robot-gate (`:8785`) owns the arm. This flow is SIM at `L0_OBSERVE` only: the pre-flight, the Motion Approval card on the glasses and the software HOLD carry **0 PL/SIL** credit and never replace a hardwired **ISO 13850** E-stop. Never call `:8785` yourself, never change its mode, trust tier, HOLD or E-stop, and never bypass it via shell, ROS or serial writes.
- **1. Inspect:** Run `python3 {{OG_ROOT}}/hosts/agent-host/propose_motion.py --cell-status` for the trust tier, active pose, named poses (`home` | `ready` | `inspect_mat` | `retract`) and workspace.
- **2. Propose (zero actuation first):** Use the highest-level input that fits, as in `propose_motion`: `--pose <name>` or `--pose a,b,c` waypoints, `--relative-m dx,dy,dz` from the active pose, `--target-m x,y,z`, or `--steps <file>` (IntentPlan: `goal`, 1-16 `steps` with `name`, `tool`, `target_xyz_m`; tools `arm.reach`, `arm.move_to`, `arm.home`, `arm.pick`, `arm.place`, `arm.state`, `status.report` only). Add `--goal <short_snake_case>`. Start and end at `home` unless the operator says otherwise; if you are unsure where something is, ask instead of guessing coordinates. Run it with `--preflight` first and summarize the verdict, clearance (mm) and planHash in 1-2 lines. On `DENY`, **STOP** and revise.
- **3. Approve on the glasses:** Send the same arguments without `--preflight`. Tell the operator in one line to look at the glasses (double tap or nod+tap approves; deny refuses; swipe up or double shake during the move is a software HOLD). Wait for the command to finish.
- **4. Report:** Give its result lines as printed (pre-flight, glasses decision, SIM execution) in 2-4 lines. Never resend a plan the operator denied unless they ask again. For real hardware (`L1_ATOMIC_ASSIST` and up), point to `/graft-robotics:operate` and robot-gate's console with the hardwired E-stop in reach; this command stays SIM.
