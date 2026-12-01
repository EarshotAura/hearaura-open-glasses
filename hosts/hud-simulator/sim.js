/* HearAura Open Glasses - Interactive HUD & Protocol Simulator Engine
 * Standalone zero-dependency browser + Node.js module.
 * Mirrors docs/PROTOCOL.md and firmware/src/main.cpp (fw 0.4.0).
 * Early UX preview only: not yet tested on physical glasses hardware.
 * Mode 2 is strictly 0 PL/SIL informational & pre-flight assist only.
 */
(function (root) {
  "use strict";

  var UUIDS = {
    service: "8E7F1A50-0871-4A2C-9D4B-6A1B5C0E0001",
    captions: "8E7F1A50-0871-4A2C-9D4B-6A1B5C0E0002",
    sensors: "8E7F1A50-0871-4A2C-9D4B-6A1B5C0E0003",
    audio: "8E7F1A50-0871-4A2C-9D4B-6A1B5C0E0004",
    about: "8E7F1A50-0871-4A2C-9D4B-6A1B5C0E0005",
    events: "8E7F1A50-0871-4A2C-9D4B-6A1B5C0E0006"
  };

  var KINDS = {
    LIVE: 1,
    FINAL: 2,
    CLEAR: 3,
    NOTE: 4,
    RICH_CARD: 128
  };

  var EVENT_KINDS = {
    SOUND: 0x01,
    BUTTON: 0x02
  };

  var SPEAKER_COLORS = {
    0: "#cbd5e1",
    1: "#38bdf8",
    2: "#4ade80",
    3: "#f472b6",
    4: "#facc15",
    5: "#c084fc",
    6: "#fb923c"
  };

  var FORM_FACTORS = {
    "one-eye": {
      id: "one-eye",
      label: "One-Eye Monocle OLED",
      recipe: "recipes/one-eye",
      screen: [128, 64],
      motion: true,
      mics: "corners",
      camera: true,
      fovDeg: 28,
      cameraHfovDeg: 66,
      ai: ["voice-direction", "face-distance"],
      summary: "128x64 monochrome OLED (21x5 chars), 4-mic rectangle (360 deg), IMU, camera"
    },
    "display-glasses-pod": {
      id: "display-glasses-pod",
      label: "Display Glasses + Pod",
      recipe: "recipes/display-glasses-pod",
      screen: null,
      motion: true,
      mics: "corners",
      camera: true,
      fovDeg: 45,
      cameraHfovDeg: 66,
      ai: ["voice-direction", "face-distance"],
      summary: "1080p see-through overlay (~45 deg FOV) + 4-mic sensor pod, IMU, optional camera"
    },
    "strip-table": {
      id: "strip-table",
      label: "Table-Top 4-Mic Strip",
      recipe: "recipes/strip-table",
      screen: [128, 64],
      motion: false,
      mics: "strip",
      camera: false,
      fovDeg: 180,
      cameraHfovDeg: 0,
      ai: ["voice-direction"],
      summary: "XVF3800 4-mic linear strip (-90..+90 folded) + 12 LEDs + 128x64 OLED, no IMU"
    }
  };

  var EXCLUSIVE_SPOC_HOLDERS = ["teach_pendant", "safety_plc", "local_operator"];
  var SOFTWARE_SPOC_HOLDERS = ["ai_planner", "mcp_client", "ros2_node", "ros2_bridge"];

  var TRUST_LEVELS = {
    L0_OBSERVE: { id: "L0_OBSERVE", short: "L0", speedPct: 0, forcePct: 0, label: "L0 Observe (0%)" },
    L1_ATOMIC_ASSIST: { id: "L1_ATOMIC_ASSIST", short: "L1", speedPct: 30, forcePct: 50, label: "L1 Atomic Assist (30% spd / 50% frc, HiTL every step)" },
    L2_SUPERVISED_CHAIN: { id: "L2_SUPERVISED_CHAIN", short: "L2", speedPct: 60, forcePct: 75, label: "L2 Supervised Chain (60% spd / 75% frc)" },
    L3_AUTONOMOUS_FROZEN: { id: "L3_AUTONOMOUS_FROZEN", short: "L3", speedPct: 100, forcePct: 100, label: "L3 Autonomous Frozen (100%)" }
  };

  var SAFETY_FOOTER =
    "0 PL/SIL informational & pre-flight assist only | NOT an ISO 13850 E-stop | Hardwired ISO 13850 E-stop, safety PLC, and physical mode switch required";

  /* ---- Pure Math & UTF-8 Helpers ---- */

  function wrap180(deg) {
    var d = deg;
    while (d > 180) d -= 360;
    while (d < -180) d += 360;
    return d;
  }

  function clamp(v, lo, hi) {
    return Math.max(lo, Math.min(hi, v));
  }

  function arrowFor(deg) {
    var a = Math.abs(deg);
    if (a > 135) return "behind";
    if (a < 25) return "ahead";
    return deg < 0 ? "left" : "right";
  }

  function foldStripBearing(deg) {
    var d = wrap180(deg);
    if (d > 90) return 180 - d;
    if (d < -90) return -180 - d;
    return d;
  }

  function formatBearing(deg) {
    if (deg === null || deg === undefined || Number.isNaN(deg)) return "unknown";
    var r = Math.round(wrap180(deg));
    var side = arrowFor(r).toUpperCase();
    var sign = r > 0 ? "+" : "";
    return side + " " + sign + r + " deg";
  }

  function formatCompactBearing(deg) {
    if (deg === null || deg === undefined || Number.isNaN(deg)) return "?";
    var r = Math.round(wrap180(deg));
    return (r > 0 ? "+" : "") + r;
  }

  function utf8Encode(str) {
    if (typeof TextEncoder !== "undefined") {
      return Array.from(new TextEncoder().encode(String(str || "")));
    }
    var bytes = [];
    var s = String(str || "");
    for (var i = 0; i < s.length; i++) {
      var code = s.charCodeAt(i);
      if (code < 0x80) {
        bytes.push(code);
      } else if (code < 0x800) {
        bytes.push(0xc0 | (code >> 6), 0x80 | (code & 0x3f));
      } else if (code >= 0xd800 && code <= 0xdbff && i + 1 < s.length) {
        var next = s.charCodeAt(++i);
        var cp = 0x10000 + ((code - 0xd800) << 10) + (next - 0xdc00);
        bytes.push(
          0xf0 | (cp >> 18),
          0x80 | ((cp >> 12) & 0x3f),
          0x80 | ((cp >> 6) & 0x3f),
          0x80 | (cp & 0x3f)
        );
      } else {
        bytes.push(0xe0 | (code >> 12), 0x80 | ((code >> 6) & 0x3f), 0x80 | (code & 0x3f));
      }
    }
    return bytes;
  }

  function utf8Decode(bytes) {
    if (typeof TextDecoder !== "undefined") {
      return new TextDecoder("utf-8", { fatal: false }).decode(new Uint8Array(bytes));
    }
    return Buffer.from(bytes).toString("utf8");
  }

  function toHex(bytes) {
    return bytes
      .map(function (b) {
        return (b & 0xff).toString(16).toUpperCase().padStart(2, "0");
      })
      .join(" ");
  }

  function putInt16LE(out, offset, value) {
    var v = clamp(Math.round(value), -32768, 32767);
    if (v < 0) v = 0x10000 + v;
    out[offset] = v & 0xff;
    out[offset + 1] = (v >> 8) & 0xff;
  }

  function putUint16LE(out, offset, value) {
    var v = clamp(Math.round(value), 0, 65535);
    out[offset] = v & 0xff;
    out[offset + 1] = (v >> 8) & 0xff;
  }

  function readInt16LE(bytes, offset) {
    var v = (bytes[offset] & 0xff) | ((bytes[offset + 1] & 0xff) << 8);
    return v >= 0x8000 ? v - 0x10000 : v;
  }

  function readUint16LE(bytes, offset) {
    return (bytes[offset] & 0xff) | ((bytes[offset + 1] & 0xff) << 8);
  }

  /* ---- PROTOCOL.md Wire Codecs ---- */

  function encodeBearingByte(bearingDeg) {
    if (bearingDeg === null || bearingDeg === undefined || Number.isNaN(bearingDeg)) {
      return 0x80; // -128 = unknown
    }
    var steps = clamp(Math.round(wrap180(bearingDeg) / 2), -127, 127);
    return steps < 0 ? 256 + steps : steps;
  }

  function decodeBearingByte(byteVal) {
    var signed = byteVal >= 128 ? byteVal - 256 : byteVal;
    if (signed === -128) return null;
    return signed * 2;
  }

  function encodeCaptionFrames(kind, speaker, bearingDeg, text, mtu) {
    var effectiveMtu = mtu || 247;
    var room = Math.max(20, effectiveMtu - 3);
    var spk = clamp(Math.round(speaker || 0), 0, 255);
    var bearingByte = encodeBearingByte(bearingDeg);
    var data = kind === KINDS.CLEAR ? [] : utf8Encode(text || "");
    var frames = [];
    var idx = 0;

    while (true) {
      var remaining = data.length - idx;
      var cut = Math.min(remaining, room - 4);
      // Never split inside a multi-byte UTF-8 character (continuation bytes 10xxxxxx)
      while (cut > 0 && idx + cut < data.length && (data[idx + cut] & 0xc0) === 0x80) {
        cut -= 1;
      }
      var piece = data.slice(idx, idx + cut);
      idx += cut;
      var more = idx < data.length ? 1 : 0;
      var raw = [kind & 0xff, spk, bearingByte, more].concat(piece);
      frames.push({
        characteristic: "CAPTIONS",
        uuid: UUIDS.captions,
        bytes: raw,
        hex: toHex(raw),
        decoded: {
          kind: kind,
          kindName: kindName(kind),
          speaker: spk,
          bearingRaw: bearingByte,
          bearingDeg: decodeBearingByte(bearingByte),
          flags: more,
          moreFrames: more === 1,
          payloadUtf8: utf8Decode(piece),
          byteLen: raw.length
        }
      });
      if (!more) break;
    }
    return frames;
  }

  function kindName(k) {
    if (k === 1) return "Live";
    if (k === 2) return "Final";
    if (k === 3) return "Clear";
    if (k === 4) return "Note";
    if (k === 128) return "RichCard (exp)";
    if (k >= 128) return "Experimental (" + k + ")";
    return "Reserved (" + k + ")";
  }

  function buildAboutPayload(formFactorId, protocolTier) {
    if (protocolTier === "no-about") {
      return null;
    }
    var ff = FORM_FACTORS[formFactorId] || FORM_FACTORS["one-eye"];
    var kinds = protocolTier === "rich128" ? [1, 2, 3, 4, 128] : [1, 2, 3, 4];
    return {
      link: 1,
      firmware: "0.4.0",
      screen: ff.screen,
      motion: ff.motion,
      mics: ff.mics,
      camera: ff.camera,
      kinds: kinds,
      ai: ff.ai.slice()
    };
  }

  function formatLegacyCardTag(card) {
    var bStr = formatCompactBearing(card.bearingDeg);
    switch (card.t) {
      case "sound":
        return "[SOUND] " + (card.id || "EVENT") + (bStr !== "?" ? " " + bStr : "");
      case "followup":
        return "[FOLLOWUP] " + (card.txt || "");
      case "channel":
        return "[CH] " + (card.txt || "");
      case "diag":
        return "[DIAG] " + (card.txt || "");
      case "spoc":
        return "[SPOC " + (card.st || "HOLD") + "] " + (card.id || "LOCK");
      case "change":
        return "[CHANGE " + (card.id || "#?") + "] " + (card.st || "REVIEW") + (card.txt ? " " + card.txt : "");
      case "hitl":
        return (
          "[" +
          (card.id || "CELL") +
          (bStr !== "?" ? " " + bStr : "") +
          "] " +
          (card.lvl || "L1") +
          " " +
          (card.st || "REQ") +
          " " +
          (card.txt || "")
        );
      default:
        return "[" + String(card.t || "NOTE").toUpperCase() + "] " + (card.txt || "");
    }
  }

  function encodeCardFrames(card, protocolTier, mtu) {
    if (protocolTier === "rich128") {
      var payloadObj = { t: card.t };
      if (card.id) payloadObj.id = card.id;
      if (card.lvl) payloadObj.lvl = card.lvl;
      if (card.st) payloadObj.st = card.st;
      if (card.txt) payloadObj.txt = card.txt;
      if (card.pl !== undefined) payloadObj.pl = card.pl;
      return encodeCaptionFrames(
        KINDS.RICH_CARD,
        card.sourceId || 0,
        card.bearingDeg !== undefined ? card.bearingDeg : null,
        JSON.stringify(payloadObj),
        mtu
      );
    }
    var tagText = formatLegacyCardTag(card);
    if (protocolTier === "no-about") {
      // Glasses without About only understand kinds 1..3 (send.py:53)
      return encodeCaptionFrames(KINDS.FINAL, 0, null, tagText, mtu);
    }
    // Universal fallback: Kind 4 Note (speaker=0, bearing unknown in fw 0.4.0)
    return encodeCaptionFrames(KINDS.NOTE, 0, null, tagText, mtu);
  }

  function encodeSensorReport(opts) {
    var hasCamera = Boolean(opts.hasCamera);
    var len = hasCamera ? 12 : 8;
    var buf = new Array(len).fill(0);
    putInt16LE(buf, 0, (opts.yawDeg || 0) * 100);
    putInt16LE(buf, 2, (opts.pitchDeg || 0) * 100);
    putInt16LE(buf, 4, (opts.rollDeg || 0) * 100);
    if (opts.voiceBearingDeg === null || opts.voiceBearingDeg === undefined || Number.isNaN(opts.voiceBearingDeg)) {
      buf[6] = 0xff;
      buf[7] = 0x7f;
    } else {
      putInt16LE(buf, 6, wrap180(opts.voiceBearingDeg) * 100);
    }
    if (hasCamera) {
      if (opts.elevationDeg === null || opts.elevationDeg === undefined || Number.isNaN(opts.elevationDeg)) {
        buf[8] = 0xff;
        buf[9] = 0x7f;
      } else {
        putInt16LE(buf, 8, opts.elevationDeg * 100);
      }
      putUint16LE(buf, 10, opts.distanceCm || 0);
    }
    var vbRaw = readInt16LE(buf, 6);
    var elRaw = hasCamera ? readInt16LE(buf, 8) : 0x7fff;
    var distCm = hasCamera ? readUint16LE(buf, 10) : 0;
    return {
      characteristic: "SENSORS",
      uuid: UUIDS.sensors,
      bytes: buf,
      hex: toHex(buf),
      decoded: {
        yawDeg: readInt16LE(buf, 0) / 100,
        pitchDeg: readInt16LE(buf, 2) / 100,
        rollDeg: readInt16LE(buf, 4) / 100,
        voiceBearingDeg: vbRaw === 0x7fff ? null : vbRaw / 100,
        elevationDeg: !hasCamera || elRaw === 0x7fff ? null : elRaw / 100,
        distanceCm: distCm,
        byteLen: len
      }
    };
  }

  function encodeEventFrame(eventKind, label) {
    var textBytes = utf8Encode(label || "");
    var raw = [eventKind & 0xff].concat(textBytes);
    return {
      characteristic: "EVENTS",
      uuid: UUIDS.events,
      bytes: raw,
      hex: toHex(raw),
      decoded: {
        eventKind: eventKind,
        eventType: eventKind === EVENT_KINDS.SOUND ? "onboard_sound" : eventKind === EVENT_KINDS.BUTTON ? "local_button" : "custom",
        label: label || "",
        byteLen: raw.length
      }
    };
  }

  /* ---- OLED 128x64 Character Grid Formatter (21x5, matches main.cpp:180-211) ---- */

  function formatOledCaptionLines(header, text) {
    var cols = 21;
    var rows = 4;
    var cleanHeader = String(header || "").slice(0, cols);
    var t = String(text || "");
    if (t.length > cols * rows) {
      t = t.slice(t.length - cols * rows);
    }
    var lines = [cleanHeader];
    for (var r = 0; r < rows; r++) {
      lines.push(t.slice(r * cols, (r + 1) * cols));
    }
    return lines;
  }

  function formatOledStatusLines(state) {
    var ff = FORM_FACTORS[state.formFactor] || FORM_FACTORS["one-eye"];
    var earsLabel = ff.mics === "strip" ? "strip" : ff.mics === "corners" ? "4" : ff.mics;
    var voiceLine = "voice: (listening)";
    if (state.activeVoiceBearingDeg !== null && state.activeVoiceBearingDeg !== undefined) {
      var b = Math.round(state.activeVoiceBearingDeg);
      voiceLine = "voice: " + arrowFor(b) + " " + b;
    }
    var motionEye = ("motion: " + (ff.motion ? "yes" : "no")).padEnd(14, " ") + "eye: " + (ff.camera ? "yes" : "no");
    return [
      "HearAura Glasses",
      "phone: connected",
      motionEye.slice(0, 21),
      "ears: " + earsLabel,
      voiceLine.slice(0, 21)
    ];
  }

  /* ---- Acoustic & DOA Telemetry Calculator ---- */

  function computeAcousticMetrics(state) {
    var ff = FORM_FACTORS[state.formFactor] || FORM_FACTORS["one-eye"];
    var noise = state.noiseDba;
    var echoPenalty = state.echoLevel === "HIGH" ? 0.22 : state.echoLevel === "MODERATE" ? 0.1 : 0.02;
    var snrFactor = clamp((98 - noise) / 52, 0.18, 1.0);
    var distM = state.activeDistanceM || 1.5;
    var distPenalty = clamp((distM - 1.0) * 0.04, 0, 0.16);
    var quality = clamp(Number((snrFactor - echoPenalty - distPenalty).toFixed(2)), 0.12, 0.98);
    var roomDelayMs = Number(((distM / 343.0) * 1000).toFixed(1));
    var rearOffsetSamples = ff.mics === "strip" ? 0 : state.rearOffsetSamples;
    return {
      noiseDba: noise,
      doaQuality: quality,
      doaPass: quality >= 0.35,
      frontRearDelaySamples: rearOffsetSamples,
      recommendedRearOffset: -rearOffsetSamples,
      roomDelayMs: roomDelayMs,
      echoRisk: state.echoLevel,
      micsMode: ff.mics === "strip" ? "strip (-90..+90 L/R folded)" : "corners (360 deg, 0.14m x 0.09m)"
    };
  }

  /* ---- Mode 2 Fail-Closed Pre-Flight Evaluator (robot_gate semantics) ---- */

  function evaluatePreflightAction(action, state) {
    if (action === "hold") {
      return {
        allowed: false,
        code: "OPERATOR_HOLD",
        status: "HOLD",
        reason: "Pre-flight held by operator. No command dispatched."
      };
    }

    var spoc = state.spocHolder;
    if (spoc === "integrity_error") {
      return {
        allowed: false,
        code: "SPOC_INTEGRITY_ERROR",
        status: "BLOCKED",
        reason: "SPOC lock file unreadable or tampered. Fail-closed."
      };
    }
    if (EXCLUSIVE_SPOC_HOLDERS.indexOf(spoc) !== -1) {
      return {
        allowed: false,
        code: "SPOC_EXCLUSIVE_LOCK",
        status: "HOLD",
        reason: "SPOC_EXCLUSIVE_LOCK: " + spoc.toUpperCase() + " holds exclusive physical control. Glasses cannot override."
      };
    }
    if (SOFTWARE_SPOC_HOLDERS.indexOf(spoc) === -1) {
      return {
        allowed: false,
        code: "SPOC_UNKNOWN_ACTOR",
        status: "BLOCKED",
        reason: "Unknown SPOC holder (" + spoc + "). Fail-closed."
      };
    }

    var verdict = state.changeVerdict;
    var seq = state.changeSeq || 4;
    if (verdict === "blocked") {
      return {
        allowed: false,
        code: "PREFLIGHT_BLOCKED",
        status: "BLOCKED",
        reason: "PREFLIGHT_BLOCKED: Change Check #" + seq + " is blocked. Inspect diff and run: robot-gate change confirm " + seq + " --by NAME"
      };
    }
    if (verdict === "review" || verdict === "rejected") {
      return {
        allowed: false,
        code: "CHANGE_REVIEW_OPEN",
        status: "HOLD",
        reason: "CHANGE_REVIEW_OPEN: Change Check #" + seq + " (" + verdict + ") open. Run: robot-gate change confirm " + seq + " --by NAME"
      };
    }

    if (state.trustLevel === "L0_OBSERVE") {
      return {
        allowed: false,
        code: "TRUST_LEVEL_INSUFFICIENT",
        status: "HOLD",
        reason: "TRUST_LEVEL_INSUFFICIENT: Cell is in L0_OBSERVE (0% speed/force)."
      };
    }

    if (action === "voice_confirm" && state.noiseDba >= 85) {
      return {
        allowed: false,
        code: "VOICE_REJECTED_HIGH_NOISE",
        status: "HOLD",
        reason: "VOICE_REJECTED_HIGH_NOISE (" + state.noiseDba + " dBA >= 85 dBA). Explicit Button Confirm required."
      };
    }

    return {
      allowed: true,
      code: "L1_PREFLIGHT_CONFIRMED",
      status: "OK",
      reason:
        "L1 pre-flight confirmed via " +
        (action === "button_confirm" ? "explicit button" : "voice (<85 dBA)") +
        ". 0 PL/SIL assist logged; hardwired safety PLC governs execution."
    };
  }

  /* ---- 5 Required 1-Click Presets ---- */

  var PRESETS = {
    coffee_shop: {
      id: "coffee_shop",
      name: "Noisy Coffee Shop",
      mode: "mode1",
      noiseDba: 74,
      echoLevel: "MODERATE",
      rearOffsetSamples: 0,
      yawDeg: 0,
      channelLabel: "CH: Table | Turn: SPK 2",
      overlapWarning: true,
      followup: { id: "FU-1", txt: "Send Q2 acoustic notes to Sam by 4pm", dismissed: false },
      sources: [
        { id: "spk1", type: "speaker", speaker: 1, label: "SPK 1", roomAngle: -38, distanceM: 1.3, elevationDeg: 4, active: true },
        { id: "spk2", type: "speaker", speaker: 2, label: "SPK 2", roomAngle: 24, distanceM: 1.5, elevationDeg: 2, active: false },
        { id: "spk3", type: "speaker", speaker: 3, label: "SPK 3", roomAngle: -140, distanceM: 2.6, elevationDeg: 0, active: false },
        { id: "door", type: "sound", speaker: 0, label: "DOORBELL", roomAngle: 62, distanceM: 3.1, elevationDeg: 6, active: false }
      ],
      steps: [
        {
          kind: KINDS.LIVE,
          sourceId: "spk1",
          speaker: 1,
          text: "Did you catch the firmware update for the..."
        },
        {
          kind: KINDS.FINAL,
          sourceId: "spk1",
          speaker: 1,
          text: "Did you catch the firmware update for the 4-mic array?",
          channelLabel: "CH: Table | Turn: SPK 1 -> SPK 2",
          overlapWarning: false
        },
        {
          kind: KINDS.LIVE,
          sourceId: "spk2",
          speaker: 2,
          text: "Yes, left and right lock cleanly even with the espresso..."
        },
        {
          kind: KINDS.FINAL,
          sourceId: "spk2",
          speaker: 2,
          text: "Yes, left and right lock cleanly even with the espresso grinder!",
          overlapWarning: true,
          channelLabel: "CH: Table | OVERLAP: SPK 2 + SPK 3"
        },
        {
          kind: "sound",
          sourceId: "door",
          soundLabel: "DOORBELL",
          text: "Cafe entry chime detected"
        },
        {
          kind: KINDS.FINAL,
          sourceId: "spk3",
          speaker: 3,
          text: "Craig! Your oat latte is up at the counter.",
          soundOverride: "NAME CALLED",
          channelLabel: "CH: Table | Turn: SPK 3 (behind)"
        },
        {
          kind: "followup",
          id: "FU-1",
          text: "Send Q2 acoustic notes to Sam by 4pm"
        }
      ]
    },

    commissioning_walk: {
      id: "commissioning_walk",
      name: "Venue Commissioning Walk",
      mode: "mode1",
      noiseDba: 62,
      echoLevel: "MODERATE",
      rearOffsetSamples: 2,
      yawDeg: 0,
      channelLabel: "CH: Room Walk-Test | Calibrating 4-Mic DOA",
      overlapWarning: false,
      followup: { id: "CAL-1", txt: "Set REAR_OFFSET_SAMPLES = -2 in main.cpp", dismissed: false },
      sources: [
        { id: "spk1", type: "speaker", speaker: 1, label: "CLAP / TESTER", roomAngle: -90, distanceM: 1.8, elevationDeg: 0, active: true },
        { id: "spk2", type: "speaker", speaker: 2, label: "HOST DESK", roomAngle: 12, distanceM: 2.2, elevationDeg: 3, active: false }
      ],
      steps: [
        {
          kind: "diag",
          sourceId: "spk1",
          moveAngle: -90,
          rearOffsetSamples: 2,
          echoLevel: "LOW",
          text: "Clap at -90 deg: front/rear delay +2.0 samples -> set REAR_OFFSET_SAMPLES -2"
        },
        {
          kind: KINDS.FINAL,
          sourceId: "spk1",
          speaker: 1,
          moveAngle: 0,
          rearOffsetSamples: 0,
          echoLevel: "LOW",
          text: "Test ahead 0 deg: face match locked at 1.8m, front/rear delay 0.0."
        },
        {
          kind: KINDS.FINAL,
          sourceId: "spk1",
          speaker: 1,
          moveAngle: 90,
          rearOffsetSamples: 0,
          echoLevel: "MODERATE",
          text: "Side check +90 deg near glass wall: moderate echo, DOA still above 0.35."
        },
        {
          kind: KINDS.FINAL,
          sourceId: "spk1",
          speaker: 1,
          moveAngle: 160,
          rearOffsetSamples: 0,
          echoLevel: "HIGH",
          text: "Rear walk +160 deg: corners hears behind; table strip folds to front."
        },
        {
          kind: "followup",
          id: "CAL-1",
          text: "Room check done: save REAR_OFFSET_SAMPLES = -2"
        }
      ]
    },

    factory_l1: {
      id: "factory_l1",
      name: "Factory Cell L1 Approval",
      mode: "mode2",
      noiseDba: 87,
      echoLevel: "HIGH",
      rearOffsetSamples: 0,
      yawDeg: 0,
      spocHolder: "ai_planner",
      changeSeq: 4,
      changeVerdict: "confirmed",
      trustLevel: "L1_ATOMIC_ASSIST",
      hitlCard: {
        cellId: "CELL-3",
        task: "pick_box (bin A2 -> tote B1)",
        lvl: "L1",
        speedPct: 30,
        forcePct: 50,
        status: "REQ",
        lastRefusal: null
      },
      sources: [
        { id: "coworker1", type: "speaker", speaker: 1, label: "SPK 1 (Coworker)", roomAngle: -42, distanceM: 1.9, elevationDeg: 1, active: true },
        { id: "cell3", type: "robot", speaker: 0, label: "CELL-3", roomAngle: 35, distanceM: 2.8, elevationDeg: -4, active: false },
        { id: "alarm", type: "sound", speaker: 0, label: "CONVEYOR HORN", roomAngle: -130, distanceM: 4.5, elevationDeg: 8, active: false }
      ],
      steps: [
        {
          kind: KINDS.FINAL,
          sourceId: "coworker1",
          speaker: 1,
          text: "Conveyor jam cleared on lane 2. Ready for Cell-3 pick?"
        },
        {
          kind: "hitl",
          sourceId: "cell3",
          cellId: "CELL-3",
          lvl: "L1",
          st: "REQ",
          text: "pick_box 30% spd, 50% frc - Button Confirm req (>=85 dBA)"
        },
        {
          kind: KINDS.LIVE,
          sourceId: "coworker1",
          speaker: 1,
          text: "Hands clear of the light curtain, standing back."
        },
        {
          kind: KINDS.FINAL,
          sourceId: "coworker1",
          speaker: 1,
          text: "Hands clear of the light curtain, standing back."
        }
      ]
    },

    spoc_conflict: {
      id: "spoc_conflict",
      name: "SPOC Teach-Pendant Conflict",
      mode: "mode2",
      noiseDba: 88,
      echoLevel: "HIGH",
      rearOffsetSamples: 0,
      yawDeg: 0,
      spocHolder: "teach_pendant",
      changeSeq: 4,
      changeVerdict: "confirmed",
      trustLevel: "L1_ATOMIC_ASSIST",
      hitlCard: {
        cellId: "CELL-3",
        task: "pick_box (queued by planner)",
        lvl: "L1",
        speedPct: 30,
        forcePct: 50,
        status: "HOLD",
        lastRefusal: "SPOC_EXCLUSIVE_LOCK: TEACH_PENDANT holds exclusive physical control."
      },
      sources: [
        { id: "coworker1", type: "speaker", speaker: 1, label: "SPK 1 (Tech)", roomAngle: -42, distanceM: 1.7, elevationDeg: 0, active: true },
        { id: "cell3", type: "robot", speaker: 0, label: "CELL-3", roomAngle: 35, distanceM: 2.5, elevationDeg: -3, active: false }
      ],
      steps: [
        {
          kind: "spoc",
          sourceId: "cell3",
          id: "TEACH_PENDANT",
          st: "HOLD",
          text: "SPOC: TEACH PENDANT ACTIVE (fail-closed)"
        },
        {
          kind: KINDS.FINAL,
          sourceId: "coworker1",
          speaker: 1,
          text: "Hold on, I switched to manual teach pendant to touch up waypoint 4."
        },
        {
          kind: "hitl",
          sourceId: "cell3",
          cellId: "CELL-3",
          lvl: "L1",
          st: "HOLD",
          text: "Blocked by SPOC_EXCLUSIVE_LOCK (teach_pendant)"
        }
      ]
    },

    change_blocked: {
      id: "change_blocked",
      name: "Change Check Blocked",
      mode: "mode2",
      noiseDba: 86,
      echoLevel: "HIGH",
      rearOffsetSamples: 0,
      yawDeg: 0,
      spocHolder: "ai_planner",
      changeSeq: 5,
      changeVerdict: "blocked",
      trustLevel: "L1_ATOMIC_ASSIST",
      hitlCard: {
        cellId: "CELL-3",
        task: "palletize_stack (new gripper offset)",
        lvl: "L1",
        speedPct: 30,
        forcePct: 50,
        status: "BLOCKED",
        lastRefusal: "PREFLIGHT_BLOCKED: Change Check #5 open/blocked. Run: robot-gate change confirm 5 --by NAME"
      },
      sources: [
        { id: "coworker1", type: "speaker", speaker: 1, label: "SPK 1 (Line Lead)", roomAngle: -42, distanceM: 2.0, elevationDeg: 2, active: true },
        { id: "cell3", type: "robot", speaker: 0, label: "CELL-3", roomAngle: 35, distanceM: 2.9, elevationDeg: -2, active: false }
      ],
      steps: [
        {
          kind: "change",
          sourceId: "cell3",
          id: "#5",
          st: "BLOCKED",
          text: "Payload +1.8kg outside baseline envelope; review required"
        },
        {
          kind: KINDS.FINAL,
          sourceId: "coworker1",
          speaker: 1,
          text: "Engineering swapped the gripper jaw. Did anyone confirm Change #5 yet?"
        },
        {
          kind: "hitl",
          sourceId: "cell3",
          cellId: "CELL-3",
          lvl: "L1",
          st: "BLOCKED",
          text: "Refused: PREFLIGHT_BLOCKED (Change Check #5)"
        }
      ]
    }
  };

  /* ---- Local JSON Feed Parser (Client-Side Only, Zero Network) ---- */

  function parseLocalFeedJson(rawText) {
    var parsed;
    try {
      parsed = JSON.parse(rawText);
    } catch (err) {
      return { ok: false, error: "Invalid JSON: " + err.message, items: [] };
    }
    var arr = Array.isArray(parsed) ? parsed : [parsed];
    var valid = [];
    for (var i = 0; i < arr.length; i++) {
      var item = arr[i];
      if (!item || typeof item !== "object") {
        return { ok: false, error: "Entry #" + (i + 1) + " must be a JSON object.", items: [] };
      }
      valid.push(item);
    }
    return { ok: true, error: null, items: valid };
  }

  var EXAMPLE_LOCAL_FEED = [
    {
      type: "caption",
      kind: 2,
      speaker: 2,
      bearingDeg: -36,
      text: "Local feed test: pallet staged on left dock."
    },
    {
      type: "sound",
      label: "ALARM",
      bearingDeg: 48
    },
    {
      type: "card",
      t: "hitl",
      id: "CELL-3",
      lvl: "L1",
      st: "REQ",
      bearingDeg: 35,
      txt: "verify_bin 30% spd, 50% frc",
      pl: 0
    }
  ];

  /* ---- Export Core API for Node Tests ---- */

  var HearAuraSimCore = {
    UUIDS: UUIDS,
    KINDS: KINDS,
    EVENT_KINDS: EVENT_KINDS,
    SPEAKER_COLORS: SPEAKER_COLORS,
    FORM_FACTORS: FORM_FACTORS,
    TRUST_LEVELS: TRUST_LEVELS,
    SAFETY_FOOTER: SAFETY_FOOTER,
    PRESETS: PRESETS,
    EXAMPLE_LOCAL_FEED: EXAMPLE_LOCAL_FEED,
    wrap180: wrap180,
    arrowFor: arrowFor,
    foldStripBearing: foldStripBearing,
    formatBearing: formatBearing,
    encodeBearingByte: encodeBearingByte,
    decodeBearingByte: decodeBearingByte,
    encodeCaptionFrames: encodeCaptionFrames,
    encodeCardFrames: encodeCardFrames,
    encodeSensorReport: encodeSensorReport,
    encodeEventFrame: encodeEventFrame,
    buildAboutPayload: buildAboutPayload,
    formatLegacyCardTag: formatLegacyCardTag,
    formatOledCaptionLines: formatOledCaptionLines,
    formatOledStatusLines: formatOledStatusLines,
    computeAcousticMetrics: computeAcousticMetrics,
    evaluatePreflightAction: evaluatePreflightAction,
    parseLocalFeedJson: parseLocalFeedJson
  };

  if (typeof module !== "undefined" && module.exports) {
    module.exports = HearAuraSimCore;
    return;
  }

  root.HearAuraSimCore = HearAuraSimCore;

  /* ---- Browser UI Controller ---- */

  function cloneSources(list) {
    return list.map(function (s) {
      return Object.assign({}, s);
    });
  }

  function initBrowserApp() {
    if (typeof document === "undefined") return;

    var state = {
      formFactor: "display-glasses-pod",
      mode: "mode1",
      protocolTier: "rich128",
      mtu: 247,
      oledTint: "amber",
      showOledStatus: false,
      presetId: "coffee_shop",
      playing: false,
      stepIndex: 0,
      noiseDba: 74,
      echoLevel: "MODERATE",
      rearOffsetSamples: 0,
      yawDeg: 0,
      pitchDeg: 0,
      rollDeg: 0,
      activeSourceId: "spk1",
      activeVoiceBearingDeg: -38,
      activeDistanceM: 1.3,
      activeElevationDeg: 4,
      liveCaption: null,
      finalCaptions: [],
      lastCaptionTs: Date.now(),
      soundMarker: null,
      channelLabel: "CH: Table | Turn: SPK 2",
      overlapWarning: false,
      followup: null,
      diagNote: null,
      spocHolder: "ai_planner",
      changeSeq: 4,
      changeVerdict: "confirmed",
      trustLevel: "L1_ATOMIC_ASSIST",
      hitlCard: {
        cellId: "CELL-3",
        task: "pick_box (bin A2 -> tote B1)",
        lvl: "L1",
        speedPct: 30,
        forcePct: 50,
        status: "REQ",
        lastRefusal: null
      },
      sources: [],
      frameLog: [],
      lastSensorFrame: null,
      lastEventFrame: null,
      inspectorTab: "captions",
      playTimer: null,
      draggingSourceId: null
    };

    var els = {
      ffButtons: document.querySelectorAll("[data-ff]"),
      modeButtons: document.querySelectorAll("[data-mode]"),
      presetButtons: document.querySelectorAll("[data-preset]"),
      protoButtons: document.querySelectorAll("[data-proto]"),
      inspectorTabs: document.querySelectorAll("[data-itab]"),
      btnPlay: document.getElementById("btn-play"),
      btnStep: document.getElementById("btn-step"),
      btnClear: document.getElementById("btn-clear"),
      btnStatusToggle: document.getElementById("btn-oled-status"),
      btnOledTint: document.getElementById("btn-oled-tint"),
      mtuSelect: document.getElementById("mtu-select"),
      noiseSlider: document.getElementById("noise-slider"),
      noiseVal: document.getElementById("noise-val"),
      yawSlider: document.getElementById("yaw-slider"),
      yawVal: document.getElementById("yaw-val"),
      yawLockNote: document.getElementById("yaw-lock-note"),
      viewportHost: document.getElementById("hardware-viewport"),
      ffMeta: document.getElementById("ff-meta"),
      radarCanvas: document.getElementById("doa-radar"),
      radarTelemetry: document.getElementById("radar-telemetry"),
      mode1Panel: document.getElementById("mode1-controls"),
      mode2Panel: document.getElementById("mode2-controls"),
      commissioningReadout: document.getElementById("commissioning-readout"),
      spocSelect: document.getElementById("spoc-select"),
      changeSelect: document.getElementById("change-select"),
      trustSelect: document.getElementById("trust-select"),
      btnConfirmButton: document.getElementById("btn-hitl-button"),
      btnConfirmVoice: document.getElementById("btn-hitl-voice"),
      btnConfirmHold: document.getElementById("btn-hitl-hold"),
      hitlFeedback: document.getElementById("hitl-feedback"),
      mode2Footer: document.getElementById("mode2-safety-footer"),
      inspectorBody: document.getElementById("inspector-body"),
      feedTextarea: document.getElementById("json-feed-input"),
      feedFile: document.getElementById("json-feed-file"),
      feedStatus: document.getElementById("json-feed-status"),
      btnFeedExample: document.getElementById("btn-feed-example"),
      btnFeedApply: document.getElementById("btn-feed-apply"),
      soundButtons: document.querySelectorAll("[data-trigger-sound]"),
      btnDismissFollowup: document.getElementById("btn-dismiss-followup"),
      btnRestoreFollowup: document.getElementById("btn-restore-followup"),
      stepCounter: document.getElementById("step-counter")
    };

    function getSource(id) {
      for (var i = 0; i < state.sources.length; i++) {
        if (state.sources[i].id === id) return state.sources[i];
      }
      return state.sources[0] || null;
    }

    function computeRelativeBearing(source) {
      if (!source) return null;
      var effectiveYaw = state.formFactor === "strip-table" ? 0 : state.yawDeg;
      var rel = wrap180(source.roomAngle - effectiveYaw);
      if (state.formFactor === "strip-table") {
        return foldStripBearing(rel);
      }
      return rel;
    }

    function pushFrames(frames, summary) {
      var ts = new Date().toLocaleTimeString([], { hour12: false });
      for (var i = 0; i < frames.length; i++) {
        state.frameLog.unshift({
          ts: ts,
          summary: summary || "",
          frame: frames[i]
        });
      }
      if (state.frameLog.length > 40) {
        state.frameLog.length = 40;
      }
    }

    function refreshSensorFrame() {
      var ff = FORM_FACTORS[state.formFactor];
      var src = getSource(state.activeSourceId);
      var rel = src ? computeRelativeBearing(src) : null;
      var inCam = ff.camera && rel !== null && Math.abs(rel) <= ff.cameraHfovDeg / 2;
      state.activeVoiceBearingDeg = rel;
      state.activeDistanceM = src ? src.distanceM : 1.5;
      state.activeElevationDeg = src ? src.elevationDeg : 0;

      state.lastSensorFrame = encodeSensorReport({
        yawDeg: ff.motion ? state.yawDeg : 0,
        pitchDeg: state.pitchDeg,
        rollDeg: state.rollDeg,
        voiceBearingDeg: rel,
        hasCamera: ff.camera,
        elevationDeg: inCam ? src.elevationDeg : null,
        distanceCm: inCam ? Math.round(src.distanceM * 100) : 0
      });
    }

    function emitCaption(kind, speaker, bearingDeg, text, sourceLabel) {
      var frames = encodeCaptionFrames(kind, speaker, bearingDeg, text, state.mtu);
      pushFrames(frames, sourceLabel || ("SPK " + speaker));
      state.lastCaptionTs = Date.now();
      state.showOledStatus = false;
      if (kind === KINDS.LIVE) {
        state.liveCaption = { speaker: speaker, bearingDeg: bearingDeg, text: text, sourceLabel: sourceLabel };
      } else if (kind === KINDS.FINAL) {
        state.liveCaption = null;
        state.finalCaptions.unshift({ speaker: speaker, bearingDeg: bearingDeg, text: text, sourceLabel: sourceLabel });
        if (state.finalCaptions.length > 4) state.finalCaptions.length = 4;
      } else if (kind === KINDS.CLEAR) {
        state.liveCaption = null;
        state.finalCaptions = [];
        state.soundMarker = null;
      }
    }

    function emitCard(card, summary) {
      var frames = encodeCardFrames(card, state.protocolTier, state.mtu);
      pushFrames(frames, summary || card.t);
      state.lastCaptionTs = Date.now();
    }

    function emitEvent(eventKind, label) {
      var ev = encodeEventFrame(eventKind, label);
      state.lastEventFrame = ev;
      pushFrames([ev], "EVENT " + label);
    }

    function loadPreset(presetId) {
      var p = PRESETS[presetId];
      if (!p) return;
      stopPlayback();
      state.presetId = presetId;
      state.mode = p.mode;
      state.stepIndex = 0;
      state.noiseDba = p.noiseDba;
      state.echoLevel = p.echoLevel;
      state.rearOffsetSamples = p.rearOffsetSamples;
      state.yawDeg = state.formFactor === "strip-table" ? 0 : p.yawDeg;
      state.sources = cloneSources(p.sources);
      state.activeSourceId = state.sources[0] ? state.sources[0].id : null;
      state.liveCaption = null;
      state.finalCaptions = [];
      state.soundMarker = null;
      state.diagNote = null;
      state.showOledStatus = false;
      state.channelLabel = p.channelLabel || "CH: Floor | Human + Robot Comms";
      state.overlapWarning = Boolean(p.overlapWarning);
      state.followup = p.followup ? Object.assign({}, p.followup) : null;

      if (p.mode === "mode2") {
        state.spocHolder = p.spocHolder;
        state.changeSeq = p.changeSeq;
        state.changeVerdict = p.changeVerdict;
        state.trustLevel = p.trustLevel;
        state.hitlCard = Object.assign({}, p.hitlCard);
      }

      syncControlsFromState();
      refreshSensorFrame();
      // Execute step 0 immediately so the viewport is alive on 1-click preset
      runNextStep();
      renderAll();
    }

    function runNextStep() {
      var p = PRESETS[state.presetId];
      if (!p || !p.steps.length) return;
      var step = p.steps[state.stepIndex % p.steps.length];
      state.stepIndex = (state.stepIndex + 1) % p.steps.length;

      if (step.sourceId) {
        state.activeSourceId = step.sourceId;
        var src = getSource(step.sourceId);
        if (src && step.moveAngle !== undefined) {
          src.roomAngle = step.moveAngle;
        }
      }
      if (step.rearOffsetSamples !== undefined) state.rearOffsetSamples = step.rearOffsetSamples;
      if (step.echoLevel) state.echoLevel = step.echoLevel;
      if (step.channelLabel) state.channelLabel = step.channelLabel;
      if (step.overlapWarning !== undefined) state.overlapWarning = step.overlapWarning;

      refreshSensorFrame();
      var activeSrc = getSource(state.activeSourceId);
      var rel = activeSrc ? computeRelativeBearing(activeSrc) : null;

      if (step.kind === KINDS.LIVE || step.kind === KINDS.FINAL) {
        emitCaption(step.kind, step.speaker || 1, rel, step.text, activeSrc ? activeSrc.label : "SPK");
        if (step.soundOverride) {
          state.soundMarker = { label: step.soundOverride, bearingDeg: rel };
          emitEvent(EVENT_KINDS.SOUND, step.soundOverride);
          emitCard({ t: "sound", id: step.soundOverride, bearingDeg: rel, txt: step.text }, "SOUND " + step.soundOverride);
        }
      } else if (step.kind === "sound") {
        state.soundMarker = { label: step.soundLabel, bearingDeg: rel };
        emitEvent(EVENT_KINDS.SOUND, step.soundLabel);
        emitCard({ t: "sound", id: step.soundLabel, bearingDeg: rel, txt: step.text }, "SOUND " + step.soundLabel);
      } else if (step.kind === "followup") {
        state.followup = { id: step.id || "FU", txt: step.text, dismissed: false };
        emitCard({ t: "followup", id: step.id || "FU", txt: step.text }, "FOLLOWUP");
      } else if (step.kind === "diag") {
        state.diagNote = step.text;
        emitCard({ t: "diag", id: "CAL", bearingDeg: rel, txt: step.text }, "DIAG");
      } else if (step.kind === "spoc") {
        emitCard({ t: "spoc", id: step.id, st: step.st, bearingDeg: rel, txt: step.text, pl: 0 }, "SPOC");
      } else if (step.kind === "change") {
        emitCard({ t: "change", id: step.id, st: step.st, bearingDeg: rel, txt: step.text, pl: 0 }, "CHANGE");
      } else if (step.kind === "hitl") {
        state.hitlCard.status = step.st;
        emitCard(
          { t: "hitl", id: step.cellId || "CELL-3", lvl: step.lvl || "L1", st: step.st, bearingDeg: rel, txt: step.text, pl: 0 },
          "HITL " + (step.cellId || "CELL-3")
        );
      }

      renderAll();
    }

    function startPlayback() {
      if (state.playing) return;
      state.playing = true;
      state.playTimer = window.setInterval(runNextStep, 2600);
      renderControls();
    }

    function stopPlayback() {
      state.playing = false;
      if (state.playTimer) {
        window.clearInterval(state.playTimer);
        state.playTimer = null;
      }
      renderControls();
    }

    function handlePreflightAction(action) {
      var res = evaluatePreflightAction(action, state);
      state.hitlCard.status = res.status;
      state.hitlCard.lastRefusal = res.allowed ? null : res.reason;

      var cellSrc = getSource("cell3");
      var rel = cellSrc ? computeRelativeBearing(cellSrc) : 35;

      if (action === "button_confirm") {
        emitEvent(EVENT_KINDS.BUTTON, "BTN_CONFIRM_L1");
      } else if (action === "hold") {
        emitEvent(EVENT_KINDS.BUTTON, "BTN_HOLD");
      } else {
        emitEvent(EVENT_KINDS.SOUND, "VOICE_CONFIRM");
      }

      emitCard(
        {
          t: "hitl",
          id: state.hitlCard.cellId,
          lvl: state.hitlCard.lvl,
          st: res.status,
          bearingDeg: rel,
          txt: res.code,
          pl: 0
        },
        res.code
      );

      if (els.hitlFeedback) {
        els.hitlFeedback.className = "hitl-feedback " + (res.allowed ? "ok" : "refused");
        els.hitlFeedback.textContent = res.code + ": " + res.reason;
      }
      renderAll();
    }

    function applyLocalJsonFeed() {
      if (!els.feedTextarea) return;
      var parsed = parseLocalFeedJson(els.feedTextarea.value);
      if (!parsed.ok) {
        els.feedStatus.textContent = parsed.error;
        els.feedStatus.className = "feed-status err";
        return;
      }
      var count = 0;
      for (var i = 0; i < parsed.items.length; i++) {
        var item = parsed.items[i];
        var rawBearing = item.bearingDeg !== undefined && item.bearingDeg !== null ? Number(item.bearingDeg) : NaN;
        var bearing = Number.isFinite(rawBearing) ? rawBearing : state.activeVoiceBearingDeg;
        if (state.formFactor === "strip-table" && bearing !== null) {
          bearing = foldStripBearing(bearing);
        }
        if (item.type === "caption" || item.kind === 1 || item.kind === 2) {
          var captionKind = item.kind === 1 ? KINDS.LIVE : KINDS.FINAL;
          var parsedSpk = parseInt(item.speaker, 10);
          var spkId = clamp(Number.isNaN(parsedSpk) ? 1 : parsedSpk, 0, 6);
          emitCaption(captionKind, spkId, bearing, String(item.text || ""), "LOCAL FEED");
          count++;
        } else if (item.type === "sound") {
          state.soundMarker = { label: String(item.label || "SOUND"), bearingDeg: bearing };
          emitEvent(EVENT_KINDS.SOUND, String(item.label || "SOUND"));
          emitCard({ t: "sound", id: String(item.label || "SOUND"), bearingDeg: bearing, txt: String(item.text || "") }, "FEED SOUND");
          count++;
        } else if (item.type === "spoc") {
          if (item.holder) state.spocHolder = String(item.holder);
          emitCard({ t: "spoc", id: String(state.spocHolder).toUpperCase(), st: "HOLD", txt: String(item.text || ""), pl: 0 }, "FEED SPOC");
          count++;
        } else if (item.type === "change") {
          if (item.verdict) state.changeVerdict = String(item.verdict);
          if (item.seq !== undefined) {
            state.changeSeq = Math.max(1, parseInt(item.seq, 10) || 4);
          }
          emitCard({ t: "change", id: "#" + state.changeSeq, st: String(state.changeVerdict).toUpperCase(), txt: String(item.text || ""), pl: 0 }, "FEED CHANGE");
          count++;
        } else {
          // Generic card
          var card = {
            t: item.t || "followup",
            id: item.id || "FEED",
            lvl: item.lvl,
            st: item.st || "INFO",
            bearingDeg: bearing,
            txt: item.txt || item.text || JSON.stringify(item),
            pl: item.pl !== undefined ? item.pl : state.mode === "mode2" ? 0 : undefined
          };
          if (card.t === "followup") {
            state.followup = { id: card.id, txt: card.txt, dismissed: false };
          } else if (card.t === "hitl") {
            state.mode = "mode2";
            state.hitlCard.cellId = card.id || "CELL-3";
            state.hitlCard.task = card.txt;
            state.hitlCard.status = card.st || "REQ";
          }
          emitCard(card, "LOCAL FEED");
          count++;
        }
      }
      els.feedStatus.textContent = "Applied " + count + " local frame(s). Zero network calls.";
      els.feedStatus.className = "feed-status ok";
      syncControlsFromState();
      renderAll();
    }

    /* ---- Rendering ---- */

    function escapeHtml(s) {
      return String(s || "")
        .replace(/&/g, "&amp;")
        .replace(/</g, "&lt;")
        .replace(/>/g, "&gt;")
        .replace(/"/g, "&quot;");
    }

    function buildOledLinesForCurrentState() {
      if (state.showOledStatus) {
        return formatOledStatusLines(state);
      }
      if (state.mode === "mode2") {
        if (EXCLUSIVE_SPOC_HOLDERS.indexOf(state.spocHolder) !== -1 || state.spocHolder === "integrity_error") {
          return formatOledCaptionLines(
            "[SPOC HOLD] 0 PL/SIL",
            "LOCK:" + state.spocHolder.toUpperCase() + " " + (state.finalCaptions[0] ? state.finalCaptions[0].text : "E-stop hardwired")
          );
        }
        if (state.changeVerdict === "blocked" || state.changeVerdict === "review" || state.changeVerdict === "rejected") {
          return formatOledCaptionLines(
            "[CHG #" + state.changeSeq + "] " + state.changeVerdict.toUpperCase(),
            state.hitlCard.cellId + " REFUSED: confirm change #" + state.changeSeq + " via CLI"
          );
        }
        var cellSrc = getSource("cell3");
        var cellRel = cellSrc ? computeRelativeBearing(cellSrc) : 35;
        if (state.hitlCard && state.hitlCard.status === "REQ") {
          return formatOledCaptionLines(
            state.hitlCard.cellId + " " + arrowFor(cellRel) + " " + formatCompactBearing(cellRel),
            state.hitlCard.lvl + " " + state.hitlCard.task + " [BTN CONFIRM]"
          );
        }
      }
      if (state.soundMarker) {
        var sb = formatCompactBearing(state.soundMarker.bearingDeg);
        var cap = state.liveCaption || state.finalCaptions[0];
        return formatOledCaptionLines(
          "[SND] " + state.soundMarker.label + " " + sb,
          cap ? cap.text : "Ambient marker detected"
        );
      }
      if (state.diagNote && state.presetId === "commissioning_walk" && !state.liveCaption && state.finalCaptions.length === 0) {
        return formatOledCaptionLines("[DIAG] DOA CHECK", state.diagNote);
      }
      var activeCap = state.liveCaption || state.finalCaptions[0];
      if (!activeCap) {
        return formatOledStatusLines(state);
      }
      var hdr = (activeCap.speaker ? activeCap.speaker + " " : "") + (activeCap.bearingDeg !== null ? arrowFor(activeCap.bearingDeg) + " " + formatCompactBearing(activeCap.bearingDeg) : "");
      var body = activeCap.text;
      if (state.mode === "mode1" && state.followup && !state.followup.dismissed && body.length < 42) {
        body = body + " | FU: " + state.followup.txt;
      }
      return formatOledCaptionLines(hdr, body);
    }

    function renderOledScreenHtml(lines, subtitle) {
      var tintClass = state.oledTint === "green" ? "oled-green" : "oled-amber";
      var rowsHtml = lines
        .map(function (ln, idx) {
          return '<div class="oled-row ' + (idx === 0 ? "oled-hdr" : "") + '">' + escapeHtml(ln.padEnd(21, " ")) + "</div>";
        })
        .join("");
      return (
        '<div class="oled-bezel">' +
        '<div class="oled-screen ' + tintClass + '" aria-label="128x64 OLED display">' +
        rowsHtml +
        "</div>" +
        '<div class="oled-caption-bar">' +
        escapeHtml(subtitle) +
        "</div>" +
        "</div>"
      );
    }

    function renderOneEyeViewport() {
      var lines = buildOledLinesForCurrentState();
      var modeTag = state.showOledStatus ? "STATUS PAGE (20s idle fallback)" : "CAPTION MODE (21x4 = 84 chars max)";
      var mode2Note =
        state.mode === "mode2"
          ? '<div class="viewport-pill warn">SPOC: ' +
            escapeHtml(state.spocHolder.toUpperCase()) +
            " | CHG #" +
            escapeHtml(state.changeSeq) +
            ": " +
            escapeHtml(state.changeVerdict.toUpperCase()) +
            " | 0 PL/SIL</div>"
          : '<div class="viewport-pill">' + escapeHtml(state.channelLabel) + "</div>";
      return (
        '<div class="monocle-stage">' +
        '<div class="monocle-optics">' +
        '<div class="monocle-label">0.96" SSD1306 128x64 via 50/50 Beam Splitter</div>' +
        renderOledScreenHtml(lines, modeTag) +
        mode2Note +
        "</div>" +
        "</div>"
      );
    }

    function renderDisplayGlassesViewport() {
      var fov = 45;
      var halfFov = fov / 2;
      var yaw = state.yawDeg;

      // Build compass ticks for visible FOV
      var ticksHtml = "";
      for (var off = -20; off <= 20; off += 10) {
        var pct = ((off + halfFov) / fov) * 100;
        var worldDeg = Math.round(wrap180(yaw + off));
        ticksHtml +=
          '<div class="compass-tick" style="left:' +
          pct.toFixed(1) +
          '%"><span>' +
          (worldDeg > 0 ? "+" : "") +
          worldDeg +
          "</span></div>";
      }

      // Top pinned Mode 2 SPOC / Change banner or Mode 1 Channel strip
      var topBanner = "";
      if (state.mode === "mode2") {
        var spocLocked = EXCLUSIVE_SPOC_HOLDERS.indexOf(state.spocHolder) !== -1 || state.spocHolder === "integrity_error";
        var chgBad = state.changeVerdict === "blocked" || state.changeVerdict === "review" || state.changeVerdict === "rejected";
        topBanner =
          '<div class="hud-top-banners">' +
          '<div class="hud-banner ' +
          (spocLocked ? "danger" : "ok") +
          '">SPOC: ' +
          escapeHtml(state.spocHolder.replace(/_/g, " ").toUpperCase()) +
          (spocLocked ? " ACTIVE (LOCKED)" : " (L1 READY)") +
          "</div>" +
          '<div class="hud-banner ' +
          (chgBad ? "warn" : "ok") +
          '">CHANGE #' +
          escapeHtml(state.changeSeq) +
          ": " +
          escapeHtml(state.changeVerdict.toUpperCase()) +
          "</div>" +
          "</div>";
      } else {
        topBanner =
          '<div class="hud-top-banners">' +
          '<div class="hud-banner ' +
          (state.overlapWarning ? "warn" : "neutral") +
          '">' +
          escapeHtml(state.channelLabel) +
          "</div>" +
          "</div>";
      }

      // Peripheral edge chevrons for off-FOV sources
      var leftChevrons = [];
      var rightChevrons = [];
      for (var i = 0; i < state.sources.length; i++) {
        var s = state.sources[i];
        var rel = computeRelativeBearing(s);
        if (rel < -halfFov) {
          leftChevrons.push(
            '<div class="edge-chevron ' +
              (s.type === "robot" ? "robot" : "") +
              '">&laquo; ' +
              escapeHtml(s.label) +
              " " +
              Math.round(rel) +
              " deg" +
              (Math.abs(rel) > 135 ? " (behind)" : "") +
              "</div>"
          );
        } else if (rel > halfFov) {
          rightChevrons.push(
            '<div class="edge-chevron ' +
              (s.type === "robot" ? "robot" : "") +
              '">' +
              escapeHtml(s.label) +
              " +" +
              Math.round(rel) +
              " deg" +
              (Math.abs(rel) > 135 ? " (behind)" : "") +
              " &raquo;</div>"
          );
        }
      }

      // Upper-right peripheral card slot (keeps center sightline open)
      var peripheralCards = "";
      if (state.soundMarker) {
        peripheralCards +=
          '<div class="hud-card sound-card">' +
          '<div class="hud-card-kicker">AMBIENT SOUND MARKER</div>' +
          '<div class="hud-card-title">' +
          escapeHtml(state.soundMarker.label) +
          " | " +
          escapeHtml(formatBearing(state.soundMarker.bearingDeg)) +
          "</div>" +
          "</div>";
      }
      if (state.mode === "mode1" && state.followup && !state.followup.dismissed) {
        peripheralCards +=
          '<div class="hud-card followup-card">' +
          '<div class="hud-card-kicker">FOLLOW-UP REMINDER</div>' +
          '<div class="hud-card-title">' +
          escapeHtml(state.followup.txt) +
          "</div>" +
          "</div>";
      }
      if (state.mode === "mode1" && state.diagNote && state.presetId === "commissioning_walk") {
        peripheralCards +=
          '<div class="hud-card diag-card">' +
          '<div class="hud-card-kicker">ACOUSTIC COMMISSIONING</div>' +
          '<div class="hud-card-title">' +
          escapeHtml(state.diagNote) +
          "</div>" +
          "</div>";
      }
      if (state.mode === "mode2" && state.hitlCard) {
        var cellSrc = getSource("cell3");
        var cellRel = cellSrc ? computeRelativeBearing(cellSrc) : 35;
        var stClass = state.hitlCard.status === "OK" ? "ok" : state.hitlCard.status === "REQ" ? "warn" : "danger";
        peripheralCards +=
          '<div class="hud-card hitl-card ' +
          stClass +
          '">' +
          '<div class="hud-card-kicker">' +
          escapeHtml(state.hitlCard.cellId) +
          " " +
          escapeHtml(formatBearing(cellRel)) +
          " | " +
          escapeHtml(state.hitlCard.lvl) +
          " PRE-FLIGHT (" +
          escapeHtml(state.hitlCard.status) +
          ")</div>" +
          '<div class="hud-card-title">' +
          escapeHtml(state.hitlCard.task) +
          "</div>" +
          '<div class="hud-card-sub">' +
          state.hitlCard.speedPct +
          "% spd / " +
          state.hitlCard.forcePct +
          "% frc | HiTL confirm required</div>" +
          (state.hitlCard.lastRefusal
            ? '<div class="hud-card-refusal">' + escapeHtml(state.hitlCard.lastRefusal) + "</div>"
            : "") +
          "</div>";
      }

      // Spatial captions positioned near speaker bearing
      var captionsToShow = [];
      if (state.liveCaption) captionsToShow.push(Object.assign({ isLive: true }, state.liveCaption));
      if (state.finalCaptions[0]) captionsToShow.push(Object.assign({ isLive: false }, state.finalCaptions[0]));
      if (state.finalCaptions[1]) captionsToShow.push(Object.assign({ isLive: false, older: true }, state.finalCaptions[1]));

      var captionsHtml = captionsToShow
        .map(function (c, idx) {
          var b = c.bearingDeg !== null && c.bearingDeg !== undefined ? c.bearingDeg : 0;
          var clampedPct = clamp(((b + halfFov) / fov) * 100, 18, 82);
          var color = SPEAKER_COLORS[c.speaker] || SPEAKER_COLORS[0];
          var inCam = Math.abs(b) <= 33;
          var distTag = inCam ? state.activeDistanceM.toFixed(1) + "m" : "sound only";
          var bottomPx = 22 + idx * 54;
          return (
            '<div class="spatial-caption ' +
            (c.isLive ? "live" : "final") +
            (c.older ? " older" : "") +
            '" style="left:' +
            clampedPct.toFixed(1) +
            "%;bottom:" +
            bottomPx +
            "px;border-left-color:" +
            color +
            '">' +
            '<div class="cap-meta" style="color:' +
            color +
            '">' +
            "SPK " +
            escapeHtml(c.speaker) +
            " | " +
            escapeHtml(formatBearing(b)) +
            ' <span class="dist-pill">' +
            distTag +
            "</span>" +
            (c.isLive ? ' <span class="live-dot">LIVE</span>' : "") +
            "</div>" +
            '<div class="cap-text">' +
            escapeHtml(c.text) +
            "</div>" +
            "</div>"
          );
        })
        .join("");

      return (
        '<div class="glasses-fov ' +
        (state.mode === "mode2" ? "factory-bg" : "ambient-bg") +
        '">' +
        '<div class="compass-strip">' +
        '<div class="compass-center-mark">YAW ' +
        (yaw > 0 ? "+" : "") +
        Math.round(yaw) +
        " deg</div>" +
        ticksHtml +
        "</div>" +
        topBanner +
        '<div class="edge-col left">' +
        leftChevrons.join("") +
        "</div>" +
        '<div class="peripheral-slot">' +
        (rightChevrons.length ? '<div class="edge-col-inline">' + rightChevrons.join("") + "</div>" : "") +
        peripheralCards +
        "</div>" +
        '<div class="sightline-reticle" title="Center sightline kept unobstructed">+</div>' +
        captionsHtml +
        (state.mode === "mode2"
          ? '<div class="glasses-safety-bar">0 PL/SIL informational assist | Hardwired ISO 13850 E-stop required</div>'
          : "") +
        "</div>"
      );
    }

    function renderStripTableViewport() {
      var activeSrc = getSource(state.activeSourceId);
      var rawAngle = activeSrc ? wrap180(activeSrc.roomAngle) : 0;
      var folded = foldStripBearing(rawAngle);
      var isRearFolded = Math.abs(rawAngle) > 90;

      // 12 directional LEDs from -90 deg (index 0) to +90 deg (index 11)
      var activeLedIdx = Math.round(((folded + 90) / 180) * 11);
      var ledsHtml = "";
      for (var i = 0; i < 12; i++) {
        var ledAngle = Math.round(-90 + (i / 11) * 180);
        var dist = Math.abs(i - activeLedIdx);
        var cls = dist === 0 ? "led on-strong" : dist === 1 ? "led on-soft" : "led";
        ledsHtml +=
          '<div class="led-slot"><div class="' +
          cls +
          '"></div><span>' +
          (i === 0 ? "-90" : i === 5 || i === 6 ? (i === 5 ? "0" : "") : i === 11 ? "+90" : "") +
          "</span></div>";
      }

      var lines = buildOledLinesForCurrentState();
      return (
        '<div class="strip-stage">' +
        '<div class="strip-hardware">' +
        '<div class="strip-top-row">' +
        '<span class="strip-title">reSpeaker Flex XVF3800 4-Mic Linear Strip (I2C 0x2C)</span>' +
        '<span class="strip-badge ' +
        (isRearFolded ? "warn" : "ok") +
        '">' +
        (isRearFolded
          ? "REAR FOLDED (" + Math.round(rawAngle) + " -> " + Math.round(folded) + " deg)"
          : "LINEAR -90..+90 L/R ONLY (NO IMU)") +
        "</span>" +
        "</div>" +
        '<div class="mic-capsules">' +
        '<div class="mic-cap">MIC 1</div>' +
        '<div class="mic-cap">MIC 2</div>' +
        '<div class="mic-cap">MIC 3</div>' +
        '<div class="mic-cap">MIC 4</div>' +
        "</div>" +
        '<div class="led-bar">' +
        ledsHtml +
        "</div>" +
        "</div>" +
        '<div class="strip-oled-wrap">' +
        renderOledScreenHtml(lines, "Paired 128x64 Table OLED | Voice: " + formatBearing(folded)) +
        "</div>" +
        "</div>"
      );
    }

    function renderViewport() {
      var ff = FORM_FACTORS[state.formFactor];
      if (els.ffMeta) {
        els.ffMeta.textContent = ff.label + " (" + ff.recipe + ") | " + ff.summary;
      }
      if (!els.viewportHost) return;
      if (state.formFactor === "one-eye") {
        els.viewportHost.innerHTML = renderOneEyeViewport();
      } else if (state.formFactor === "strip-table") {
        els.viewportHost.innerHTML = renderStripTableViewport();
      } else {
        els.viewportHost.innerHTML = renderDisplayGlassesViewport();
      }
    }

    function renderRadar() {
      var canvas = els.radarCanvas;
      if (!canvas || !canvas.getContext) return;
      var ctx = canvas.getContext("2d");
      var w = canvas.width;
      var h = canvas.height;
      var cx = w / 2;
      var cy = h / 2;
      var maxR = Math.min(cx, cy) - 24;
      var ff = FORM_FACTORS[state.formFactor];
      var yawRad = ((ff.motion ? state.yawDeg : 0) * Math.PI) / 180;

      ctx.clearRect(0, 0, w, h);

      // Background rings
      ctx.strokeStyle = "#1e293b";
      ctx.lineWidth = 1;
      [0.33, 0.66, 1.0].forEach(function (rFrac) {
        ctx.beginPath();
        ctx.arc(cx, cy, maxR * rFrac, 0, Math.PI * 2);
        ctx.stroke();
      });

      // Crosshairs
      ctx.beginPath();
      ctx.moveTo(cx, cy - maxR);
      ctx.lineTo(cx, cy + maxR);
      ctx.moveTo(cx - maxR, cy);
      ctx.lineTo(cx + maxR, cy);
      ctx.stroke();

      // Strip rear-ambiguity shading
      if (ff.mics === "strip") {
        ctx.fillStyle = "rgba(251, 191, 36, 0.08)";
        ctx.beginPath();
        ctx.arc(cx, cy, maxR, 0, Math.PI);
        ctx.fill();
        ctx.fillStyle = "#fbbf24";
        ctx.font = "10px ui-monospace, monospace";
        ctx.textAlign = "center";
        ctx.fillText("REAR FOLDS TO FRONT", cx, cy + maxR - 14);
      }

      // 66 deg Camera HFOV cone
      if (ff.camera) {
        var halfCam = ((ff.cameraHfovDeg / 2) * Math.PI) / 180;
        var base = -Math.PI / 2 + yawRad;
        ctx.fillStyle = "rgba(56, 189, 248, 0.10)";
        ctx.beginPath();
        ctx.moveTo(cx, cy);
        ctx.arc(cx, cy, maxR, base - halfCam, base + halfCam);
        ctx.closePath();
        ctx.fill();
      }

      // 45 deg Display Glasses FOV wedge
      if (state.formFactor === "display-glasses-pod") {
        var halfFov = ((45 / 2) * Math.PI) / 180;
        var fBase = -Math.PI / 2 + yawRad;
        ctx.strokeStyle = "rgba(74, 222, 128, 0.45)";
        ctx.lineWidth = 1.5;
        ctx.beginPath();
        ctx.moveTo(cx, cy);
        ctx.arc(cx, cy, maxR, fBase - halfFov, fBase + halfFov);
        ctx.closePath();
        ctx.stroke();
      }

      // Cardinal labels
      ctx.fillStyle = "#64748b";
      ctx.font = "10px ui-monospace, monospace";
      ctx.textAlign = "center";
      ctx.fillText("0 deg (FRONT)", cx, 14);
      ctx.fillText("180 (REAR)", cx, h - 6);
      ctx.textAlign = "left";
      ctx.fillText("-90 L", 4, cy + 3);
      ctx.textAlign = "right";
      ctx.fillText("+90 R", w - 4, cy + 3);

      // Wearer head indicator & 4-mic geometry
      ctx.save();
      ctx.translate(cx, cy);
      ctx.rotate(yawRad);
      ctx.fillStyle = "#e2e8f0";
      ctx.beginPath();
      ctx.moveTo(0, -14);
      ctx.lineTo(8, 8);
      ctx.lineTo(0, 4);
      ctx.lineTo(-8, 8);
      ctx.closePath();
      ctx.fill();
      // 4 mic dots
      ctx.fillStyle = "#38bdf8";
      var micPts =
        ff.mics === "strip"
          ? [
              [-15, 0],
              [-5, 0],
              [5, 0],
              [15, 0]
            ]
          : [
              [-11, -7],
              [11, -7],
              [-11, 7],
              [11, 7]
            ];
      micPts.forEach(function (pt) {
        ctx.beginPath();
        ctx.arc(pt[0], pt[1], 2.5, 0, Math.PI * 2);
        ctx.fill();
      });
      ctx.restore();

      // Acoustic sources
      state.sources.forEach(function (src) {
        var angRad = ((src.roomAngle - 90) * Math.PI) / 180;
        var r = clamp(src.distanceM / 5.0, 0.25, 0.92) * maxR;
        var sx = cx + Math.cos(angRad) * r;
        var sy = cy + Math.sin(angRad) * r;
        src._px = sx;
        src._py = sy;

        var isSelected = src.id === state.activeSourceId;
        var color =
          src.type === "robot"
            ? "#f59e0b"
            : src.type === "sound"
            ? "#ef4444"
            : SPEAKER_COLORS[src.speaker] || "#38bdf8";

        if (isSelected) {
          ctx.strokeStyle = color;
          ctx.lineWidth = 2;
          ctx.beginPath();
          ctx.arc(sx, sy, 13, 0, Math.PI * 2);
          ctx.stroke();
        }

        ctx.fillStyle = color;
        ctx.beginPath();
        ctx.arc(sx, sy, 7, 0, Math.PI * 2);
        ctx.fill();

        ctx.fillStyle = "#f8fafc";
        ctx.font = "10px ui-monospace, monospace";
        ctx.textAlign = "center";
        ctx.fillText(src.label, sx, sy - 11);
      });

      // Radar telemetry summary
      var metrics = computeAcousticMetrics(state);
      var activeSrc = getSource(state.activeSourceId);
      var rel = activeSrc ? computeRelativeBearing(activeSrc) : null;
      if (els.radarTelemetry) {
        els.radarTelemetry.innerHTML =
          "<span>Active: <strong>" +
          escapeHtml(activeSrc ? activeSrc.label : "None") +
          "</strong> (" +
          escapeHtml(formatBearing(rel)) +
          ", " +
          (activeSrc ? activeSrc.distanceM.toFixed(1) + "m" : "-") +
          ")</span>" +
          '<span>DOA Match: <strong class="' +
          (metrics.doaPass ? "txt-ok" : "txt-danger") +
          '">' +
          metrics.doaQuality.toFixed(2) +
          "</strong> (min 0.35)</span>" +
          "<span>Front/Rear Delay: <strong>" +
          metrics.frontRearDelaySamples +
          " samp</strong></span>";
      }
    }

    function renderCommissioningReadout() {
      if (!els.commissioningReadout) return;
      var m = computeAcousticMetrics(state);
      els.commissioningReadout.innerHTML =
        '<div class="metric-box"><div class="m-k">Noise Floor</div><div class="m-v ' +
        (m.noiseDba >= 85 ? "txt-danger" : m.noiseDba >= 70 ? "txt-warn" : "txt-ok") +
        '">' +
        m.noiseDba +
        " dBA</div></div>" +
        '<div class="metric-box"><div class="m-k">DOA Quality</div><div class="m-v ' +
        (m.doaPass ? "txt-ok" : "txt-danger") +
        '">' +
        m.doaQuality.toFixed(2) +
        "</div></div>" +
        '<div class="metric-box"><div class="m-k">REAR_OFFSET_SAMPLES</div><div class="m-v">' +
        m.recommendedRearOffset +
        "</div></div>" +
        '<div class="metric-box"><div class="m-k">Room Delay</div><div class="m-v">' +
        m.roomDelayMs +
        " ms</div></div>" +
        '<div class="metric-box"><div class="m-k">Echo Risk</div><div class="m-v">' +
        m.echoRisk +
        "</div></div>" +
        '<div class="metric-box"><div class="m-k">Mics Geometry</div><div class="m-v">' +
        escapeHtml(m.micsMode) +
        "</div></div>";
    }

    function renderInspector() {
      if (!els.inspectorBody) return;
      var tab = state.inspectorTab;
      if (tab === "about") {
        var aboutObj = buildAboutPayload(state.formFactor, state.protocolTier);
        var txt = aboutObj
          ? JSON.stringify(aboutObj, null, 2)
          : "// No About characteristic (simulates older firmware -> host falls back to kinds [1,2,3])";
        var bytes = aboutObj ? utf8Encode(JSON.stringify(aboutObj)) : [];
        els.inspectorBody.innerHTML =
          '<div class="frame-card">' +
          '<div class="frame-hdr">ABOUT (' +
          UUIDS.about +
          ") | READ | " +
          bytes.length +
          " bytes</div>" +
          '<pre class="frame-pre">' +
          escapeHtml(txt) +
          "</pre>" +
          (bytes.length ? '<div class="frame-hex">' + escapeHtml(toHex(bytes)) + "</div>" : "") +
          "</div>";
        return;
      }

      if (tab === "sensors") {
        var sf = state.lastSensorFrame;
        if (!sf) return;
        els.inspectorBody.innerHTML =
          '<div class="frame-card">' +
          '<div class="frame-hdr">SENSORS (' +
          sf.uuid +
          ") | NOTIFY ~10 Hz | " +
          sf.decoded.byteLen +
          " bytes (int16 LE 0.01 deg)</div>" +
          '<div class="frame-hex">' +
          escapeHtml(sf.hex) +
          "</div>" +
          '<pre class="frame-pre">' +
          escapeHtml(JSON.stringify(sf.decoded, null, 2)) +
          "</pre>" +
          "</div>";
        return;
      }

      if (tab === "events") {
        var evs = state.frameLog.filter(function (entry) {
          return entry.frame.characteristic === "EVENTS";
        });
        if (!evs.length) {
          els.inspectorBody.innerHTML =
            '<div class="frame-empty">No on-board events yet. Trigger a Sound Marker or press Button/Voice Confirm.</div>';
          return;
        }
        els.inspectorBody.innerHTML = evs
          .slice(0, 12)
          .map(function (entry) {
            var f = entry.frame;
            return (
              '<div class="frame-card">' +
              '<div class="frame-hdr">' +
              entry.ts +
              " | EVENTS (" +
              f.uuid +
              ") | " +
              f.decoded.eventType +
              " | " +
              f.decoded.byteLen +
              " B</div>" +
              '<div class="frame-hex">' +
              escapeHtml(f.hex) +
              "</div>" +
              '<div class="frame-decode">label: "' +
              escapeHtml(f.decoded.label) +
              '"</div>' +
              "</div>"
            );
          })
          .join("");
        return;
      }

      // Default: CAPTIONS (...0002)
      var caps = state.frameLog.filter(function (entry) {
        return entry.frame.characteristic === "CAPTIONS";
      });
      if (!caps.length) {
        els.inspectorBody.innerHTML = '<div class="frame-empty">No caption frames sent yet. Click Step or a Preset.</div>';
        return;
      }
      els.inspectorBody.innerHTML = caps
        .slice(0, 14)
        .map(function (entry) {
          var f = entry.frame;
          var d = f.decoded;
          return (
            '<div class="frame-card">' +
            '<div class="frame-hdr">' +
            entry.ts +
            " | Kind " +
            d.kind +
            " (" +
            escapeHtml(d.kindName) +
            ") | spk=" +
            d.speaker +
            " | brg=" +
            (d.bearingDeg === null ? "0x80(unk)" : d.bearingDeg + " deg") +
            " | flags=0x0" +
            d.flags +
            " | " +
            d.byteLen +
            " B</div>" +
            '<div class="frame-hex">' +
            escapeHtml(f.hex) +
            "</div>" +
            '<div class="frame-decode">UTF-8: ' +
            escapeHtml(d.payloadUtf8 || "(empty)") +
            "</div>" +
            "</div>"
          );
        })
        .join("");
    }

    function renderControls() {
      els.ffButtons.forEach(function (btn) {
        btn.classList.toggle("active", btn.getAttribute("data-ff") === state.formFactor);
      });
      els.modeButtons.forEach(function (btn) {
        btn.classList.toggle("active", btn.getAttribute("data-mode") === state.mode);
      });
      els.presetButtons.forEach(function (btn) {
        btn.classList.toggle("active", btn.getAttribute("data-preset") === state.presetId);
      });
      els.protoButtons.forEach(function (btn) {
        btn.classList.toggle("active", btn.getAttribute("data-proto") === state.protocolTier);
      });
      els.inspectorTabs.forEach(function (btn) {
        btn.classList.toggle("active", btn.getAttribute("data-itab") === state.inspectorTab);
      });
      if (els.btnPlay) {
        els.btnPlay.textContent = state.playing ? "Pause" : "Play";
      }
      if (els.btnStatusToggle) {
        els.btnStatusToggle.classList.toggle("active", state.showOledStatus);
      }
      if (els.mode1Panel) els.mode1Panel.hidden = state.mode !== "mode1";
      if (els.mode2Panel) els.mode2Panel.hidden = state.mode !== "mode2";
      if (els.mode2Footer) els.mode2Footer.hidden = state.mode !== "mode2";

      var yawLocked = state.formFactor === "strip-table";
      if (els.yawSlider) {
        els.yawSlider.disabled = yawLocked;
        els.yawSlider.value = yawLocked ? 0 : state.yawDeg;
      }
      if (els.yawVal) els.yawVal.textContent = (yawLocked ? "0" : state.yawDeg) + " deg";
      if (els.yawLockNote) els.yawLockNote.hidden = !yawLocked;

      if (els.noiseSlider) els.noiseSlider.value = state.noiseDba;
      if (els.noiseVal) els.noiseVal.textContent = state.noiseDba + " dBA";

      if (els.stepCounter) {
        var p = PRESETS[state.presetId];
        els.stepCounter.textContent = "Step " + (state.stepIndex || p.steps.length) + "/" + p.steps.length;
      }
    }

    function syncControlsFromState() {
      if (els.spocSelect) els.spocSelect.value = state.spocHolder;
      if (els.changeSelect) els.changeSelect.value = state.changeVerdict;
      if (els.trustSelect) els.trustSelect.value = state.trustLevel;
      if (els.hitlFeedback) {
        if (state.hitlCard && state.hitlCard.lastRefusal) {
          els.hitlFeedback.className = "hitl-feedback refused";
          els.hitlFeedback.textContent = state.hitlCard.lastRefusal;
        } else {
          els.hitlFeedback.className = "hitl-feedback";
          els.hitlFeedback.textContent = "Test Button Confirm, Voice Confirm, or Hold against current SPOC / Change Check / dBA rules.";
        }
      }
    }

    function renderAll() {
      renderControls();
      renderViewport();
      renderRadar();
      renderCommissioningReadout();
      renderInspector();
    }

    /* ---- Event Wiring ---- */

    els.ffButtons.forEach(function (btn) {
      btn.addEventListener("click", function () {
        state.formFactor = btn.getAttribute("data-ff");
        if (state.formFactor === "strip-table") state.yawDeg = 0;
        refreshSensorFrame();
        renderAll();
      });
    });

    els.modeButtons.forEach(function (btn) {
      btn.addEventListener("click", function () {
        var m = btn.getAttribute("data-mode");
        if (m !== state.mode) {
          loadPreset(m === "mode1" ? "coffee_shop" : "factory_l1");
        }
      });
    });

    els.presetButtons.forEach(function (btn) {
      btn.addEventListener("click", function () {
        loadPreset(btn.getAttribute("data-preset"));
      });
    });

    els.protoButtons.forEach(function (btn) {
      btn.addEventListener("click", function () {
        state.protocolTier = btn.getAttribute("data-proto");
        renderAll();
      });
    });

    els.inspectorTabs.forEach(function (btn) {
      btn.addEventListener("click", function () {
        state.inspectorTab = btn.getAttribute("data-itab");
        renderAll();
      });
    });

    if (els.btnPlay) {
      els.btnPlay.addEventListener("click", function () {
        if (state.playing) stopPlayback();
        else startPlayback();
      });
    }
    if (els.btnStep) els.btnStep.addEventListener("click", runNextStep);
    if (els.btnClear) {
      els.btnClear.addEventListener("click", function () {
        emitCaption(KINDS.CLEAR, 0, null, "", "CLEAR");
        renderAll();
      });
    }
    if (els.btnStatusToggle) {
      els.btnStatusToggle.addEventListener("click", function () {
        state.showOledStatus = !state.showOledStatus;
        renderAll();
      });
    }
    if (els.btnOledTint) {
      els.btnOledTint.addEventListener("click", function () {
        state.oledTint = state.oledTint === "amber" ? "green" : "amber";
        els.btnOledTint.textContent = "OLED: " + (state.oledTint === "amber" ? "Amber" : "Green");
        renderViewport();
      });
    }
    if (els.mtuSelect) {
      els.mtuSelect.addEventListener("change", function () {
        state.mtu = parseInt(els.mtuSelect.value, 10) || 247;
      });
    }
    if (els.noiseSlider) {
      els.noiseSlider.addEventListener("input", function () {
        state.noiseDba = parseInt(els.noiseSlider.value, 10);
        renderAll();
      });
    }
    if (els.yawSlider) {
      els.yawSlider.addEventListener("input", function () {
        state.yawDeg = parseInt(els.yawSlider.value, 10);
        refreshSensorFrame();
        renderAll();
      });
    }

    els.soundButtons.forEach(function (btn) {
      btn.addEventListener("click", function () {
        var label = btn.getAttribute("data-trigger-sound");
        var bearing = label === "ALARM" ? -115 : label === "DOORBELL" ? 62 : 18;
        var rel = state.formFactor === "strip-table" ? foldStripBearing(bearing) : wrap180(bearing - state.yawDeg);
        state.soundMarker = { label: label, bearingDeg: rel };
        emitEvent(EVENT_KINDS.SOUND, label);
        emitCard({ t: "sound", id: label, bearingDeg: rel, txt: "On-board marker triggered" }, "SOUND " + label);
        renderAll();
      });
    });

    if (els.btnDismissFollowup) {
      els.btnDismissFollowup.addEventListener("click", function () {
        if (state.followup) state.followup.dismissed = true;
        renderAll();
      });
    }
    if (els.btnRestoreFollowup) {
      els.btnRestoreFollowup.addEventListener("click", function () {
        state.followup = { id: "FU-1", txt: "Send Q2 acoustic notes to Sam by 4pm", dismissed: false };
        emitCard({ t: "followup", id: "FU-1", txt: state.followup.txt }, "FOLLOWUP");
        renderAll();
      });
    }

    if (els.spocSelect) {
      els.spocSelect.addEventListener("change", function () {
        state.spocHolder = els.spocSelect.value;
        var locked = EXCLUSIVE_SPOC_HOLDERS.indexOf(state.spocHolder) !== -1 || state.spocHolder === "integrity_error";
        emitCard(
          { t: "spoc", id: state.spocHolder.toUpperCase(), st: locked ? "HOLD" : "READY", txt: "SPOC updated", pl: 0 },
          "SPOC"
        );
        renderAll();
      });
    }
    if (els.changeSelect) {
      els.changeSelect.addEventListener("change", function () {
        state.changeVerdict = els.changeSelect.value;
        emitCard(
          { t: "change", id: "#" + state.changeSeq, st: state.changeVerdict.toUpperCase(), txt: "Change Check verdict", pl: 0 },
          "CHANGE"
        );
        renderAll();
      });
    }
    if (els.trustSelect) {
      els.trustSelect.addEventListener("change", function () {
        state.trustLevel = els.trustSelect.value;
        var tl = TRUST_LEVELS[state.trustLevel];
        if (tl && state.hitlCard) {
          state.hitlCard.lvl = tl.short;
          state.hitlCard.speedPct = tl.speedPct;
          state.hitlCard.forcePct = tl.forcePct;
        }
        renderAll();
      });
    }

    if (els.btnConfirmButton) {
      els.btnConfirmButton.addEventListener("click", function () {
        handlePreflightAction("button_confirm");
      });
    }
    if (els.btnConfirmVoice) {
      els.btnConfirmVoice.addEventListener("click", function () {
        handlePreflightAction("voice_confirm");
      });
    }
    if (els.btnConfirmHold) {
      els.btnConfirmHold.addEventListener("click", function () {
        handlePreflightAction("hold");
      });
    }

    if (els.btnFeedExample) {
      els.btnFeedExample.addEventListener("click", function () {
        if (els.feedTextarea) {
          els.feedTextarea.value = JSON.stringify(EXAMPLE_LOCAL_FEED, null, 2);
          els.feedStatus.textContent = "Loaded example JSON locally. Click Apply Feed.";
          els.feedStatus.className = "feed-status";
        }
      });
    }
    if (els.btnFeedApply) {
      els.btnFeedApply.addEventListener("click", applyLocalJsonFeed);
    }
    if (els.feedFile) {
      els.feedFile.addEventListener("change", function (ev) {
        var file = ev.target.files && ev.target.files[0];
        if (!file) return;
        var reader = new FileReader();
        reader.onload = function () {
          if (els.feedTextarea) els.feedTextarea.value = String(reader.result || "");
          applyLocalJsonFeed();
        };
        reader.readAsText(file);
      });
    }

    /* ---- Interactive 360-deg Radar Pointer Drag ---- */

    if (els.radarCanvas) {
      function radarCoords(ev) {
        var rect = els.radarCanvas.getBoundingClientRect();
        var scaleX = els.radarCanvas.width / rect.width;
        var scaleY = els.radarCanvas.height / rect.height;
        return {
          x: (ev.clientX - rect.left) * scaleX,
          y: (ev.clientY - rect.top) * scaleY
        };
      }

      function moveSourceToPoint(src, pt) {
        var cx = els.radarCanvas.width / 2;
        var cy = els.radarCanvas.height / 2;
        var maxR = Math.min(cx, cy) - 24;
        var dx = pt.x - cx;
        var dy = pt.y - cy;
        var angDeg = Math.round(wrap180((Math.atan2(dy, dx) * 180) / Math.PI + 90));
        var distFrac = clamp(Math.hypot(dx, dy) / maxR, 0.25, 0.95);
        src.roomAngle = angDeg;
        src.distanceM = Number((distFrac * 5.0).toFixed(1));
        refreshSensorFrame();
        if (state.liveCaption && src.type === "speaker" && state.liveCaption.speaker === src.speaker) {
          state.liveCaption.bearingDeg = computeRelativeBearing(src);
        }
        if (state.finalCaptions[0] && src.type === "speaker" && state.finalCaptions[0].speaker === src.speaker) {
          state.finalCaptions[0].bearingDeg = computeRelativeBearing(src);
        }
        renderAll();
      }

      els.radarCanvas.addEventListener("pointerdown", function (ev) {
        var pt = radarCoords(ev);
        var hit = null;
        for (var i = 0; i < state.sources.length; i++) {
          var s = state.sources[i];
          if (s._px !== undefined && Math.hypot(pt.x - s._px, pt.y - s._py) <= 16) {
            hit = s;
            break;
          }
        }
        if (hit) {
          state.activeSourceId = hit.id;
          state.draggingSourceId = hit.id;
          els.radarCanvas.setPointerCapture(ev.pointerId);
          refreshSensorFrame();
          renderAll();
        } else {
          var current = getSource(state.activeSourceId);
          if (current) {
            state.draggingSourceId = current.id;
            moveSourceToPoint(current, pt);
          }
        }
      });

      els.radarCanvas.addEventListener("pointermove", function (ev) {
        if (!state.draggingSourceId) return;
        var src = getSource(state.draggingSourceId);
        if (src) moveSourceToPoint(src, radarCoords(ev));
      });

      window.addEventListener("pointerup", function () {
        state.draggingSourceId = null;
      });
    }

    // Boot default preset
    loadPreset("coffee_shop");
  }

  if (typeof document !== "undefined") {
    if (document.readyState === "loading") {
      document.addEventListener("DOMContentLoaded", initBrowserApp);
    } else {
      initBrowserApp();
    }
  }
})(typeof window !== "undefined" ? window : globalThis);
