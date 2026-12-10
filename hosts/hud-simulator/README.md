# HearAura Open Glasses - Interactive HUD & Protocol Simulator

A standalone, zero-dependency browser simulator for testing early HearAura glasses UX, live 3D head-pose sightlines, Android XR dual-eye stereo views, and `docs/PROTOCOL.md` wire frames without physical hardware.

> **Early UX Preview Notice:** Neither the glasses recipes nor the Bluetooth link have been exercised on physical glasses hardware yet. The firmware in `firmware/src/main.cpp` is `0.5.0` (`kinds: [1,2,3,4,5,6,7]`). This simulator still models the older `0.4.0` About (`kinds: [1,2,3,4]`, plus the experimental `128` rich card on some form factors), so it is the place to check the `0.4.0` fallbacks. For Alert, Card and Radar (kinds 5 to 7), use the bridge-connected simulator in `hosts/sim/`. The draft 0.6 Prompt (kind 8) and Events labels are checked today by `hosts/python/send.py --dry-run` and `tests/test_send.py` only. `docs/PROTOCOL.md` is the reference when any of them disagree.

## How to Open

No build step, no package install, and no internet connection required (zero CDN links, zero Three.js, zero external fonts, zero network requests).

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

### 1. All 4 Hardware Form Factors (`recipes/` + Android XR Dual)
- **One-Eye Monocle OLED (`recipes/one-eye`)**: 128x64 monochrome amber/green SSD1306 display (~24x12 deg FOV, 21 columns x 5 rows, strict 84-character caption wrap, 20-second status-page toggle), 4-mic corners (360 deg), BNO085 IMU, OV2640 camera.
- **Display Glasses + Pod (`recipes/display-glasses-pod`)**: 16:9 dark optical see-through ~45x26 deg FOV overlay, live Yaw/Pitch/Roll compass strip, world-anchored color-coded speaker captions with distance pills, peripheral chevrons for off-FOV/behind sources, unobstructed center sightline, and upper-right peripheral card slot.
- **Android XR Dual (`android-xr-dual`)**: Dual-eye stereo XR glasses (~54x32 deg FOV, `screen: [1920, 1080]`, `stereo: true`, `xr: "android-xr-dual"`, `motion: true`, `mics: "corners"`, `kinds: [1, 2, 3, 4, 128]`). Includes a **Stereo Split (L / R)** vs **Merged Binocular** toggle, physically scaled 64mm IPD stereo parallax (closer targets shift further inward between Left and Right lenses), live horizon roll tilt and vertical pitch offset, world-anchored spatial captions and Mode 2 robot/SPOC/Change-Check cards, peripheral directional chevrons, and strict `0 PL/SIL` + ISO 13850 guardrails.
- **Table-Top 4-Mic Strip (`recipes/strip-table`)**: XVF3800 4-mic linear strip with 12 directional LEDs (`-90..+90` deg with explicit rear-to-front folding badge, 180 deg front sensing arc), paired 128x64 OLED, and head yaw, pitch, and roll locked to `0 deg` (`motion: false`, `camera: false`).

### 2. Interactive 3D Head & Sightline View (Pure Canvas 3D)
- **Live 3D Head & FOV Frustum**: Zero-dependency 2D Canvas 3D projection rendering cranium/jaw wireframe, glasses frame with left/right lenses, 4-mic corner markers, nose/facing arrow, and a translucent 3D FOV frustum pyramid matching the active form factor (`24x12 deg`, `45x26 deg`, `54x32 deg`, or `180 deg` flat table-top bar arc).
- **3D Room Avatars & Robot Cells**: Plots real-life speakers (`SPK 1..6`) as 3D human avatars (head, shoulders, and pulsing talking wave rings), robot stations (`CELL-3`, `ARM-1`, `BENCH-ARM`, `SIM-UR5E`) as 3D pedestal blocks with articulated arms and status beacons, and ambient alerts (`ALARM`, `DOORBELL`, `CONVEYOR HORN`, `ENV-GATE`) as 3D diamond beacons at exact `(azimuth, elevation, distance)`. Targets **In View** render solid with sightline rays; **Off-FOV / Behind** targets render dimmed with bearing labels and are summarized in the live readout bar (`In View: ... | Off-FOV: ...`).
- **Full 3-Axis Head Controls & Direct Manipulation**:
  - **Yaw (`-180..+180`)**, **Pitch (`-45..+45`)**, and **Roll (`-30..+30`)** sliders plus **Center Head** button, feeding live `int16 LE` (`0.01 deg`) values into `SENSORS (...0003)` (and locked to `0` on `strip-table`).
  - **Direct Mouse/Touch Drag** on the 3D head canvas to rotate yaw and pitch live.
  - **Click-to-Look**: Click any 3D speaker avatar or robot cell block to smoothly slew the 3D head directly toward it at 60fps while watching world-anchored captions track across the glasses HUD.
  - **Auto Look Around**: 1-click toggle smoothly glancing between speakers and robot cells at 60fps.

### 3. Two Operating Modes & 8 Data-Driven 1-Click Scenes (`SCENES`)
- **Mode 1 - HearAura Core, Ambient & Demo Capture**: Live (`Kind 1`) and Final (`Kind 2`) speaker captions (`SPK 1..6`), interactive 360-deg 4-mic DOA radar, ambient sound markers, Channels/turn-taking cue with overlap warning, dismissible Follow-ups reminder card, privacy/demo-capture step cards, and acoustic commissioning readout.
- **Mode 2 - Factory Floor Human + Robot Comms & HRI (Experimental Hybrid, 85+ dB)**: Coworker captions with bearing alongside directional robot cell alerts, pinned `SPOC` holder banner, `Change Check` review/blocked badge, HRI handoff intent card, simulated `robot-gate` dry-run banner, and interactive `L1` pre-flight approval card (`Button Confirm`, `Voice Confirm`, `Hold`) enforcing fail-closed refusal rules (`SPOC_EXCLUSIVE_LOCK`, `SPOC_INTEGRITY_ERROR`, `CHANGE_REVIEW_OPEN`, `PREFLIGHT_BLOCKED`, `TRUST_LEVEL_INSUFFICIENT`, and `VOICE_REJECTED_HIGH_NOISE` at `>= 85 dBA`).

Built-in 1-click scenes in `SCENES`:
1. `Noisy Coffee Shop` (Mode 1)
2. `Venue Commissioning Walk` (Mode 1)
3. `Factory Cell L1 Approval` (Mode 2)
4. `SPOC Teach-Pendant Conflict` (Mode 2)
5. `Change Check Blocked` (Mode 2)
6. `Human-Robot Handoff (HRI)` (Mode 2 - coworker + `ARM-1: offering part`, SPOC status, `0 PL/SIL`)
7. `Robot Training / Demo Capture` (Mode 1 - `EPISODE #14 | step 3/5: align_peg`, voice annotations, `BENCH-ARM`, camera-less privacy status pill)
8. `Sim Robot Task Pre-Flight` (Mode 2 - 3D `SIM-UR5E` bounded dry-run `pick_tray -> inspect` with live `robot-gate` ALLOW/DENY preview)

### 4. Backward-Compatible Protocol Convention (`docs/PROTOCOL.md`)
- **Universal Fallback (`Kind 4` Note, or `Kind 2` Final when no `About`)**: Compact ASCII tags readable on 21x4 OLED.
- **Experimental Rich Card (`Kind 128`, inside `PROTOCOL.md` `128..255` range)**: Standard 4-byte header (`[128, source_id, bearing/2, flags]`) plus compact UTF-8 JSON.
- **Live Protocol Frame Inspector**: Real-time hex and decoded view of `CAPTIONS (...0002)`, `SENSORS (...0003)` (8B or 12B `int16 LE` including live yaw, pitch, and roll), `ABOUT (...0005)` (including `android-xr-dual` stereo metadata), and `EVENTS (...0006)`.
- **Local JSON Feed Hook**: Paste JSON or load a local `.json` file via browser `FileReader` with zero external network calls.

## Mode 2 Operational Boundary Notice

`0 PL/SIL informational & pre-flight assist only | NOT an ISO 13850 E-stop | Hardwired ISO 13850 E-stop, safety PLC, and physical mode switch required`

Mode 2 is an informational awareness and pre-flight confirmation preview. Glasses never bypass Single Point of Control (SPOC), Change Check review gates, a physical teach pendant, or a hardwired safety PLC. Camera frames are never transmitted over BLE.

## Verification

Run every test in the repository (C, node and Python, stdlib only) from the repository root with `sh tests/run_all.sh`. It must end with `run_all: 0 failures`. To run only this simulator's syntax, protocol, 3D projection, stereo parallax, fail-closed, and hygiene checks:

```bash
node --check hosts/hud-simulator/sim.js
node --check hosts/hud-simulator/check_sim.mjs
node hosts/hud-simulator/check_sim.mjs
```
