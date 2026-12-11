# agent-host (draft 0.6, simulator only)

`agent_host.py` sits between agents and the glasses. Agents ask it to show a
prompt or a notice; it draws them through the bridge and turns the wearer's
head gestures and taps into an answer. Python 3 standard library only.

```bash
python3 hosts/sim/bridge.py --sim            # prints http://127.0.0.1:8765/#t=<token>
python3 hosts/agent-host/agent_host.py       # binds 127.0.0.1:8773
```

Open the bridge URL with the token so the simulator posts head pose and
taps. agent-host reads them from `GET <bridge>/input` and draws frames with
`POST <bridge>/frame`. `--bridge` must be an `http://` loopback URL.

Every prompt it shows and every way one ends (approved or denied on the
glasses, timed out, answered at the terminal, link lost) is logged as one
`INFO` line, and the last 10 are in `GET /state` as `recent_decisions`.
`--decision-log FILE` also appends one JSON line per finished prompt:
reason, gesture, seconds on screen, source and the card's first line.

Glasses whose About says `"motion": false` (the Even Realities G2 through
[`../even-g2/`](../even-g2/README.md)) stay live on a bridge `heartbeat`
event instead of `sensors`; `/state` shows `liveness: heartbeat`. They
approve with `APPROVE ... double` and send HOLD as `HOLD 0 <seq> swipe`.

It binds `127.0.0.1:8773` and nothing else. There is no host or port flag,
and `make_server()` refuses every other address.

## API

All bodies are JSON. POSTs need `Content-Type: application/json` (else 415).
Any request with an `Origin` or `Sec-Fetch-Site` header gets 403: there are
no browser clients. Errors are `{"error": "...", "code": "..."}`.

- `POST /prompt` queues one approval prompt and holds the request open until
  it is answered, expires or is cancelled. Fields: `source`
  (`claude-pager`, `robot`, `robot-phone`, or `duck` with `--duck`), `session_id`,
  `agent_label` (at most 12 characters, and the title must show it), `title`,
  `lines` (1 to 3 lines of at most 21 characters; too long is a 422, never a
  cut), `answers` (`approve_deny` or `deny_only`), `ttl_s` (15, 30, 60 or
  120), `robot`, and `plan_hash` for robot and duck prompts. A `robot-phone`
  prompt also needs `phone_intent` (`approve` or `request_full_auto`, with
  `lease_minutes` 1 to 240) and may carry `pending_auth_message_id`. The reply
  has `decision` (`allow`, `deny`, `no_decision`, or `observed` for a
  `robot-phone` prompt, which is never `allow`), `reason`, `shown`,
  `prompt_id`, `nonce`, `queued_ms`,
  `shown_ms` and `gesture`.
- `POST /notify` draws a display-only card (slot 3 by default, 5 for robot, 6 for duck,
  7 for full auto; slot 4 is reserved for prompts) or alert. Never blocks, never decides. A
  card may set `glance: true` (shown on head-up or when captions are idle).
  An alert may set `code`, the kind 5 alert code 0 to 8 (docs/PROTOCOL.md),
  and is drawn at once even over a prompt, because an alert is an overlay.
- `GET /state` reports the link, About kinds, prompt mode, sensor freshness
  and rate, queue depth, the visible prompt, the robot session flags,
  `live_hold`, the last `full_auto` state and `phone_signals_next`.
- `GET /phone/signals?after=<seq>` lists the glasses observations queued
  for the phone (see "Phone approval" below) with `seq` above `after`, and
  `next`. Loopback only, like everything here.
- `POST /robot/full-auto` (only with `--robot`) shows the full-auto request
  card. Body `{"lease_minutes": 1..240}`, default 60.

The full shapes are in the W0 interface note that the plan points to.

## Rules

- **Not live means no decision.** When the link is down or sensors are stale,
  `/prompt` answers at once with `no_decision` / `not_live`, so the Claude
  Code pager hook falls through to the terminal. A prompt that is queued but
  never drawn also ends as `no_decision`.
- **Once drawn, anything but an approval denies:** TTL, stale sensors (no
  sample for `max(1 s, 3 intervals)`), link loss, client disconnect, a host
  error.
- **FIFO.** Only the head of the queue is drawn. Row 4 belongs to the host:
  `TERMINAL ALSO LIVE` for the pager, `SIM no hardware` for robot prompts,
  or `TERMINAL LIVE n more` / `SIM no hw n more` when others wait. At most
  16 prompts may wait.
- **Approval** needs a nod plus a second input (an `APPROVE <id> <seq> tap`,
  or a second nod) within 2 s, starting at least 1 s after the prompt
  appeared. Nods come from the Sensors stream or from `APPROVE ... nod`
  events. The rules are `hosts/python/gestures.py`.
- **Answers apply to the visible prompt only.** An event for any other
  prompt id is dropped as a nonce mismatch and the visible prompt stays up.
  Prompt ids are not reused within TTL + 30 s. Repeated `seq` values within
  5 s are ignored.
- **Reconnect:** the id counter and `seq` dedupe reset, and the host sends
  `[8,0,0x80,0x02]` (if the glasses list kind 8) and clears card slots 4
  and 5.
- **Prompt mode** follows About: kind 8 when listed, else Card slot 4 (slot 5
  for robot prompts), else one Note line. Answers count only while the
  prompt is drawn: the Card gets the shortest Card TTL that covers the
  prompt (15 s or 60 s), and a Card prompt ends at 60 s at most, a Note
  prompt at 20 s. While a robot prompt holds card slot 5, other slot 5
  notices (a HOLD with no move in flight, a HOLD result) go out as an Alert
  and the card waits until the prompt ends.
- **Nod+nod** uses two nods from the same source (two Sensors nods, or two
  `APPROVE ... nod` events), since glasses may report one nod both ways.

## Robot session and HOLD

`agent_host.py` makes no robot-gate calls itself. `robot.py` (W6) is the
plugin that does, loaded only with `--robot`:

```bash
python3 hosts/agent-host/agent_host.py --robot   # gate http://127.0.0.1:8785
```

SIM moves at L0 run from a glasses approval. Anything else is approved on
the phone (see "Phone approval" below).

It uses `set_robot_state()` (`idle`, `precheck`, `dry_run`, `card_shown`,
`executing`, `result`), records each pre-check with `set_gate()` and is the
`hold_sink`.

- A robot session is a visible robot prompt or the states `card_shown`
  through `result`. A move is in flight only in `executing`.
- A HOLD gesture (double shake, or `HOLD 0 <seq> long|triple`) is armed only
  in a robot session and is sent to the hold sink while a move is in
  flight, while a `robot-phone` card is up or being answered on the phone,
  and the whole time full auto is on (`live_hold` in `/state`). Otherwise
  the card reads `NO MOVE IN FLIGHT` and nothing is sent.
  Outside a robot session nothing is drawn at all. Gestures made before the
  session started never count.
- Link loss or stale sensors during a move in flight send one HOLD request.
  With no move in flight they send none.
- The HOLD request goes out first. Then the Alert `HOLD SENT`, and
  `HOLD CONFIRMED` only when the reply has `hold_latched: true`, with a
  slot 5 card that says `software hold, not an E-stop`.
- Every `robot` card and notice must show `SIM`. Every `robot-phone` card
  and notice shows `LIVE`, `PHONE`, `FULL AUTO` or `HOLD`, and a HOLD card
  on a live gate reads `HOLD (LIVE GATE)`, never `SIM HOLD`.

HOLD is a software request with no PL or SIL credit. It is not an emergency
stop and never replaces the hardwired one.

### robot.py: SIM approve and HOLD

`POST /robot/plan` (only with `--robot`; 404 otherwise) takes a robot-gate
`IntentPlan` (`goal`, `steps[]` with `name`, `tool`, `target_xyz_m`,
`force_n`, `velocity_mps`, `postcondition`, `max_retries`) and holds the
request open until the proposal ends. A field outside that schema is a 422
and nothing is sent. A second proposal while one runs is a 409.

1. **Pre-check (GET only).** `GET /v1/health` and `GET /v1/bob/status`. The
   flow stops with an Alert and no POST unless the gate reports `ok`, mode
   `sim`, `estop_latched` false, `watchdog.is_hardware_estop` false, trust
   level 0 (`L0_OBSERVE`), `hardware_eligible` false, `hold_latched` false,
   `is_hardware_estop` false and no `last_move.executed_on_hardware`. A
   `live` or `hardware_estop_present` field that is ever present and not
   false also stops it. If the glasses are not live it stops before any
   gate call: nobody could answer the card.
2. **Dry-run.** `POST /v1/plan/dry-run`. The body bytes are built once from
   the schema fields and kept.
3. **Card.** `SIM MOVE? <hash8>`, `ok:<approved> m:<min_cbf_margin_m>`, the
   first failure or `steps <checked_steps>`, `SIM no hardware`. A plan the
   gate did not approve gets a deny-only card (15 s) and is never executed.
4. **Execute.** Only after an approval inside the TTL, and only if a second
   pre-check still passes: `POST /v1/plan/execute` with the same bytes. The
   gate recomputes the plan hash and refuses a plan it did not approve; the
   plugin also checks that the reply names the approved hash. An edit to the
   caller's plan after the dry-run is never sent.
5. **Result.** `GET /v1/health` again; the result card shows the steps done
   and the gate's message. If the gate no longer says `sim`, an Alert says
   so. The execute reply has no mode of its own.

The client has an allowlist of eight routes (`GET /v1/health`,
`GET /v1/bob/status`, `POST /v1/plan/dry-run`, `POST /v1/plan/execute`,
`POST /v1/hold`, and for the phone flow the read-only `GET /v1/pending`,
`GET /v1/autonomy/full-auto` and `GET /v1/audit/receipts` with one fixed
query) and refuses any other before it opens a socket. Only the SIM flow
calls execute, after a second SIM-at-L0 check; a test walks the source to
keep it that way. It sends
no auth or token header. A 401 stops the flow; it never looks for a token.
It never arms, promotes or releases, and never clears a HOLD.

The gate's clear token sits in `$XDG_RUNTIME_DIR`, where any process of the
same user can read it. That this host never releases a HOLD rests on code
discipline, checked by a grep test, not on a permission boundary. Running
agent-host as a separate user would make it a boundary (decision E5).

The approved-plan map in robot-gate 0.7.3 never expires and is not
one-shot, so the plugin dry-runs right before the card and executes only
inside that prompt's TTL.

### Phone approval: APPROVE is an observation

Any gate that is not SIM at L0 (armed, live, or promoted past L0) is a
phone flow. A real move, arming, promotion and full auto are decided on the
phone: the person holds the card, Face ID unlocks the approver key, and the
phone signs an RCAN AUTHORIZE (type 45) that robot-gate verifies itself. The
glasses hold no key and are never a factor.

1. **Pre-check (GET only).** Stops only on a gate that is not `ok` or has a
   HOLD or E-stop latch.
2. **Dry-run.** `POST /v1/plan/dry-run`. Nothing moves. A gate with
   AUTHORIZE support returns a cell-key-signed PENDING_AUTH (type 10);
   without one the glasses show `PHONE APPROVAL N/A` and stop.
3. **Card.** The fields of the phone's approval card, in 21-character rows:
   `LIVE MOVE? <hash8>` (or `SIM MOVE?` on a sim gate above L0), then
   verdict, clearance and caps (`ALLOW 42mm 30/50%`), then the goal and the
   model that chose it (`tap_block by gemma`), then `APPROVE ON PHONE`. TTL
   30 s, the PENDING_AUTH lifetime. `/robot/plan` returns the full field
   set as `card` (`verdict`, `clearance_mm`, `speed_cap_pct`,
   `torque_cap_pct`, `action`, `plan_hash`, `model_id`, `expires_at_ms`,
   `pending_auth_message_id`, `gate_mode`).
4. **Approve gesture** (double tap on the G2; every input is in
   [../GESTURES.md](../GESTURES.md)). The card ends as `observed` (never
   `allow`) and one unsigned signal goes to `GET /phone/signals`. It only
   brings the phone's own card forward. A deny (swipe down on the G2) sends a
   `deny` signal; the phone may sign a REJECT, or the item expires at the
   gate.
5. **The phone's answer.** The plugin reads `GET /v1/audit/receipts`
   (`event_prefix=hitl.`) and `GET /v1/pending` until the item is answered,
   replaced or expired, and writes a `phone_outcome` line to the decision
   log with the AUTHORIZE `message_id` (`authorize_message_id`) when the gate
   logged one. It never posts `/v1/plan/execute` for this flow and never
   sends anything that approves.

The signal reuses robot-md-pendant's `PENDANT_APPROVAL_SIGNAL` shape
(`docs/gateway-integration-spec.md`):

```json
{"type": "PENDANT_APPROVAL_SIGNAL", "schema_version": "1.0",
 "pendant_id": "glasses-ble", "timestamp_ms": 1765400000000,
 "approves_msg_id": "<PENDING_AUTH message_id, or null>",
 "operator_intent": "approve", "sig": null,
 "seq": 1, "plan_hash": "<64 hex>", "lease_minutes": null, "prompt_id": 3,
 "observation_only": true}
```

`sig: null`, the `deny` and `request_full_auto` intents, and `seq`,
`plan_hash`, `lease_minutes`, `prompt_id` and `observation_only` are not in
the pendant draft. They are an RRF proposal (an unsigned observation from a
device that holds no key), not a HearAura-only format.

### Full auto from the glasses

Full auto is robot-gate's `L3_AUTONOMOUS_FROZEN` on its existing autonomy
lease (`graft.autonomy_lease/0.1`). The phone unlocks it with a fresh Face
ID AUTHORIZE for one lease (cell, ROBOT.md and envelope digests, the frozen
skills, at most 240 minutes) and keeps it alive with its signed heartbeat.

- `POST /robot/full-auto` reads `GET /v1/autonomy/full-auto`. If the gate
  does not offer it (its Trust Ladder evidence, frozen skill, armed motors,
  E-stop attestation or watchdog are missing) the glasses show `FULL AUTO
  NOT OFFERED` and the first reason. Otherwise they show `FULL AUTO? <n>
  min`; an approve gesture sends a `request_full_auto` signal and the
  glasses show `FULL AUTO: CONFIRM / Face ID on the phone`. Nothing is
  posted to the gate: the phone makes the request and signs it.
- With `--robot`, a watcher reads `GET /v1/autonomy/full-auto` once a
  second and draws card slot 7: `FULL AUTO ON`, time left, the phone
  heartbeat age against its window (`phone 3s/30s`), `HOLD ends it`. The
  card has a 6 s TTL, so it disappears if the watcher stops. When full auto
  ends it shows `FULL AUTO OFF` and why, and that re-entry needs Face ID on
  the phone. Each start and end is a `full_auto` line in the decision log,
  with the AUTHORIZE `message_id` that issued the lease.
- While full auto is on, every glasses HOLD (swipe up on the G2) goes to
  `POST /v1/hold`, and the gate ends the lease on any HOLD. A glasses link
  loss does not end it: the phone is the dead-man.

Full auto, every HOLD and every check here carry 0 PL/SIL. None of it is an
emergency stop; the hardwired ISO 13850 E-stop stays within reach.

## Duck (duck.py)

`duck.py` is a second plugin, for a Microduck. It is loaded only with
`--duck`, never together with `--robot` (there is one hold sink). The duck
has no gate, so its cards say `no gate`, and this host does the checks a
gate would: a fixed verb list, a hash of the exact bytes, and the wearer's
approval.

```bash
python3 hosts/agent-host/agent_host.py --duck                 # practice duck (the default)
python3 hosts/agent-host/agent_host.py --duck --duck-practice $DUCKBATCH/wander
python3 hosts/agent-host/agent_host.py --duck --duck-mock $MOCK_SOCKET
python3 hosts/agent-host/agent_host.py --duck --duck-lane \
    --duck-lane-lib $DUCKBATCH/wander --duck-token-file $TOKEN_FILE --duck-peer $PEER_ID
```

**Targets.** Practice is the default. With no path it runs `fake_duck.py`
from this folder, a small in-process duck with the 500 ms deadman and an
ordered log of every call. With `--duck-practice PATH` it loads duckbatch's
wander practice duck (`practice.py`, or its folder) instead. `--duck-mock`
talks to duck-studio's `bridge/mock-robotd.py` on its Unix socket. Both
show `PRACTICE` on every card. The lane is a real duck and shows `REAL`. It
needs `--duck-lane`, duckbatch's `lane_api.py` with `--duck-lane-lib`, the
operator's own token file with `--duck-token-file`, and which duck with
`--duck-peer` (its id as the rendezvous lists it). agent-host checks
that the token path is a file and passes the path to the lane library. It
never reads the token, and nothing in this repo creates one. Without a
token file the lane refuses to start. Use a token for this host only, never
the duck's own or the phone app's: a rate limit on a token blocks
everything that token does, including a stop. Walking on the lane is
refused unless the operator also passes `--duck-allow-walk`; the practice
and mock ducks always allow the capped walk below.

The lane library is loaded from duckbatch rather than copied here. It owns
the rendezvous wire, the send queue that lets a stop go first, the 429
handling and the token. A second copy in this repo would drift from the
one that is tested against the lane.

**Verbs.** `robot.skills`, `robot.do`, `robot.look`, `robot.move`,
`robot.stop`, `robot.health`, `robot.subscribe` and `robot.mode`. Any other
verb is refused before any I/O. A grep test checks that `duck.py` never
names the verbs that cut power, change the walking model or skills, or
reach the account, the map or the duck's own system.

**Tier on every card.** Every duck card and prompt has a row that starts
with `PRACTICE` or `REAL`. agent-host refuses a duck card without one,
refuses a card whose tier is not the attached duck's, and refuses any
`duck` card when it runs without `--duck`. Duck cards use slot 6. Bob's
robot cards keep their SIM rule in slot 5.

**Stop.** During a duck action, a HOLD gesture (swipe up on the G2, double
shake, long press or triple tap) sends `robot.stop` and nothing else. The
duck stops walking and stays standing. Every stop goes through one path: no
`robot.move` can be sent after it, and on the lane it goes out ahead of
anything queued. The card shows `STOP SENT` / `not confirmed yet` at once.
agent-host then reads the duck back: if a `robot.state` frame newer than the
stop shows the duck still within 1 s, the card says `STOPPED`. Otherwise it
says `STOP NOT CONFIRMED` / `pick the duck up`. If the lane answered 429 at
any point, the card says `LANE BLOCKED` / `pick the duck up` and never
claims a stop. On the mock duck no frame comes back, so a stop there is
never shown as confirmed. Glasses that go quiet (head pose or G2
heartbeats stale) or a dropped link during a walk send the same stop. This
stop is a software command with no PL or SIL credit. It is not an emergency
stop.

**One skill: `POST /duck/plan`** (only with `--duck`; 404 otherwise). The
body is `{"skill": NAME}` and nothing else. agent-host reads `robot.skills`
and refuses a name the duck does not list before any card is drawn. It
freezes the bytes `robot.do` will carry and hashes them (sha256). The card,
in slot 6:

```
DUCK: nod
PRACTICE  no gate
dbl tap=go
swipe dn=no
```

Approval counts only after the card has been up for 1 s (a G2 double tap,
or a nod plus a tap). Approval sends exactly one `robot.do`, after checking
the frozen bytes against the hash. The card then shows `SENT`, then
`PLAYING` / `swipe up=STOP`, then `DONE` (or `NOT DONE` with the duck's
reason). robot.do answers as soon as the duck accepts the skill, and the
skill keeps playing after that. So the action stays in flight for the
skill's own length (`duration` plus `unwind_s` from `robot.skills`, plus
0.5 s; 6 s for a built-in such as `ground_pick` or `sit_toggle`). A swipe up
or a sound in that time sends `robot.stop`, and the card ends at
`STOP SENT` / `skill may finish` / `pick the duck up`. It never says
`STOPPED` for a skill: the stop zeroes the walking command, and a skill may
play to its end. A name the duck does not list is refused before any card,
and the answer lists the duck's own skills. A deny, a timeout, link loss or
anything else shows `DENIED, nothing sent`. The decision log gets one line
for the prompt and one for the outcome, each with `target` (`practice`,
`mock` or `real`) and `reason`.

**A short walk: `POST /duck/plan` with
`{"walk": {"distance_m": D, "speed_mps": S}}`.** Straight ahead only, at
most 0.10 m/s, 3 s and 0.3 m (constants in `duck.py`, under both robot-gate
envelopes). A plan over any cap is refused (422) before any card. The card
is `DUCK: walk 0.30m 3.0s` / `PRACTICE  no gate` / `dbl tap=go` /
`swipe dn=no`. After approval agent-host sends `robot.move` at 4 Hz for the
planned time, then `robot.stop`, and reads the duck back. While it walks
the card says `WALKING 1.2s` / `swipe up=STOP`. A walk also ends early, with
a stop, when the duck reports it fell, was lifted or went limp
(`WALK ENDED: lifted`). If agent-host dies mid-walk, the moves stop
arriving and the duck's own 500 ms deadman zeroes the walk.

**Sounds.** A sound event from the glasses (Events kind 1) goes to
`duck_sound.py` and nowhere else: it never answers or creates a prompt and
never counts as a gesture. The labels it knows are `doorbell` (alert code
3), `alarm` and `smoke_alarm` (1), `siren` (2), `knock` (4), `dog` (7) and
`loud_room` (8); any other label is ignored and logged. During a duck action
it sends the stop first, then a kind 5 alert, then `STOP SENT: doorbell` in
slot 6, and the read-back ends at `STOPPED: doorbell` / `resume: new card` /
`needs dbl tap`. The walk's reply has a `resume` plan for what was left; it
is a new card and needs a new double tap. With the duck idle, a sound is an
alert plus `HEARD: doorbell` / `nothing sent to duck` /
`sound never moves it`. The handler is given the stop path, the HUD and a
yes/no "is the duck busy" check, and nothing that can move the duck. The
labels come from the glasses or a test; there is no microphone classifier
here.

**Glance card.** Slot 6, glance only, 15 s TTL, redrawn every 10 s or on a
change, and held back while a duck card is up or a result is being read:

```
DUCK: standing
PRACTICE  bat 64%
lane ok  age 0.4s
stop: reachable
```

`robot.health` is read at most every 30 s (the lane's budget is small); the
rest comes from the duck's `robot.state` frames. `DUCK FELL` and
`DUCK LIFTED` are critical alerts (kind 5, code 0) when that starts. A frame
older than 3 s shows `DUCK: STALE` / `stop: cannot confirm`. A lost lane or a
429 shows `LANE LOST: no stop` / `pick the duck up` with every old value
blanked. The battery shows a percentage only: no low-battery wording until
there is one agreed floor. `--duck-no-status` turns the card off.

`propose_motion.py --duck --skill nod` sends the same plan from the command
line (`nod` is a practice-duck name; a real duck lists its own); `--duck --cell-status` shows which duck agent-host drives. Its duck
tools are `duck.do_skill`, `duck.state` and `status.report`, kept apart from
the arm's tools.

### Practice first, then a real duck

Start with the practice duck. It needs nothing but this repo:

```bash
python3 hosts/up.py sim --duck          # simulator as the glasses, practice duck
python3 hosts/agent-host/propose_motion.py --duck --skill nod
```

`up.py --duck` only ever starts the practice duck. A real duck takes the
lane flags above, typed by the operator, and the operator's own token file.
Nothing in this repo reads, creates or copies that token, and no agent
should either. Run every step below on the practice duck first; a real duck
comes only when all of them pass there.

The gestures for every input are in [../GESTURES.md](../GESTURES.md).

### Real-duck session (operator only)

Only after the practice run passes, and only with a token for this host
(never the duck's own or the phone app's). The stop here is a software
command with no PL or SIL credit. The physical step is to pick the duck up.

Setup

1. A clear 2 m floor area: carpet, no stairs, no table edges. The duck never
   goes on a table.
2. Practise picking the duck up once while it is idle. Stay within arm's
   reach, kneeling, for the whole session.
3. Keep the phone app open with its Stop visible, but do not drive from it.
   It uses a different token, and only this host drives the duck.
4. Glasses on. Start agent-host with `--duck --duck-lane --duck-lane-lib
   PATH --duck-token-file PATH --duck-peer ID` and without
   `--duck-allow-walk`. Keep the HUD simulator or `curl /state` on a
   laptop as a second screen.

A. Read only

5. The glance card shows `DUCK: standing` with `REAL` on row 2. Its battery
   should roughly match the phone app's.
6. Lift the duck gently. `DUCK LIFTED` should show within about 2 s. Set it
   down; the card goes back to `standing`.
7. Turn this host's network off for 10 s. The card must say
   `LANE LOST: no stop` with no old values, then recover.

B. One skill

`nod` is a practice-duck name only. A stock duck lists other skills (such
as `kick_left`, `kick_right`, `ground_pick`, `sit_toggle`), and a name it
does not list is refused before any card.

8. Propose a name the duck does not list, for example
   `propose_motion.py --duck --skill moonwalk`. It is refused before any
   card, and the answer prints `This duck's skills: ...`. Pick one short
   skill from that list for steps 9 and 10.
9. Propose that skill, then swipe down. The card says `DENIED, nothing sent`
   and the duck does not move.
10. Propose it again, wait at least 1 s, double tap. The duck plays the
    skill; the card goes `SENT`, then `PLAYING`, then `DONE`. If you swipe
    up while it plays, the card reads `STOP SENT` / `skill may finish`:
    the skill may play to its end, so pick the duck up if it should not.

C. Sounds

11. With the duck idle, send a `doorbell` label (Events kind 1). The G2 sends
    no sound events, so do this step with the simulator bridge as the
    glasses. You see the alert and `HEARD: doorbell`, and the duck does not
    move for 10 s.

D. Walking

Restart with `--duck-allow-walk`. Use a 0.3 m strip only.

12. Approve a 0.3 m walk at 0.10 m/s and let it finish. The card reads
    `STOPPED`.
13. Approve again and swipe up at about 1 s. The duck stops and stays
    standing; the card reads `STOP SENT`, then `STOPPED`. If it reads
    `STOP NOT CONFIRMED`, pick the duck up.
14. Approve again and send `doorbell` mid-walk (simulator bridge). The duck
    stops and the card reads `STOPPED: doorbell`. Nothing moves until a new
    card gets a new double tap.
15. Approve again and turn the glasses off mid-walk. agent-host sends the
    stop about 1 to 1.25 s after the glasses go quiet (the 1 s stale limit
    plus one walk tick). Expect the duck to stand still within about 1.5 s.
    If it does not, pick it up.

Finish

16. Stop agent-host. Read the decision log: one line per step, each with
    the right `target` and `reason`.
17. Write down every lag and every card with the wrong text.

Abort rule: at any surprise, pick the duck up. Never use `robot.relax` or
a shutdown: the duck collapses. This host never sends either.

## End-to-end demo (W7)

`demo.sh` runs the whole draft 0.6 path on this machine, with no browser and
no glasses:

```bash
sh hosts/agent-host/demo.sh --out e2e-run.txt
```

It starts `hosts/sim/bridge.py --sim` on a free port, a scripted wearer that
posts head pose at 25 Hz and pager events to the bridge's `POST /input` (as
the simulator page does), a recorder on the bridge's `GET /events`, and
`agent_host.py --robot` on 127.0.0.1:8773. The Claude Code side is the real
hook scripts in `hosts/claude-pager/`, fed the JSON a hook event carries. No
Claude session runs, and no command named in a hook event is executed.
`tests/live_claude_pager.py` is the separate, by-hand check with a real
`claude -p`.

| Step | What happens | Expected |
|---|---|---|
| 0 | `GET /v1/health` and `GET /v1/bob/status` on the real gate | mode sim, L0_OBSERVE, not hardware eligible, nothing latched. If this fails nothing else starts |
| 1 | short Bash PermissionRequest, wearer nods then taps | hook prints the exact allow |
| 2 | short Bash PermissionRequest, wearer sends DENY | hook prints deny, "Denied on the glasses." |
| 3 | 55-character Bash PermissionRequest | SEE SCREEN card, hook prints nothing, terminal decides |
| 4 | `curl ... :8785/v1/arm` | PreToolUse guard and PermissionRequest pager both deny; nothing drawn |
| 5 | a real failing `python3 -m unittest` run, then PostToolUseFailure | TEST FAIL alert with `Exit code 1` |
| 6 | SIM move on the real gate: dry-run, card, nod and tap, `plan/execute` | approved, executed, mode sim after, `last_move.executed_on_hardware` false, gate still L0 |
| 7 | double shake while a move is in flight | HOLD SENT, HOLD CONFIRMED, the held move refused. **Stub gate** |

Then node decodes every recorded frame with `hosts/sim/protocol.js`
(`demo_frames.mjs`) and runs `check_sim.mjs`. The script exits 0 only when
all three parts pass.

**How the real gate is protected.** agent-host's `--gate` never points at
robot-gate directly. It points at `GateRelay` (`demo_gates.py`), which
forwards only health, bob/status, plan/dry-run and plan/execute, drops every
auth and token header, and refuses `POST /v1/hold` with 403 unless it was
built for the HOLD step. So even a dropped simulated link during the step 6
move cannot latch a HOLD on the real gate. The demo also fails if the relay
saw any refused request. `tests/test_demo_gates.py` covers the relay.

**HOLD.** Step 7 uses `StubGate` by default. The relay holds the execute for
6 s so the move is in flight while the wearer shakes; robot-gate's own
`plan/execute` returns in milliseconds.

```bash
sh hosts/agent-host/demo.sh --with-real-hold   # gate operator only
```

sends the step 7 HOLD to the real gate instead. It asks you to type `HOLD`
first. The gate then stays latched and refuses every move until the gate operator
releases it at the commission tier; the script prints that and never
releases a HOLD itself.

What the run does and does not show:

- `plan/execute` on robot-gate 0.7.3 is a bounds check plus an audit record
  per step. It moves nothing, not even the sim pose, so `last_move` does not
  change. The execute reply has no `mode` or `executed_on_hardware`; the demo
  reads both from GETs made right after the call.
- The gate keeps every approved plan hash in memory until it restarts, so
  the demo plan stays executable by any loopback caller until then.
- The real gate in step 6 is in mode sim. Its audit log gains the dry-run
  and execute records.
- Hook output was checked as Claude Code would read it, not inside an
  interactive session. Whether the terminal dialog races a running hook is
  still unverified; every card says `TERMINAL ALSO LIVE`.
- The visual check of the simulator is the operator's, in a desktop browser over
  `ssh -L`. Headless Chromium on the Pi hangs on network fetches.

HOLD is a software request with no PL or SIL credit. It is not an emergency
stop and never replaces the hardwired one.

## Tests

`tests/test_agent_host.py` (stdlib `unittest`, run by `sh tests/run_all.sh`)
covers the 127.0.0.1:8773 bind, two concurrent long-polls served in order,
nods with no prompt or before 1 s, a nod with no second input, stale
sensors, TTL and old prompt ids, shakes outside a robot session, link loss
with and without a move in flight, and the HTTP refusals. The hold sink is a
stub; no test reaches a gate, the bridge or BLE hardware.

`tests/test_robot.py` runs robot.py against a stub gate on a free loopback
port, never the real one. It covers: every pre-check field stopping the flow
before any POST; the exact call order of an approved move with identical
dry-run and execute bodies; a wearer DENY, a TTL and a gate dry-run DENY
moving nothing; a plan edited after approval never being sent; a hash
mismatch; HOLD going out before its alert, confirmed only on
`hold_latched: true`; no HOLD with only the card up; a refused route list
and plan-field list; and grep tests that the source never reads the clear
token, never names a forbidden route or flag, and never reads the
environment or a file. Each test also checks that the stub saw only
allowlisted routes, no auth or token header and no field outside the plan
schema.

`tests/test_duck.py` covers duck.py's core: the verb list refused before any
I/O on every target, the grep for dangerous verbs (and a check that it can
fail), the fake duck's deadman and ordered log, loading a practice duck from
a path, the mock over a fake Unix socket, the lane over a fake loopback
rendezvous (no token file means no start, a 429 blocks what follows, the
stop skips the queue), the tier rule, slot 6, and a HOLD that sends exactly
`robot.stop`. `tests/test_duck_skill.py` covers one skill: one `robot.do`
after approval (also end to end through the fake G2 gateway), nothing sent
on deny, timeout, a single tap or an approval inside the first second, an
unknown skill refused before the card, a changed byte failing the hash
check, and every card line at 21 characters or fewer.
`tests/test_duck_walk.py` covers the walk: ticks at 4 Hz then a stop, a
swipe up at 1.0 s making `robot.stop` the next call with no move after it,
`STOPPED` only with a fresh still frame, a 429 showing `LANE BLOCKED`, a
fall, lift or limp ending the walk, a dropped G2 heartbeat or link sending
a stop, the deadman zeroing the walk when the host process is killed, and
plans over the caps refused before the card. `tests/test_duck_sound.py`
covers sounds: stop, alert, card in that order mid-walk; alert and card
with no duck call when idle; junk labels ignored; resuming needs a new
double tap; a seeded property test over 1000 labels (Hypothesis too, if
installed) that no motion verb ever comes from the handler; and a grep that
the handler names nothing that moves. `tests/test_duck_status.py` covers
the glance card text for each scripted event, STALE, the blanking on lane
loss, the 30 s health poll on a fake clock, 21-character rows, and no
"safe" anywhere on it. None of them needs duckbatch or duck-studio.

`tests/test_demo_gates.py` runs the demo relay against a stub gate: HOLD and
admin routes refused and never forwarded without `allow_hold`, plan routes
forwarded, auth and token headers dropped, and a HOLD sent before a held
execute so the stub refuses that execute.
