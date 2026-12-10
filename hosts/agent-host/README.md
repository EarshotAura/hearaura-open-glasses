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

It binds `127.0.0.1:8773` and nothing else. There is no host or port flag,
and `make_server()` refuses every other address.

## API

All bodies are JSON. POSTs need `Content-Type: application/json` (else 415).
Any request with an `Origin` or `Sec-Fetch-Site` header gets 403: there are
no browser clients. Errors are `{"error": "...", "code": "..."}`.

- `POST /prompt` queues one approval prompt and holds the request open until
  it is answered, expires or is cancelled. Fields: `source`
  (`claude-pager` or `robot`), `session_id`, `agent_label` (at most 12
  characters, and the title must show it), `title`, `lines` (1 to 3 lines of
  at most 21 characters; too long is a 422, never a cut), `answers`
  (`approve_deny` or `deny_only`), `ttl_s` (15, 30, 60 or 120), `robot`, and
  `plan_hash` for robot prompts. The reply has `decision` (`allow`, `deny`
  or `no_decision`), `reason`, `shown`, `prompt_id`, `nonce`, `queued_ms`,
  `shown_ms` and `gesture`.
- `POST /notify` draws a display-only card (slot 3 by default, 5 for robot;
  slot 4 is reserved for prompts) or alert. Never blocks, never decides.
- `GET /state` reports the link, About kinds, prompt mode, sensor freshness
  and rate, queue depth, the visible prompt and the robot session flags.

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
  `[8,0,0x80,0x02]` (if the glasses list kind 8) and clears card slot 4.
- **Prompt mode** follows About: kind 8 when listed, else Card slot 4 (slot 5
  for robot prompts), else one Note line.

## Robot session and HOLD

robot.py (W6) uses `set_robot_state()` (`idle`, `precheck`, `dry_run`,
`card_shown`, `executing`, `result`) and passes a `hold_sink`. This module
makes no robot-gate calls itself.

- A robot session is a visible robot prompt or the states `card_shown`
  through `result`. A move is in flight only in `executing`.
- A HOLD gesture (double shake, or `HOLD 0 <seq> long|triple`) is armed only
  in a robot session and is sent to the hold sink only while a move is in
  flight. Otherwise the card reads `NO MOVE IN FLIGHT` and nothing is sent.
  Outside a robot session nothing is drawn at all. Gestures made before the
  session started never count.
- Link loss or stale sensors during a move in flight send one HOLD request.
  With no move in flight they send none.
- The HOLD request goes out first. Then the Alert `HOLD SENT`, and
  `HOLD CONFIRMED` only when the reply has `hold_latched: true`, with a
  slot 5 card that says `software hold, not an E-stop`.
- Every robot card and notice must show `SIM`.

HOLD is a software request with no PL or SIL credit. It is not an emergency
stop and never replaces the hardwired one.

## Tests

`tests/test_agent_host.py` (stdlib `unittest`, run by `sh tests/run_all.sh`)
covers the 127.0.0.1:8773 bind, two concurrent long-polls served in order,
nods with no prompt or before 1 s, a nod with no second input, stale
sensors, TTL and old prompt ids, shakes outside a robot session, link loss
with and without a move in flight, and the HTTP refusals. The hold sink is a
stub; no test reaches a gate, the bridge or BLE hardware.
