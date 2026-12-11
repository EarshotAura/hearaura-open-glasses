# Hosts

A host is whatever drives the glasses over the link in
[`../docs/PROTOCOL.md`](../docs/PROTOCOL.md). The link is not tied to one
app, one phone or one kind of intelligence.

| Host | Runs on | What it sends | State |
|---|---|---|---|
| [HearAura](https://hearaura.app) | iPhone | Live captions from speech, with speaker numbers and sides | In TestFlight builds after 1.4.1 |
| [`python/send.py`](python/send.py) | A laptop or small computer (Linux, macOS, Windows) | Captions, notes, alerts, cards and speaker radar frames (BLE, simulator bridge or dry-run) | Ready for Protocol v1.1 (BLE not yet tested on hardware) |
| [`sim/index.html`](sim/index.html) | Any modern web browser (no install or build step) | Interactive virtual glasses workbench with 3 hardware views, sensor deck and live frame composer | Ready |
| [`sim/bridge.py`](sim/bridge.py) | Any computer with Python 3 (stdlib only) | Local HTTP/SSE bridge from scripts or `curl` to the browser simulator (and optional `--ble` glasses) | Ready |
| [`agent-host/agent_host.py`](agent-host/agent_host.py) | Any computer with Python 3 (stdlib only) | Approval prompts and notices for agents on 127.0.0.1:8773, answered by head gestures and taps from the bridge's `/input`. With `--robot`, `robot.py` shows SIM robot-gate dry-runs for approval and sends a software HOLD (no PL or SIL credit, not an E-stop) | Draft 0.6, simulator only |
| [`claude-pager/`](claude-pager/README.md) | Any computer with Claude Code and Python 3 (stdlib only) | Claude Code hooks: short Bash permission requests on the glasses through agent-host, a gate-admin guard, and status notices. See [INSTALL.md](claude-pager/INSTALL.md) | Draft 0.6, simulator only |
| [`up.py`](GETTING-STARTED.md) | This machine, Python 3 (stdlib only) | One command to start, check and stop the glasses agent stack (`sim` or `g2`), with `propose_motion.py` and `/glasses-operate`, `/glasses-preflight`, `/glasses-diagnose` (Claude Code and Gemini CLI, matching the Graft Robotics plugin) for SIM robot plans and `trust.py` for the trust ladder. Start at [GETTING-STARTED.md](GETTING-STARTED.md) | Draft 0.6 |
| [`even-g2/g2_bridge.py`](even-g2/README.md) | This machine, with an Even Realities G2 and the community men-g2-ble-gateway | Lets a G2 stand in for the open glasses: agent-host's cards and alerts as text, double tap approves, swipe down denies, swipe up is a software HOLD (not an E-stop). No head motion | Draft 0.6, fake gateway only |
| [`agent-host/demo.sh`](agent-host/README.md#end-to-end-demo-w7) | This machine, with robot-gate in mode sim on 127.0.0.1:8785 | End-to-end run of the pager hooks, the SIM robot approve flow and the HOLD (stub gate by default), checked with node; no browser | Draft 0.6, simulator only |

Every gesture (approve, deny, stop, HOLD) for every input is in one table:
[GESTURES.md](GESTURES.md).

## Zero-install browser simulator

Open [`sim/index.html`](sim/index.html) directly in a web browser (even over
`file://`, with no build step and no packages to install). It implements the
Protocol v1.1 state machine and lets you test host plugins and UX flows with
zero hardware:

- **Three hardware views**: a pixel-exact 128x64 monochrome OLED HUD, a 1080p
  optical see-through glasses view (full-color or monochrome waveguide), and
  the table-top 4-mic strip.
- **Virtual sensor deck**: adjust head yaw, head pitch (with the `+18` degree
  head-up glance threshold), ambient dB, draggable room speakers, and switch
  between `v0.5.0` (`kinds: [1,2,3,4,5,6,7]`) and legacy `v0.4.0`
  (`kinds: [1,2,3,4]`) to verify graceful fallback.
- **Built-in scenarios and composer**: run spatial speaker radar, ambient sound
  alerts, glanceable follow-up cards, room commissioning walks, or compose
  custom frames while inspecting the exact BLE hex bytes and MTU chunks.

## Local host-plugin bridge (`sim/bridge.py`)

To drive the browser simulator from any terminal script, local AI model, or
HTTP client, run the pure Python 3 standard-library bridge:

```bash
python3 hosts/sim/bridge.py
```

Then open `http://127.0.0.1:8765/` in your browser. By default the server binds
to `127.0.0.1:8765` (override with `--host` and `--port`):

- `GET /`: serves the simulator files from `hosts/sim/`.
- `GET /events`: Server-Sent Events stream that pushes every frame to all open
  simulator tabs in real time.
- `POST /frame`: accepts either a structured JSON frame or raw hex
  (`{"hex":"06028000..."}`), validates and encodes exact Protocol v1.1 bytes,
  and broadcasts to connected simulator tabs.
- `GET /health`: returns JSON status (`sim_clients`, `ble_connected`, `about`,
  `input`).
- `GET /input` and, with `--sim`, `POST /input`: the draft 0.6 input
  back-channel (below).

Add `--ble` (requires `pip install bleak`) to also forward every `POST /frame`
over Bluetooth LE to real glasses, automatically checking `ABOUT.kinds` first.

### Input back-channel (draft 0.6, simulator only)

`GET /input` is a second Server-Sent Events stream, for hosts such as
agent-host that act on the wearer's head gestures and taps. It sends named
events: `link` (`live` or `down`, transport `ble` or `sim`), `about`,
`sensors` (yaw, pitch, roll and voice bearing in hundredths of a degree, plus
the raw report in base64) and `event` (an Events `...0006` notify: kind and
label). The bridge passes inputs through; it does not parse the pager
grammar or decide anything.

- With `--ble` the stream carries the glasses' Sensors and Events notifies.
  This path has run only against a fake BLE client; it is unverified on
  hardware until a board exists.
- With `--sim` the browser simulator feeds it. bridge.py prints a per-run
  URL such as `http://127.0.0.1:8765/#t=<token>`. Open that exact URL: the
  page reads the token from the fragment (which never reaches the server)
  and the bridge never serves it. The simulator then posts a 10 Hz idle head
  pose while connected (25 Hz while a gesture plays), and its **Agent Input**
  panel has Nod, Shake, Tap and Hold buttons. Nod and Shake post head pose
  traces; Tap posts `APPROVE <id> <seq> tap` and Hold posts
  `HOLD 0 <seq> long` (Events kind 2). A HOLD is a software request with no
  PL or SIL credit, not an emergency stop.
- `POST /input` exists only with `--sim`. It needs the header
  `X-Sim-Token: <token>` (else 403) and `Content-Type: application/json`
  (else 415), and is refused with 409 while real BLE glasses are connected.
  `/input` sends no CORS headers, so only pages from the bridge itself can
  post. Bodies: `{"type":"sensors","raw_b64":"..."}` (8, 12 or 16 bytes) or
  `{"type":"event","event_kind":2,"label":"APPROVE 7 0 tap"}` (label at most
  48 bytes).
- The sim link is reported `down` 1.5 s after the last post.

[`agent-host/`](agent-host/README.md) is the first client of this stream. The Claude Code hooks in
[`claude-pager/`](claude-pager/README.md) are agent-host's first callers.

Example pushing a live room-commissioning card with `curl`:

```bash
curl -s http://127.0.0.1:8765/frame \
  -H 'Content-Type: application/json' \
  -d '{
    "kind": 6,
    "arg1": 2,
    "bearing": null,
    "flags": 0,
    "text": "ROOM: ROW D\nSIG -61dBm  PA:OK\nSTATUS: PASS"
  }'
```

Check connected simulator tabs and reported capabilities:

```bash
curl -s http://127.0.0.1:8765/health
```

## Command-line host (`python/send.py`)

`python/send.py` is a small CLI host for anything that prints text: speech
recognition on a laptop, a translator, a local language model, or a status
script.

With `--sim-url` or `--dry-run`, `send.py` uses only the Python 3 standard
library (`bleak` is imported lazily only when sending over real Bluetooth LE).

### Basic captions and notes (backwards-compatible)

```bash
pip install bleak
echo "Hello from a laptop" | python3 hosts/python/send.py
some-program-that-prints-lines | python3 hosts/python/send.py --note
python3 hosts/python/send.py --about
```

### Protocol v1.1 flags

- **Alerts (`kind=5`)**: `--alert [CODE]` where `CODE` is `generic`, `alarm`,
  `siren`, `doorbell`, `knock`, `name`, `baby`, `dog`, `loud_room` (or `0..8`),
  plus `--severity info|notice|urgent|critical` and `--clear-alert`.
- **Cards (`kind=6`)**: `--card` with `--slot 0..15` (`1=followup`,
  `2=commission`, `3=status`, `4..15=plugin`), `--glance` (reveal on head-up
  pitch or idle), `--ttl sticky|6s|15s|60s`, and `--clear-slot`. Multi-line
  text uses newline-separated rows (`Title\nLine 1\nLine 2`).
- **Speaker radar (`kind=7`)**: `--radar` with `--speaker 0..255`,
  `--take-turns`, `--your-turn`, and `--warn-5s`, sending pipe-delimited tokens
  (`1:-38:Alex|2:0:Priya*|3:42:Marcus|T:NEXT 18s`).
- **Direction and transport**: `--bearing DEG` encodes a signed angle in
  2-degree steps (omit for unknown `0x80`), `--sim-url http://127.0.0.1:8765`
  sends to `sim/bridge.py` instead of BLE, and `--dry-run` prints exact hex
  frames and `v0.4.0` fallback output offline.

Examples:

```bash
# Inspect exact wire hex bytes and v0.4.0 fallback without hardware or bleak
python3 hosts/python/send.py --alert doorbell --severity urgent --bearing -40 "Front door" --dry-run

# Push a live commissioning card to the local browser simulator
printf "ROOM: ROW D\nSIG -61dBm  PA:OK\nSTATUS: PASS\n" | \
  python3 hosts/python/send.py --card --slot 2 --sim-url http://127.0.0.1:8765

# Load a glanceable follow-up card (tilt pitch above +18 deg in the simulator to view)
python3 hosts/python/send.py --card --slot 1 --glance --ttl 60s \
  --sim-url http://127.0.0.1:8765 "FOLLOW UP\nSend deck to Priya\nDue Fri 2pm"

# Push a speaker radar update with Take Turns enabled
python3 hosts/python/send.py --radar --speaker 2 --take-turns \
  --sim-url http://127.0.0.1:8765 "1:-38:Alex|2:0:Priya*|3:42:Marcus|T:NEXT 18s"

# Clear an active alert or card slot
python3 hosts/python/send.py --alert --clear-alert --sim-url http://127.0.0.1:8765
python3 hosts/python/send.py --card --slot 1 --clear-slot --sim-url http://127.0.0.1:8765
```

### Backward compatibility (Protocol Rule 4)

Before sending any kind newer than `1..3`, `send.py` (and `bridge.py --ble`)
reads `ABOUT.kinds`. When targeting `v0.4.0` glasses (`kinds: [1,2,3,4]`):

- `ALERT` (`kind=5`) downgrades to a `NOTE` (`kind=4`) prefixed with `[ALERT] `.
- Non-glance `CARD` (`kind=6`) downgrades to a single-line `NOTE` summary.
- `glance_only` cards and `RADAR` (`kind=7`) are skipped so older displays are
  not spammed.

## Adding a host

Write it anywhere, in anything. Then add a row to the table above with a
link. If the host needs something the link cannot carry yet, open an issue
before inventing bytes: kinds 128 to 255 are yours to experiment with, and
anything meant for everyone gets a number in PROTOCOL.md.
