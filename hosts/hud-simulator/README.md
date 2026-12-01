# HearAura Open Glasses - Interactive HUD & Protocol Simulator

A standalone, zero-dependency browser simulator for testing early HearAura glasses UX and `docs/PROTOCOL.md` wire frames without physical hardware.

> **Early UX Preview Notice:** Neither the glasses recipes nor the Bluetooth link have been exercised on physical glasses hardware yet. This simulator mirrors `docs/PROTOCOL.md` and `firmware/src/main.cpp` (firmware `0.4.0`) for rapid interaction and protocol prototyping.

## How to Open

No build step, no package install, and no internet connection required (zero CDN links, zero external fonts, zero network requests).

Option A - open directly in any browser:

```
file:///home/craigm26/projects/hearaura-open-glasses/hosts/hud-simulator/index.html
```

Option B - serve locally from the repository root:

```bash
cd /home/craigm26/projects/hearaura-open-glasses
python3 -m http.server 8080
# Open http://127.0.0.1:8080/hosts/hud-simulator/
```

## What It Simulates

### 1. All 3 Hardware Form Factors (`recipes/`)
- **One-Eye Monocle OLED (`recipes/one-eye`)**: 128x64 monochrome amber/green SSD1306 display (21 columns x 5 rows, strict 84-character caption wrap, 20-second status-page toggle), 4-mic corners (360 deg), BNO085 IMU, OV2640 camera.
- **Display Glasses + Pod (`recipes/display-glasses-pod`)**: 16:9 dark optical see-through ~45 deg FOV overlay, live compass strip, spatially positioned color-coded speaker captions with distance pills, peripheral chevrons for off-FOV/behind sources, unobstructed center sightline, and upper-right peripheral card slot.
- **Table-Top 4-Mic Strip (`recipes/strip-table`)**: XVF3800 4-mic linear strip with 12 directional LEDs (`-90..+90` deg with explicit rear-to-front folding badge), paired 128x64 OLED, and head yaw locked to `0 deg` (`motion: false`, `camera: false`).

### 2. Two Operating Modes
- **Mode 1 - HearAura Core & Ambient UX**: Live (`Kind 1`) and Final (`Kind 2`) speaker captions (`SPK 1..6`), interactive 360-deg 4-mic DOA radar (drag/click sources), ambient sound markers (`ALARM`, `DOORBELL`, `NAME CALLED`), Channels/turn-taking cue with overlap warning, dismissible Follow-ups reminder card, and acoustic/room-delay commissioning readout (`dBA floor`, `DOA match quality`, `REAR_OFFSET_SAMPLES`, echo risk, room delay).
- **Mode 2 - Factory Floor Human + Robot Comms (Experimental Hybrid, 85+ dB)**: Coworker captions with bearing (`LEFT -42 deg`) alongside directional robot cell alerts (`CELL-3 RIGHT +35 deg`), pinned `SPOC` holder banner (`TEACH PENDANT ACTIVE`, `SAFETY PLC`, `LOCAL OPERATOR`), `Change Check` review/blocked badge, and interactive `L1` pre-flight approval card (`Button Confirm`, `Voice Confirm`, `Hold`) enforcing fail-closed refusal rules (`SPOC_EXCLUSIVE_LOCK`, `SPOC_INTEGRITY_ERROR`, `CHANGE_REVIEW_OPEN`, `PREFLIGHT_BLOCKED`, `TRUST_LEVEL_INSUFFICIENT`, and `VOICE_REJECTED_HIGH_NOISE` at `>= 85 dBA`).

### 3. Backward-Compatible Protocol Convention (`docs/PROTOCOL.md`)
- **Universal Fallback (`Kind 4` Note, or `Kind 2` Final when no `About`):** Compact ASCII tags readable on 21x4 OLED (`[SOUND] DOORBELL +62`, `[FOLLOWUP] ...`, `[SPOC HOLD] TEACH_PENDANT`, `[CHANGE #5] BLOCKED`, `[CELL-3 +35] L1 REQ ...`).
- **Experimental Rich Card (`Kind 128`, inside `PROTOCOL.md` `128..255` range):** Standard 4-byte header (`[128, source_id, bearing/2, flags]`) plus compact UTF-8 JSON (`{"t":"...","id":"...","lvl":"...","st":"...","txt":"...","pl":0}`). Firmware `0.4.0` ignores unknown kinds when not advertised in `About.kinds`.
- **Live Protocol Frame Inspector:** Real-time hex and decoded view of `CAPTIONS (...0002)` (including MTU 23 multi-frame continuation splitting), `SENSORS (...0003)` (8B or 12B little-endian `int16`), `ABOUT (...0005)`, and `EVENTS (...0006)` (`0x01` sound marker, `0x02` local button).
- **Local JSON Feed Hook:** Paste JSON or load a local `.json` file via browser `FileReader` to feed custom captions, sound markers, or structured cards with zero external network calls.

### 4. Built-in 1-Click Presets
1. `Noisy Coffee Shop` (Mode 1)
2. `Venue Commissioning Walk` (Mode 1)
3. `Factory Cell L1 Approval` (Mode 2)
4. `SPOC Teach-Pendant Conflict` (Mode 2)
5. `Change Check Blocked` (Mode 2)

## Mode 2 Operational Boundary Notice

`0 PL/SIL informational & pre-flight assist only | NOT an ISO 13850 E-stop | Hardwired ISO 13850 E-stop, safety PLC, and physical mode switch required`

Mode 2 is an informational awareness and pre-flight confirmation preview. Glasses never bypass Single Point of Control (SPOC), Change Check review gates, a physical teach pendant, or a hardwired safety PLC. Camera frames are never transmitted over BLE.

## Verification

Run the automated syntax, protocol unit test, and hygiene check:

```bash
node --check hosts/hud-simulator/sim.js
node hosts/hud-simulator/check_sim.mjs
```
