#!/usr/bin/env node
// Automated syntax, protocol, 3D projection, stereo XR, fail-closed, and hygiene check for hosts/hud-simulator/.
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { createRequire } from "node:module";
import { fileURLToPath } from "node:url";

const require = createRequire(import.meta.url);
const __dirname = path.dirname(fileURLToPath(import.meta.url));
const sim = require(path.join(__dirname, "sim.js"));

let passed = 0;
function test(name, fn) {
  fn();
  passed += 1;
}

// 1. Caption framing, bearing encoding, and UTF-8 boundary-preserving MTU splitting
test("bearing byte encode/decode matches PROTOCOL.md", () => {
  assert.equal(sim.encodeBearingByte(null), 0x80);
  assert.equal(sim.decodeBearingByte(0x80), null);
  assert.equal(sim.decodeBearingByte(sim.encodeBearingByte(-42)), -42);
  assert.equal(sim.decodeBearingByte(sim.encodeBearingByte(36)), 36);
  assert.equal(sim.decodeBearingByte(sim.encodeBearingByte(180)), 180);
  assert.equal(sim.decodeBearingByte(sim.encodeBearingByte(-180)), -180);
});

test("caption framing splits multi-byte UTF-8 cleanly at MTU 23", () => {
  const text = "Check bearing +35\u00b0 \u20ac50 cafe\u0301 test message over BLE MTU 23";
  const frames = sim.encodeCaptionFrames(sim.KINDS.FINAL, 2, -42, text, 23);
  assert.ok(frames.length >= 3, "expected multiple frames at MTU 23");
  for (let i = 0; i < frames.length; i++) {
    assert.ok(frames[i].bytes.length <= 20, "frame exceeded room=20");
    assert.equal(frames[i].decoded.kind, 2);
    assert.equal(frames[i].decoded.speaker, 2);
    assert.equal(frames[i].decoded.bearingDeg, -42);
    assert.equal(frames[i].decoded.flags, i < frames.length - 1 ? 1 : 0);
  }
  const joined = frames.map((f) => f.decoded.payloadUtf8).join("");
  assert.equal(joined, text);
});

test("clear frame (Kind 3) is 4 bytes with unknown bearing", () => {
  const frames = sim.encodeCaptionFrames(sim.KINDS.CLEAR, 0, null, "", 247);
  assert.equal(frames.length, 1);
  assert.deepEqual(frames[0].bytes, [3, 0, 0x80, 0]);
});

// 2. Two-tier card encoding + About payloads across all 4 form factors
test("card frames support Kind 128 rich, Kind 4 legacy OLED, and No-About Kind 2", () => {
  const card = { t: "hitl", id: "CELL-3", lvl: "L1", st: "REQ", bearingDeg: 36, txt: "pick_box", pl: 0 };
  const rich = sim.encodeCardFrames(card, "rich128", 247);
  assert.equal(rich[0].decoded.kind, 128);
  assert.equal(rich[0].decoded.bearingDeg, 36);
  const parsed = JSON.parse(rich[0].decoded.payloadUtf8);
  assert.equal(parsed.t, "hitl");
  assert.equal(parsed.pl, 0);

  const legacy = sim.encodeCardFrames(card, "legacy4", 247);
  assert.equal(legacy[0].decoded.kind, 4);
  assert.equal(legacy[0].decoded.bearingDeg, null);
  assert.ok(legacy[0].decoded.payloadUtf8.startsWith("[CELL-3 +36] L1 REQ"));

  const noAbout = sim.encodeCardFrames(card, "no-about", 247);
  assert.equal(noAbout[0].decoded.kind, 2);
});

test("About JSON matches all 4 form factors including android-xr-dual", () => {
  const oneEye = sim.buildAboutPayload("one-eye", "rich128");
  assert.deepEqual(oneEye.screen, [128, 64]);
  assert.equal(oneEye.mics, "corners");
  assert.equal(oneEye.camera, true);
  assert.ok(oneEye.kinds.includes(128));

  const pod = sim.buildAboutPayload("display-glasses-pod", "legacy4");
  assert.equal(pod.screen, null);
  assert.equal(pod.motion, true);
  assert.deepEqual(pod.kinds, [1, 2, 3, 4]);

  const xr = sim.buildAboutPayload("android-xr-dual", "rich128");
  assert.deepEqual(xr.screen, [1920, 1080]);
  assert.equal(xr.stereo, true);
  assert.equal(xr.xr, "android-xr-dual");
  assert.equal(xr.motion, true);
  assert.equal(xr.mics, "corners");
  assert.deepEqual(xr.kinds, [1, 2, 3, 4, 128]);

  const strip = sim.buildAboutPayload("strip-table", "rich128");
  assert.equal(strip.motion, false);
  assert.equal(strip.camera, false);
  assert.equal(strip.mics, "strip");

  assert.equal(sim.buildAboutPayload("one-eye", "no-about"), null);
});

// 3. Sensor & Event characteristics (including pitch & roll int16 LE + strip-table lock)
test("sensor reports encode 8B/12B int16 LE yaw, pitch, and roll and lock strip-table to 0", () => {
  const s8 = sim.encodeSensorReport({ yawDeg: -15.25, pitchDeg: 18.75, rollDeg: -12.5, voiceBearingDeg: null, hasCamera: false });
  assert.equal(s8.bytes.length, 8);
  assert.equal(s8.decoded.yawDeg, -15.25);
  assert.equal(s8.decoded.pitchDeg, 18.75);
  assert.equal(s8.decoded.rollDeg, -12.5);
  assert.equal(s8.decoded.voiceBearingDeg, null);
  // Explicit int16 LE byte checks for pitch (+1875 = 0x0753 -> 53 07) and roll (-1250 = 0xFB1E -> 1E FB)
  assert.equal(s8.bytes[2], 0x53);
  assert.equal(s8.bytes[3], 0x07);
  assert.equal(s8.bytes[4], 0x1e);
  assert.equal(s8.bytes[5], 0xfb);

  const s12 = sim.encodeSensorReport({
    yawDeg: 10,
    pitchDeg: -22.5,
    rollDeg: 14.25,
    voiceBearingDeg: 35.5,
    hasCamera: true,
    elevationDeg: -3.25,
    distanceCm: 185
  });
  assert.equal(s12.bytes.length, 12);
  assert.equal(s12.decoded.pitchDeg, -22.5);
  assert.equal(s12.decoded.rollDeg, 14.25);
  assert.equal(s12.decoded.voiceBearingDeg, 35.5);
  assert.equal(s12.decoded.elevationDeg, -3.25);
  assert.equal(s12.decoded.distanceCm, 185);

  // strip-table has motion:false -> yaw, pitch, and roll must all lock to 0
  const lockedPose = sim.sanitizeHeadPoseForFormFactor("strip-table", { yawDeg: 45, pitchDeg: 25, rollDeg: -15 });
  assert.deepEqual(lockedPose, { yawDeg: 0, pitchDeg: 0, rollDeg: 0 });
  const stripSensor = sim.encodeSensorReport({
    formFactor: "strip-table",
    yawDeg: 45,
    pitchDeg: 25,
    rollDeg: -15,
    voiceBearingDeg: 20,
    hasCamera: false
  });
  assert.equal(stripSensor.decoded.yawDeg, 0);
  assert.equal(stripSensor.decoded.pitchDeg, 0);
  assert.equal(stripSensor.decoded.rollDeg, 0);
  assert.deepEqual(stripSensor.bytes.slice(0, 6), [0, 0, 0, 0, 0, 0]);
});

test("event frames encode 1B kind + UTF-8 label", () => {
  const ev = sim.encodeEventFrame(sim.EVENT_KINDS.BUTTON, "BTN_CONFIRM_L1");
  assert.equal(ev.bytes[0], 0x02);
  assert.equal(ev.decoded.label, "BTN_CONFIRM_L1");
});

// 4. 3D Head & Frustum projection math (yaw, pitch, roll sign conventions + FOV bounds)
test("3D head projection & isInFov obey yaw, pitch, roll conventions across form factors", () => {
  // Straight ahead target at +30 deg azimuth, +10 deg elevation, 2.0m
  const target = { roomAngle: 30, elevationDeg: 10, distanceM: 2.0 };

  // Facing 0 deg: +30 deg is outside 24 deg one-eye & 45 deg display-glasses, outside 54 deg (half=27)
  assert.equal(sim.isInFov(target, { yawDeg: 0, pitchDeg: 0, rollDeg: 0 }, "one-eye"), false);
  assert.equal(sim.isInFov(target, { yawDeg: 0, pitchDeg: 0, rollDeg: 0 }, "display-glasses-pod"), false);
  assert.equal(sim.isInFov(target, { yawDeg: 0, pitchDeg: 0, rollDeg: 0 }, "android-xr-dual"), false);

  // Turn head RIGHT (+yaw = +30) and pitch UP (+pitch = +10) -> target lands dead center!
  const centered = sim.projectWorldToCamera(target, { yawDeg: 30, pitchDeg: 10, rollDeg: 0 }, { formFactor: "one-eye" });
  assert.equal(centered.inFov, true);
  assert.ok(Math.abs(centered.azDeg) < 0.01, "expected azDeg ~ 0");
  assert.ok(Math.abs(centered.elDeg) < 0.01, "expected elDeg ~ 0");
  assert.ok(Math.abs(centered.screenX - 50) < 0.1, "expected screenX ~ 50%");
  assert.ok(Math.abs(centered.screenY - 50) < 0.1, "expected screenY ~ 50%");

  // Pitch UP (+20) makes a horizon target (el=0) drop BELOW screen center (screenY > 50)
  const horizonTarget = { roomAngle: 0, elevationDeg: 0, distanceM: 2.0 };
  const pitchedUp = sim.projectWorldToCamera(horizonTarget, { yawDeg: 0, pitchDeg: 20, rollDeg: 0 }, { formFactor: "android-xr-dual" });
  assert.ok(pitchedUp.cam.y < 0 && pitchedUp.screenY > 50, "pitching up should push horizon below center");
  assert.equal(pitchedUp.inFov, false, "+20 deg pitch pushes horizon outside 32 deg VFOV (half=16)");

  // Roll RIGHT (+25 deg, right ear down): a target to the right on world horizon appears HIGHER in head frame (cam.y > 0, screenY < 50)
  const rightHorizon = { roomAngle: 15, elevationDeg: 0, distanceM: 2.0 };
  const rolledRight = sim.projectWorldToCamera(rightHorizon, { yawDeg: 0, pitchDeg: 0, rollDeg: 25 }, { formFactor: "android-xr-dual" });
  assert.ok(rolledRight.cam.y > 0 && rolledRight.screenY < 50, "rolling right should raise right horizon in head camera");

  // Behind target (-160 deg) is always out of FOV for glasses and strip-table front 180 arc
  const behind = { roomAngle: -160, elevationDeg: 0, distanceM: 2.5 };
  assert.equal(sim.isInFov(behind, { yawDeg: 0, pitchDeg: 0, rollDeg: 0 }, "android-xr-dual"), false);
  assert.equal(sim.isInFov(behind, { yawDeg: 0, pitchDeg: 0, rollDeg: 0 }, "strip-table"), false);

  // Front wide target (+70 deg) is inside strip-table 180 deg front bar arc
  const sideFront = { roomAngle: 70, elevationDeg: 0, distanceM: 2.0 };
  assert.equal(sim.isInFov(sideFront, { yawDeg: 0, pitchDeg: 0, rollDeg: 0 }, "strip-table"), true);

  // Summary bar distinguishes In View vs Off-FOV cleanly
  const summary = sim.summarizeFovTargets(
    [
      { id: "a", label: "SPK 1", roomAngle: -8, elevationDeg: 0, distanceM: 1.8 },
      { id: "b", label: "SPK 2", roomAngle: -140, elevationDeg: 0, distanceM: 2.5 }
    ],
    { yawDeg: 0, pitchDeg: 0, rollDeg: 0 },
    "display-glasses-pod"
  );
  assert.equal(summary.inView.length, 1);
  assert.equal(summary.offFov.length, 1);
  assert.ok(summary.text.includes("In View: SPK 1") && summary.text.includes("Off-FOV: SPK 2"));
});

// 5. Android XR Dual stereo IPD parallax checks
test("android-xr-dual stereo disparity shifts inward and scales inversely with distance", () => {
  const pose = { yawDeg: 0, pitchDeg: 0, rollDeg: 0 };
  const nearObj = sim.computeStereoProjection({ roomAngle: 0, elevationDeg: 0, distanceM: 1.0 }, pose, { formFactor: "android-xr-dual" });
  const farObj = sim.computeStereoProjection({ roomAngle: 0, elevationDeg: 0, distanceM: 3.0 }, pose, { formFactor: "android-xr-dual" });

  assert.notEqual(nearObj.leftX, nearObj.rightX, "leftX and rightX must differ for stereo parallax");
  assert.ok(nearObj.leftX > nearObj.rightX, "near object should shift inward toward nose (leftX > rightX)");
  assert.ok(nearObj.disparityPct > farObj.disparityPct * 2.5, "closer distance must yield larger stereo disparity");
  assert.ok(nearObj.disparityDeg > farObj.disparityDeg, "angular stereo disparity must scale inversely with distance");
});

// 6. Firmware geometry & OLED layout parity
test("arrowFor, foldStripBearing, and 21x5 OLED wrap match main.cpp", () => {
  assert.equal(sim.arrowFor(0), "ahead");
  assert.equal(sim.arrowFor(-42), "left");
  assert.equal(sim.arrowFor(35), "right");
  assert.equal(sim.arrowFor(-150), "behind");
  assert.equal(sim.foldStripBearing(135), 45);
  assert.equal(sim.foldStripBearing(-140), -40);
  assert.equal(sim.foldStripBearing(30), 30);

  const longText = "A".repeat(95);
  const lines = sim.formatOledCaptionLines("1 left -42", longText);
  assert.equal(lines.length, 5);
  assert.equal(lines[1].length + lines[2].length + lines[3].length + lines[4].length, 84);
});

// 7. Data-driven SCENES registry (all 8 scenes) + Mode 2 strict fail-closed rules
test("SCENES registry exposes all 8 scenes including HRI handoff, demo capture, and sim pre-flight", () => {
  const expectedScenes = [
    "coffee_shop",
    "commissioning_walk",
    "factory_l1",
    "spoc_conflict",
    "change_blocked",
    "hri_handoff",
    "demo_capture",
    "sim_preflight"
  ];
  assert.equal(Object.keys(sim.SCENES).length, 8);
  assert.equal(sim.PRESETS, sim.SCENES);
  for (const id of expectedScenes) {
    const s = sim.SCENES[id];
    assert.ok(s && s.sources && s.sources.length >= 2 && s.steps && s.steps.length >= 3, `scene ${id} incomplete`);
  }
  assert.ok(sim.SCENES.hri_handoff.hriState.intent.includes("ARM-1"));
  assert.ok(sim.SCENES.demo_capture.demoCard.episode.includes("EPISODE #14"));
  assert.ok(sim.SCENES.demo_capture.privacyPill.includes("0 video frames"));
  assert.ok(sim.SCENES.sim_preflight.simModeBanner.includes("SIM MODE") && sim.SCENES.sim_preflight.simModeBanner.includes("0 PL/SIL"));
});

test("Mode 2 fail-closed rules enforce SPOC, Change Check, Trust, and >=85 dBA noise", () => {
  const base = {
    spocHolder: "ai_planner",
    changeSeq: 4,
    changeVerdict: "confirmed",
    trustLevel: "L1_ATOMIC_ASSIST",
    noiseDba: 87
  };

  const voiceHigh = sim.evaluatePreflightAction("voice_confirm", base);
  assert.equal(voiceHigh.allowed, false);
  assert.equal(voiceHigh.code, "VOICE_REJECTED_HIGH_NOISE");

  const btnOk = sim.evaluatePreflightAction("button_confirm", base);
  assert.equal(btnOk.allowed, true);
  assert.equal(btnOk.code, "L1_PREFLIGHT_CONFIRMED");

  for (const holder of ["teach_pendant", "safety_plc", "local_operator"]) {
    const r = sim.evaluatePreflightAction("button_confirm", { ...base, spocHolder: holder });
    assert.equal(r.allowed, false);
    assert.equal(r.code, "SPOC_EXCLUSIVE_LOCK");
  }

  const tamper = sim.evaluatePreflightAction("button_confirm", { ...base, spocHolder: "integrity_error" });
  assert.equal(tamper.allowed, false);
  assert.equal(tamper.code, "SPOC_INTEGRITY_ERROR");

  const rev = sim.evaluatePreflightAction("button_confirm", { ...base, changeVerdict: "review" });
  assert.equal(rev.allowed, false);
  assert.equal(rev.code, "CHANGE_REVIEW_OPEN");

  const blk = sim.evaluatePreflightAction("button_confirm", { ...base, changeVerdict: "blocked" });
  assert.equal(blk.allowed, false);
  assert.equal(blk.code, "PREFLIGHT_BLOCKED");

  const l0 = sim.evaluatePreflightAction("button_confirm", { ...base, trustLevel: "L0_OBSERVE" });
  assert.equal(l0.allowed, false);
  assert.equal(l0.code, "TRUST_LEVEL_INSUFFICIENT");

  const hold = sim.evaluatePreflightAction("hold", base);
  assert.equal(hold.allowed, false);
  assert.equal(hold.code, "OPERATOR_HOLD");
});

test("local JSON feed parser handles valid and invalid payloads cleanly", () => {
  const ok = sim.parseLocalFeedJson(JSON.stringify(sim.EXAMPLE_LOCAL_FEED));
  assert.equal(ok.ok, true);
  assert.equal(ok.items.length, 3);
  const bad = sim.parseLocalFeedJson("{not valid json");
  assert.equal(bad.ok, false);
});

// 8. Strict file hygiene lint (zero CDN, zero Google Fonts, zero em-dashes, zero external fetch, CHARTER guardrails)
test("hygiene lint: 0 CDN, 0 Google Fonts, 0 network calls, 0 em-dashes, CHARTER intact", () => {
  const codeFiles = ["index.html", "sim.js"];
  const docAndCodeFiles = ["index.html", "sim.js", "README.md"];
  const forbiddenBrand = new RegExp(["c", "i", "v", "q", "o"].join(""), "i");
  const forbiddenCdn = new RegExp(
    ["fonts\\.googleapis", "fonts\\.gstatic", "cdnjs", "jsdelivr", "unpkg", "three\\.min\\.js"].join("|"),
    "i"
  );
  const forbiddenClaims = new RegExp(
    ["safety-rated", "not a substantial modification", "\\bcertified\\b", "\\bcompliant\\b"].join("|"),
    "i"
  );

  for (const name of docAndCodeFiles) {
    const content = fs.readFileSync(path.join(__dirname, name), "utf8");
    assert.equal(content.includes("\u2014"), false, `${name} contains em-dash`);
    assert.equal(content.includes("\u2013"), false, `${name} contains en-dash`);
    assert.equal(forbiddenBrand.test(content), false, `${name} contains forbidden brand`);
    assert.equal(forbiddenCdn.test(content), false, `${name} references external CDN/fonts`);
    assert.equal(forbiddenClaims.test(content), false, `${name} contains prohibited claim`);
  }

  for (const name of codeFiles) {
    const content = fs.readFileSync(path.join(__dirname, name), "utf8");
    assert.equal(/https?:\/\//i.test(content), false, `${name} contains external URL`);
    assert.equal(/\bfetch\s*\(|XMLHttpRequest|\bWebSocket\b/.test(content), false, `${name} contains network call API`);
  }

  const html = fs.readFileSync(path.join(__dirname, "index.html"), "utf8");
  const readme = fs.readFileSync(path.join(__dirname, "README.md"), "utf8");
  assert.ok(html.includes("0 PL/SIL") && html.includes("ISO 13850"), "index.html missing 0 PL/SIL + ISO 13850 guardrail");
  assert.ok(readme.includes("0 PL/SIL") && readme.includes("ISO 13850"), "README.md missing 0 PL/SIL + ISO 13850 guardrail");
});

// 9. DOM binding parity: every getElementById in sim.js exists in index.html
test("all DOM element IDs, form factors, and 8 scenes referenced in sim.js exist in index.html", () => {
  const html = fs.readFileSync(path.join(__dirname, "index.html"), "utf8");
  const js = fs.readFileSync(path.join(__dirname, "sim.js"), "utf8");
  const idMatches = [...js.matchAll(/getElementById\("([^"]+)"\)/g)].map((m) => m[1]);
  assert.ok(idMatches.length >= 30, "expected >= 30 DOM IDs");
  for (const id of idMatches) {
    assert.ok(html.includes(`id="${id}"`), `index.html missing id="${id}"`);
  }
  for (const presetId of Object.keys(sim.SCENES)) {
    assert.ok(html.includes(`data-preset="${presetId}"`), `index.html missing scene button for ${presetId}`);
  }
  for (const ffId of Object.keys(sim.FORM_FACTORS)) {
    assert.ok(html.includes(`data-ff="${ffId}"`), `index.html missing form factor button for ${ffId}`);
  }
  assert.ok(html.includes('data-xr-view="stereo"') && html.includes('data-xr-view="merged"'), "missing Android XR Stereo/Merged toggles");
});

// 10. Regression checks for HUD stacking, OLED integrity_error, and feed sanitization
test("HUD right chevrons stack inside peripheral-slot/xr-right-stack, OLED handles integrity_error, and feed IDs are escaped", () => {
  const html = fs.readFileSync(path.join(__dirname, "index.html"), "utf8");
  const js = fs.readFileSync(path.join(__dirname, "sim.js"), "utf8");
  assert.equal(js.includes('class="edge-col right"'), false, "right chevrons must not overlap peripheral-slot");
  assert.ok(js.includes('class="edge-col-inline"') && html.includes(".edge-col-inline"), "expected inline right chevron stack");
  assert.ok(js.includes('class="xr-right-stack"') && html.includes(".xr-right-stack"), "expected Android XR right stack");
  assert.ok(
    js.includes('EXCLUSIVE_SPOC_HOLDERS.indexOf(state.spocHolder) !== -1 || state.spocHolder === "integrity_error"'),
    "OLED renderer must handle integrity_error"
  );
  assert.ok(js.includes("escapeHtml(state.changeSeq)"), "changeSeq must be escaped in HTML");
  assert.ok(js.includes("escapeHtml(c.speaker)"), "speaker must be escaped in HTML");
});

console.log(`hud-simulator checks: ${passed} passed, 0 failed`);
