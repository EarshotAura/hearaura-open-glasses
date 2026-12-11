# Gestures: one table for every input (draft 0.6)

This is the canonical list. Every other page that names a gesture must agree
with it, and `tests/test_docs_vocab.py` fails when one does not.

| Input | Approve (go) | Deny | Stop or HOLD | Ignored |
|---|---|---|---|---|
| Even Realities G2 (either temple or the R1 ring) | double tap | swipe down | swipe up | single tap |
| Open glasses (head motion and a touch pad) | nod then tap, or nod twice within 2 s | a `DENY` event, or let the prompt time out | double shake, long press or triple tap | a nod alone, a tap alone |
| Browser simulator (Agent Input panel) | Nod then Tap | let the 30 s TTL run out (no deny button yet) | Hold | |

Rules that hold for every row:

- Approval counts only after the card has been on screen for 1 s, and only
  for the prompt that is visible now.
- One input is enough to deny. A timeout is a deny.
- A HOLD never answers a prompt, and a deny never becomes a HOLD.
- A sound never counts as a gesture. It can stop the duck; it never moves it
  or answers a card.
- Every state is drawn on the glasses. Nothing here relies on sound.

## What the stop does, per robot

| Target | Card hints | Stop or HOLD sends | After it |
|---|---|---|---|
| Arm through robot-gate (`--robot`, SIM only) | on the G2: `2x tap: approve   swipe down: deny`, `swipe up: HOLD (software, not an E-stop)` | a software HOLD to robot-gate | `HOLD SENT`, then `CONFIRMED BY GATE` once the gate latches it |
| Arm on a live gate or in full auto (`--robot`, phone approval) | `APPROVE ON PHONE` | a software HOLD to robot-gate at once; in full auto the gate also ends the lease | an approve gesture is only an observation sent to the phone (`observed`, never `allow`); the move or full auto is approved with Face ID on the phone |
| Duck (`--duck`) | `dbl tap=go`, `swipe dn=no`, `swipe up=STOP` | `robot.stop` and nothing else | `STOP SENT`, then `STOPPED` only if a walking duck reads back still; otherwise `STOP NOT CONFIRMED` / `pick the duck up`. During a skill: `STOP SENT` / `skill may finish` / `pick the duck up` (never `STOPPED`) |

The duck's Stop sends `robot.stop` and the duck stays standing; the arm's
HOLD is a latch only the operator releases; neither is an E-stop (0 PL/SIL).

Neither one cuts power. agent-host never sends the duck's power-off or
shutdown verbs, and never releases a HOLD. For a real duck, keep a hand
ready to pick the duck up. For a real arm, keep the hardwired E-stop within
reach.
