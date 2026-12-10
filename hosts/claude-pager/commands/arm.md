---
description: Ask the robot arm to do something in SIM; you approve it on the glasses
argument-hint: what the arm should do, in plain words
---

The user wants the robot arm to: $ARGUMENTS

Turn that into a robot-gate IntentPlan and send it to the glasses for approval.
Everything here is SIM only: robot-gate dry-runs the plan, the card shows on
the glasses, and only the wearer's approval runs it, in simulation.

1. See what the arm can reach:
   `python3 {{OG_ROOT}}/hosts/agent-host/propose.py --list-poses`
2. Prefer named poses. If the request maps onto them, send:
   `python3 {{OG_ROOT}}/hosts/agent-host/propose.py --poses <a,b,c> --goal <short_snake_case_goal>`
   Start and end at `home` unless the user says otherwise.
3. If it needs other points, write the plan to a file in the session's
   scratch folder and send it with `--file`. Rules:
   - `goal`: short snake_case. 1 to 16 `steps`, each with `name`, `tool`
     and `target_xyz_m` [x, y, z] in metres, inside the workspace that
     `--list-poses` prints.
   - Tools: only `arm.reach`, `arm.move_to`, `arm.home`, `arm.pick`,
     `arm.place`, `arm.state`, `status.report`. propose.py refuses others.
   - Keep moves small and above the bench. If you are not sure where
     something is, ask the user instead of guessing coordinates.
   Check it first with `--check`, then send it without.
4. Tell the user in one line to look at the glasses, then wait for the
   command to finish. Report the result line it prints, as is.

Never call robot-gate (port 8785) yourself, never change its mode, trust
level, HOLD or E-stop, and never resend a plan the wearer denied unless the
user asks again. The HOLD on the glasses is software (0 PL/SIL), not an
emergency stop.
