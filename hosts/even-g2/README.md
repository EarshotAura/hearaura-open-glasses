# Even Realities G2 adapter (draft 0.6)

`g2_bridge.py` lets an Even Realities G2 stand in for the open glasses. It
speaks the same bridge interface as `hosts/sim/bridge.py`, so agent-host,
the Claude Code pager and the robot approve/HOLD flow run unchanged:

```
agent-host (8773) --bridge-->  g2_bridge.py (8767)  --->  men-g2-ble-gateway (8775)  ~~BLE~~>  G2
```

Status: tested against a fake gateway only (`tests/test_g2_bridge.py`). No
run on real G2 hardware yet.

## What works, and what the G2 cannot do here

| | |
|---|---|
| Cards, alerts, captions | Drawn as plain text on the G2 (576x288, about 10 lines) |
| Approve | **Double tap** on either temple or the R1 ring, with the prompt up for at least 1 s |
| Deny | **Swipe down**, or let the prompt time out |
| HOLD during a robot move | **Swipe up**. A software request through robot-gate, 0 PL/SIL, not an emergency stop |
| Single tap | Ignored on purpose: too easy to make by accident |
| Injected touches | Refused. The gateway's `POST /api/touch` test endpoint marks its gestures `source: "http"`; only touches from the temples or the ring count, so no program here can approve a prompt by faking a tap |
| Nod and shake | Not available. The gateway exposes no head motion |
| Long press | Not available. It does not reach the gateway |

Because there is no head motion, About says `"motion": false` and
agent-host keeps the G2 live with a 10 Hz heartbeat instead of head-pose
samples. The bridge sends it only while the gateway reports the glasses
`ready` and our page is in front on the glasses. That shows the Bluetooth
link is up, not that anyone is wearing them. When the link drops or you
leave our page, a prompt on screen is denied and new requests go to the
terminal, the same as stale sensors on the open glasses.

## The gateway

The G2 side is [men-g2-ble-gateway](https://github.com/gpsnmeajp/men-g2-ble-gateway)
(MIT), a community project that talks to the G2 over Bluetooth from Linux,
macOS or Windows. It is reverse-engineered, not from Even Realities. A G2
firmware update can break it (it was tested on firmware 2.2.20). Read it
before you run it.

While it runs, it is the glasses' only controller: turn the phone's
Bluetooth off and force-close the Even app first. The glasses go back to the
phone when the gateway stops.

Run it on loopback with an API key. Its defaults can listen on every
address, which would let anyone on the network draw on your glasses:

```bash
export VENDOR_DIR=/path/to/vendor   # any folder for third-party code
git clone https://github.com/gpsnmeajp/men-g2-ble-gateway "$VENDOR_DIR/men-g2-ble-gateway"
cd "$VENDOR_DIR/men-g2-ble-gateway"
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
umask 077; python3 -c "import secrets; print(secrets.token_urlsafe(24))" > ~/.config/g2-gateway.key
.venv/bin/python gateway_server.py --no-gui --no-mcp \
  --host 127.0.0.1 --port 8775 --api-key "$(cat ~/.config/g2-gateway.key)"
```

The first connection pairs both lenses through BlueZ; accept any pairing
prompt the system shows, or the link drops later. Leave `--no-mcp` on: the
gateway's MCP server does not check the API key.

## Running the pager and the robot flow on the G2

```bash
python3 hosts/up.py g2        # adapter + agent-host (+ robot flow if robot-gate is in mode sim)
python3 hosts/up.py status
```

It reads the gateway key from `~/.config/g2-gateway.key` (`--gateway-key-file`
to change it) and refuses a key file other users can read. Then use Claude
Code as in `hosts/claude-pager/INSTALL.md`, and `/glasses-operate` from
[../GETTING-STARTED.md](../GETTING-STARTED.md) for robot plans.

`curl -s http://127.0.0.1:8767/health` shows whether the glasses are live,
the gateway phase, which touches arrived and the text on screen.
`curl -s http://127.0.0.1:8773/state` shows agent-host's side, including
`liveness: heartbeat` and the last 10 decisions.

## Robot controls

With `agent_host.py --robot`, a robot proposal shows on the G2 with the plan,
`SIM no hardware`, and both hints (`2x tap: approve   swipe down: deny` and
`swipe up: HOLD (software, not an E-stop)`). Double tap approves the
dry-run-checked plan; robot-gate executes it in sim only. Swiping up while
the move is in flight sends a software HOLD; the glasses show `HOLD SENT`,
then `CONFIRMED BY GATE` once robot-gate latches it. Only the gate operator
can release a HOLD (commission tier). Nothing here arms, promotes or
releases the gate.

On a live gate, or for a full-auto request, the card ends in `APPROVE ON
PHONE` and the hint reads `2x tap: show on phone   swipe down: deny`. A
double tap brings the phone's card forward; Face ID on the phone decides.
While full auto is on, card slot 7 shows `FULL AUTO ON`, time left and the
phone heartbeat age, with the swipe-up HOLD hint; swiping up ends full auto
at the gate. This bridge never talks to robot-gate.

## Later: head nod through Even Hub

Even's official Even Hub SDK exposes the G2's accelerometer. That is enough
to see a nod (pitch) but not a shake (yaw), and a Hub plugin is suspended
when the phone locks. A Hub plugin that forwards nods to agent-host is
possible once it has been checked on hardware; taps stay the deciding input.
