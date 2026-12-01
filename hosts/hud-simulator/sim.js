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

  var DEFAULT_IPD_M = 0.064;

  var FORM_FACTORS = {
    "one-eye": {
      id: "one-eye",
      label: "One-Eye Monocle OLED",
      recipe: "recipes/one-eye",
      screen: [128, 64],
      motion: true,
      mics: "corners",
      camera: true,
      fovDeg: 24,
      hfovDeg: 24,
      vfovDeg: 12,
      cameraHfovDeg: 66,
      ai: ["voice-direction", "face-distance"],
      summary: "128x64 monochrome OLED (~24x12 deg, 21x5 chars), 4-mic corners (360 deg), IMU, camera"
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
      hfovDeg: 45,
      vfovDeg: 26,
      cameraHfovDeg: 66,
      ai: ["voice-direction", "face-distance"],
      summary: "1080p see-through overlay (~45x26 deg FOV) + 4-mic sensor pod, IMU, optional camera"
    },
    "android-xr-dual": {
      id: "android-xr-dual",
      label: "Android XR Dual",
      recipe: "android-xr-dual",
      screen: [1920, 1080],
      stereo: true,
      xr: "android-xr-dual",
      ipdM: DEFAULT_IPD_M,
      motion: true,
      mics: "corners",
      camera: true,
      fovDeg: 54,
      hfovDeg: 54,
      vfovDeg: 32,
      cameraHfovDeg: 78,
      ai: ["voice-direction", "face-distance"],
      summary: "Dual-eye stereo XR (~54x32 deg FOV, 1920x1080/eye, 64mm IPD parallax), 4-mic corners, IMU"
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
      hfovDeg: 180,
      vfovDeg: 45,
      cameraHfovDeg: 0,
      ai: ["voice-direction"],
      summary: "XVF3800 4-mic linear strip (-90..+90 folded, 180 deg arc) + 12 LEDs + 128x64 OLED, no IMU"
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

  function degToRad(deg) {
    return (deg * Math.PI) / 180;
  }

  function radToDeg(rad) {
    return (rad * 180) / Math.PI;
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

  /* ---- 3D Head Geometry, Camera Projection & Stereo Parallax Math ----
   * World frame (origin at wearer head):
   *   +X = world right (+90 deg azimuth)
   *   +Y = world up    (+90 deg elevation)
   *   +Z = world front (0 deg azimuth, 0 deg elevation)
   * Head pose sign conventions:
   *   +yawDeg   = head turns right (+Z toward +X)
   *   +pitchDeg = head tilts up    (+Z toward +Y)
   *   +rollDeg  = right ear tilts down (+X toward -Y; horizon tilts counter-clockwise)
   */

  function sphericalToWorld(azimuthDeg, elevationDeg, distanceM) {
    var az = degToRad(azimuthDeg || 0);
    var el = degToRad(elevationDeg || 0);
    var d = distanceM !== undefined && distanceM !== null ? distanceM : 2.0;
    var horiz = d * Math.cos(el);
    return {
      x: horiz * Math.sin(az),
      y: d * Math.sin(el),
      z: horiz * Math.cos(az)
    };
  }

  function headLocalToWorld(vec, yawDeg, pitchDeg, rollDeg) {
    var r = degToRad(rollDeg || 0);
    var p = degToRad(pitchDeg || 0);
    var y = degToRad(yawDeg || 0);

    // 1. Roll around local +Z (right ear down: +X toward -Y, +Y toward +X)
    var cr = Math.cos(r);
    var sr = Math.sin(r);
    var x1 = vec.x * cr + vec.y * sr;
    var y1 = -vec.x * sr + vec.y * cr;
    var z1 = vec.z;

    // 2. Pitch around local +X (nose up: +Z toward +Y)
    var cp = Math.cos(p);
    var sp = Math.sin(p);
    var x2 = x1;
    var y2 = y1 * cp + z1 * sp;
    var z2 = -y1 * sp + z1 * cp;

    // 3. Yaw around world +Y (turn right: +Z toward +X)
    var cy = Math.cos(y);
    var sy = Math.sin(y);
    return {
      x: x2 * cy + z2 * sy,
      y: y2,
      z: -x2 * sy + z2 * cy
    };
  }

  function worldToHeadLocal(vec, yawDeg, pitchDeg, rollDeg) {
    var y = degToRad(-(yawDeg || 0));
    var p = degToRad(-(pitchDeg || 0));
    var r = degToRad(-(rollDeg || 0));

    // Inverse order: Y(-yaw), then P(-pitch), then R(-roll)
    var cy = Math.cos(y);
    var sy = Math.sin(y);
    var x1 = vec.x * cy + vec.z * sy;
    var y1 = vec.y;
    var z1 = -vec.x * sy + vec.z * cy;

    var cp = Math.cos(p);
    var sp = Math.sin(p);
    var x2 = x1;
    var y2 = y1 * cp + z1 * sp;
    var z2 = -y1 * sp + z1 * cp;

    var cr = Math.cos(r);
    var sr = Math.sin(r);
    return {
      x: x2 * cr + y2 * sr,
      y: -x2 * sr + y2 * cr,
      z: z2
    };
  }

  function sanitizeHeadPoseForFormFactor(formFactorId, pose) {
    var ff = FORM_FACTORS[formFactorId] || FORM_FACTORS["display-glasses-pod"];
    if (!ff.motion) {
      return { yawDeg: 0, pitchDeg: 0, rollDeg: 0 };
    }
    var p = pose || {};
    return {
      yawDeg: clamp(wrap180(Number(p.yawDeg) || 0), -180, 180),
      pitchDeg: clamp(Number(p.pitchDeg) || 0, -45, 45),
      rollDeg: clamp(Number(p.rollDeg) || 0, -30, 30)
    };
  }

  function normalizeWorldPoint(pt) {
    if (!pt) return { x: 0, y: 0, z: 2.0 };
    if (pt.x !== undefined && pt.y !== undefined && pt.z !== undefined) {
      return { x: Number(pt.x), y: Number(pt.y), z: Number(pt.z) };
    }
    var az = pt.azimuthDeg !== undefined ? pt.azimuthDeg : pt.roomAngle !== undefined ? pt.roomAngle : 0;
    var el = pt.elevationDeg !== undefined ? pt.elevationDeg : 0;
    var dist = pt.distanceM !== undefined ? pt.distanceM : pt.distanceCm !== undefined ? pt.distanceCm / 100 : 2.0;
    return sphericalToWorld(az, el, dist);
  }

  function projectWorldToCamera(worldPt, headPose, fovOpts) {
    var w = normalizeWorldPoint(worldPt);
    var pose = headPose || { yawDeg: 0, pitchDeg: 0, rollDeg: 0 };
    var opts = fovOpts || {};
    var ff = opts.formFactor ? FORM_FACTORS[opts.formFactor] : null;
    var hfovDeg = opts.hfovDeg || (ff ? ff.hfovDeg : 45);
    var vfovDeg = opts.vfovDeg || (ff ? ff.vfovDeg : 26);
    var effPose = opts.formFactor ? sanitizeHeadPoseForFormFactor(opts.formFactor, pose) : pose;

    var cam = worldToHeadLocal(w, effPose.yawDeg || 0, effPose.pitchDeg || 0, effPose.rollDeg || 0);
    var dist = Math.hypot(cam.x, cam.y, cam.z);
    var azDeg = radToDeg(Math.atan2(cam.x, cam.z));
    var elDeg = radToDeg(Math.atan2(cam.y, Math.hypot(cam.x, cam.z)));
    var inFront = cam.z > 0.05;

    var ndcX;
    var ndcY;
    var screenX;
    var screenY;
    var inFov;

    if (hfovDeg >= 175) {
      // Flat 180 deg table-top linear bar sensing arc (-90..+90 front)
      ndcX = clamp(azDeg / 90, -2, 2);
      ndcY = clamp(elDeg / (vfovDeg / 2), -2, 2);
      screenX = 50 + ndcX * 50;
      screenY = 50 - ndcY * 50;
      inFov = cam.z >= -0.001 && Math.abs(azDeg) <= 90.001 && Math.abs(elDeg) <= vfovDeg / 2 + 0.001;
    } else {
      var tanH = Math.tan(degToRad(hfovDeg / 2));
      var tanV = Math.tan(degToRad(vfovDeg / 2));
      if (inFront) {
        ndcX = (cam.x / cam.z) / tanH;
        ndcY = (cam.y / cam.z) / tanV;
        screenX = 50 + ndcX * 50;
        screenY = 50 - ndcY * 50;
        inFov = Math.abs(ndcX) <= 1.0 && Math.abs(ndcY) <= 1.0;
      } else {
        ndcX = cam.x >= 0 ? 2.0 : -2.0;
        ndcY = cam.y >= 0 ? 2.0 : -2.0;
        screenX = cam.x >= 0 ? 150 : -50;
        screenY = cam.y >= 0 ? -50 : 150;
        inFov = false;
      }
    }

    return {
      cam: cam,
      dist: dist,
      azDeg: azDeg,
      elDeg: elDeg,
      inFront: inFront,
      ndcX: ndcX,
      ndcY: ndcY,
      screenX: screenX,
      screenY: screenY,
      inFov: inFov
    };
  }

  function isInFov(worldPt, headPose, formFactorId) {
    var ff = FORM_FACTORS[formFactorId] || FORM_FACTORS["display-glasses-pod"];
    return projectWorldToCamera(worldPt, headPose, {
      formFactor: ff.id,
      hfovDeg: ff.hfovDeg,
      vfovDeg: ff.vfovDeg
    }).inFov;
  }

  function computeStereoProjection(worldPt, headPose, opts) {
    var o = opts || {};
    var ff = FORM_FACTORS[o.formFactor || "android-xr-dual"] || FORM_FACTORS["android-xr-dual"];
    var hfovDeg = o.hfovDeg || ff.hfovDeg || 54;
    var vfovDeg = o.vfovDeg || ff.vfovDeg || 32;
    var ipdM = o.ipdM !== undefined ? o.ipdM : ff.ipdM || DEFAULT_IPD_M;
    var halfIpd = ipdM / 2;

    var w = normalizeWorldPoint(worldPt);
    var pose = sanitizeHeadPoseForFormFactor(ff.id, headPose);
    var cam = worldToHeadLocal(w, pose.yawDeg, pose.pitchDeg, pose.rollDeg);
    var inFront = cam.z > 0.05;
    var tanH = Math.tan(degToRad(hfovDeg / 2));
    var tanV = Math.tan(degToRad(vfovDeg / 2));

    var camL = { x: cam.x + halfIpd, y: cam.y, z: cam.z };
    var camR = { x: cam.x - halfIpd, y: cam.y, z: cam.z };

    var leftNdcX = inFront ? (camL.x / camL.z) / tanH : cam.x >= 0 ? 2 : -2;
    var rightNdcX = inFront ? (camR.x / camR.z) / tanH : cam.x >= 0 ? 2 : -2;
    var ndcY = inFront ? (cam.y / cam.z) / tanV : cam.y >= 0 ? 2 : -2;

    var leftX = 50 + leftNdcX * 50;
    var rightX = 50 + rightNdcX * 50;
    var screenY = 50 - ndcY * 50;

    var leftInFov = inFront && Math.abs(leftNdcX) <= 1.0 && Math.abs(ndcY) <= 1.0;
    var rightInFov = inFront && Math.abs(rightNdcX) <= 1.0 && Math.abs(ndcY) <= 1.0;
    var disparityPct = inFront ? leftX - rightX : 0;
    var disparityDeg = inFront ? radToDeg(Math.atan2(camL.x, camL.z) - Math.atan2(camR.x, camR.z)) : 0;

    return {
      cam: cam,
      inFront: inFront,
      leftX: leftX,
      rightX: rightX,
      leftY: screenY,
      rightY: screenY,
      leftNdcX: leftNdcX,
      rightNdcX: rightNdcX,
      ndcY: ndcY,
      leftInFov: leftInFov,
      rightInFov: rightInFov,
      inFov: leftInFov || rightInFov,
      disparityPct: disparityPct,
      disparityDeg: disparityDeg,
      azDeg: radToDeg(Math.atan2(cam.x, cam.z)),
      elDeg: radToDeg(Math.atan2(cam.y, Math.hypot(cam.x, cam.z))),
      distM: Math.hypot(cam.x, cam.y, cam.z)
    };
  }

  function summarizeFovTargets(sources, headPose, formFactorId) {
    var ff = FORM_FACTORS[formFactorId] || FORM_FACTORS["display-glasses-pod"];
    var inView = [];
    var offFov = [];
    var list = sources || [];
    for (var i = 0; i < list.length; i++) {
      var s = list[i];
      var proj = projectWorldToCamera(s, headPose, {
        formFactor: ff.id,
        hfovDeg: ff.hfovDeg,
        vfovDeg: ff.vfovDeg
      });
      var azRound = Math.round(wrap180(proj.azDeg));
      var azStr = (azRound > 0 ? "+" : "") + azRound + " deg";
      var distStr = Number(s.distanceM || proj.dist || 0).toFixed(1) + "m";
      var entry = {
        id: s.id,
        label: s.label,
        azDeg: proj.azDeg,
        elDeg: proj.elDeg,
        distanceM: s.distanceM || proj.dist,
        inFov: proj.inFov,
        summary: proj.inFov ? s.label + " (" + azStr + ", " + distStr + ")" : s.label + " (" + azStr + ")"
      };
      if (proj.inFov) inView.push(entry);
      else offFov.push(entry);
    }
    var inStr = inView.length
      ? inView
          .map(function (e) {
            return e.summary;
          })
          .join(", ")
      : "(none)";
    var offStr = offFov.length
      ? offFov
          .map(function (e) {
            return e.summary;
          })
          .join(", ")
      : "(none)";
    return {
      inView: inView,
      offFov: offFov,
      inViewText: inStr,
      offFovText: offStr,
      text: "In View: " + inStr + " | Off-FOV: " + offStr
    };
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
    var about = {
      link: 1,
      firmware: "0.4.0",
      screen: ff.screen,
      motion: ff.motion,
      mics: ff.mics,
      camera: ff.camera,
      kinds: kinds,
      ai: ff.ai.slice()
    };
    if (ff.stereo) about.stereo = true;
    if (ff.xr) about.xr = ff.xr;
    return about;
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
      case "demo":
        return "[DEMO] " + (card.id || "STEP") + " " + (card.txt || "");
      case "hri":
        return "[HRI " + (card.id || "ARM") + "] " + (card.txt || "");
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
      return encodeCaptionFrames(KINDS.FINAL, 0, null, tagText, mtu);
    }
    return encodeCaptionFrames(KINDS.NOTE, 0, null, tagText, mtu);
  }

  function encodeSensorReport(opts) {
    var o = opts || {};
    var pose = o.formFactor
      ? sanitizeHeadPoseForFormFactor(o.formFactor, o)
      : { yawDeg: o.yawDeg || 0, pitchDeg: o.pitchDeg || 0, rollDeg: o.rollDeg || 0 };
    var hasCamera = Boolean(o.hasCamera);
    var len = hasCamera ? 12 : 8;
    var buf = new Array(len).fill(0);
    putInt16LE(buf, 0, pose.yawDeg * 100);
    putInt16LE(buf, 2, pose.pitchDeg * 100);
    putInt16LE(buf, 4, pose.rollDeg * 100);
    if (o.voiceBearingDeg === null || o.voiceBearingDeg === undefined || Number.isNaN(o.voiceBearingDeg)) {
      buf[6] = 0xff;
      buf[7] = 0x7f;
    } else {
      putInt16LE(buf, 6, wrap180(o.voiceBearingDeg) * 100);
    }
    if (hasCamera) {
      if (o.elevationDeg === null || o.elevationDeg === undefined || Number.isNaN(o.elevationDeg)) {
        buf[8] = 0xff;
        buf[9] = 0x7f;
      } else {
        putInt16LE(buf, 8, o.elevationDeg * 100);
      }
      putUint16LE(buf, 10, o.distanceCm || 0);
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

  /* ---- Data-Driven SCENES Registry (8 Built-in 1-Click Scenes) ---- */

  var SCENES = {
    coffee_shop: {
      id: "coffee_shop",
      name: "Noisy Coffee Shop",
      category: "core",
      mode: "mode1",
      noiseDba: 74,
      echoLevel: "MODERATE",
      rearOffsetSamples: 0,
      yawDeg: 0,
      pitchDeg: 0,
      rollDeg: 0,
      channelLabel: "CH: Table | Turn: SPK 2",
      overlapWarning: true,
      followup: { id: "FU-1", txt: "Send Q2 acoustic notes to Sam by 4pm", dismissed: false },
      sources: [
        { id: "spk1", type: "speaker", speaker: 1, label: "SPK 1", roomAngle: -22, distanceM: 1.3, elevationDeg: 4, active: true },
        { id: "spk2", type: "speaker", speaker: 2, label: "SPK 2", roomAngle: 20, distanceM: 1.7, elevationDeg: 2, active: false },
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
      category: "core",
      mode: "mode1",
      noiseDba: 62,
      echoLevel: "MODERATE",
      rearOffsetSamples: 2,
      yawDeg: 0,
      pitchDeg: 0,
      rollDeg: 0,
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
      category: "factory",
      mode: "mode2",
      noiseDba: 87,
      echoLevel: "HIGH",
      rearOffsetSamples: 0,
      yawDeg: 0,
      pitchDeg: 0,
      rollDeg: 0,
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
        { id: "coworker1", type: "speaker", speaker: 1, label: "SPK 1 (Coworker)", roomAngle: -20, distanceM: 1.9, elevationDeg: 2, active: true },
        { id: "cell3", type: "robot", speaker: 0, label: "CELL-3", roomAngle: 22, distanceM: 2.8, elevationDeg: -4, active: false },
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
      category: "factory",
      mode: "mode2",
      noiseDba: 88,
      echoLevel: "HIGH",
      rearOffsetSamples: 0,
      yawDeg: 0,
      pitchDeg: 0,
      rollDeg: 0,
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
        { id: "coworker1", type: "speaker", speaker: 1, label: "SPK 1 (Tech)", roomAngle: -28, distanceM: 1.7, elevationDeg: 1, active: true },
        { id: "cell3", type: "robot", speaker: 0, label: "CELL-3", roomAngle: 24, distanceM: 2.5, elevationDeg: -3, active: false }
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
      category: "factory",
      mode: "mode2",
      noiseDba: 86,
      echoLevel: "HIGH",
      rearOffsetSamples: 0,
      yawDeg: 0,
      pitchDeg: 0,
      rollDeg: 0,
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
        { id: "coworker1", type: "speaker", speaker: 1, label: "SPK 1 (Line Lead)", roomAngle: -30, distanceM: 2.0, elevationDeg: 2, active: true },
        { id: "cell3", type: "robot", speaker: 0, label: "CELL-3", roomAngle: 25, distanceM: 2.9, elevationDeg: -2, active: false }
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
    },

    hri_handoff: {
      id: "hri_handoff",
      name: "Human-Robot Handoff (HRI)",
      category: "hri",
      mode: "mode2",
      noiseDba: 78,
      echoLevel: "MODERATE",
      rearOffsetSamples: 0,
      yawDeg: 0,
      pitchDeg: 0,
      rollDeg: 0,
      spocHolder: "ai_planner",
      changeSeq: 6,
      changeVerdict: "confirmed",
      trustLevel: "L1_ATOMIC_ASSIST",
      hriState: {
        armId: "ARM-1",
        intent: "ARM-1: offering part (bracket B12)",
        handoffPhase: "OFFERING"
      },
      hitlCard: {
        cellId: "ARM-1",
        task: "handoff_part (bracket B12 -> operator)",
        lvl: "L1",
        speedPct: 30,
        forcePct: 50,
        status: "REQ",
        lastRefusal: null
      },
      sources: [
        { id: "partner1", type: "speaker", speaker: 1, label: "SPK 1 (Partner)", roomAngle: -24, distanceM: 1.6, elevationDeg: 3, active: true },
        { id: "arm1", type: "robot", speaker: 0, label: "ARM-1", roomAngle: 18, distanceM: 1.9, elevationDeg: -5, active: false },
        { id: "lead2", type: "speaker", speaker: 2, label: "SPK 2 (Lead)", roomAngle: 122, distanceM: 3.0, elevationDeg: 2, active: false }
      ],
      steps: [
        {
          kind: KINDS.FINAL,
          sourceId: "partner1",
          speaker: 1,
          text: "Fixture pins are seated. Ready for ARM-1 to offer the bracket."
        },
        {
          kind: "hri",
          sourceId: "arm1",
          armId: "ARM-1",
          intent: "ARM-1: offering part (bracket B12)",
          handoffPhase: "OFFERING",
          text: "ARM-1: offering part | SPOC ai_planner | 0 PL/SIL"
        },
        {
          kind: KINDS.LIVE,
          sourceId: "partner1",
          speaker: 1,
          text: "Got a clean grip on the flange, ready to release..."
        },
        {
          kind: "hitl",
          sourceId: "arm1",
          cellId: "ARM-1",
          lvl: "L1",
          st: "REQ",
          text: "ARM-1: release_grip after operator confirm (0 PL/SIL)"
        }
      ]
    },

    demo_capture: {
      id: "demo_capture",
      name: "Robot Training / Demo Capture",
      category: "hri",
      mode: "mode1",
      noiseDba: 60,
      echoLevel: "LOW",
      rearOffsetSamples: 0,
      yawDeg: 0,
      pitchDeg: -4,
      rollDeg: 0,
      channelLabel: "DEMO CAPTURE | EPISODE #14 | step 3/5: align_peg",
      privacyPill: "PRIVACY: Camera-less BLE link | 0 video frames transmitted",
      overlapWarning: false,
      demoCard: {
        episode: "EPISODE #14",
        stepLabel: "step 3/5: align_peg",
        note: "Voice-annotated teleop demo | angles & labels only"
      },
      followup: { id: "DEMO-14", txt: "Tag EPISODE #14 peg chamfer note before export", dismissed: false },
      sources: [
        { id: "trainer1", type: "speaker", speaker: 1, label: "SPK 1 (Trainer)", roomAngle: -20, distanceM: 1.4, elevationDeg: 3, active: true },
        { id: "bench_arm", type: "robot", speaker: 0, label: "BENCH-ARM", roomAngle: 14, distanceM: 1.7, elevationDeg: -8, active: false },
        { id: "obs2", type: "speaker", speaker: 2, label: "SPK 2 (Observer)", roomAngle: 76, distanceM: 2.5, elevationDeg: 2, active: false }
      ],
      steps: [
        {
          kind: "demo",
          sourceId: "bench_arm",
          episode: "EPISODE #14",
          stepLabel: "step 3/5: align_peg",
          text: "EPISODE #14 | step 3/5: align_peg | voice annotation active"
        },
        {
          kind: KINDS.LIVE,
          sourceId: "trainer1",
          speaker: 1,
          text: "Approaching chamfer at 15 degrees, pausing before insertion..."
        },
        {
          kind: KINDS.FINAL,
          sourceId: "trainer1",
          speaker: 1,
          text: "Marker: peg aligned flush with fixture bore, applying gentle seat."
        },
        {
          kind: "demo",
          sourceId: "bench_arm",
          episode: "EPISODE #14",
          stepLabel: "step 4/5: seat_peg",
          text: "EPISODE #14 | step 4/5: seat_peg | privacy mode ON (0 frames)"
        },
        {
          kind: KINDS.FINAL,
          sourceId: "obs2",
          speaker: 2,
          text: "Clean wrist angle on that run, keep this episode in the golden set."
        }
      ]
    },

    sim_preflight: {
      id: "sim_preflight",
      name: "Sim Robot Task Pre-Flight",
      category: "sim",
      mode: "mode2",
      noiseDba: 64,
      echoLevel: "LOW",
      rearOffsetSamples: 0,
      yawDeg: 0,
      pitchDeg: -3,
      rollDeg: 0,
      spocHolder: "ai_planner",
      changeSeq: 7,
      changeVerdict: "confirmed",
      trustLevel: "L1_ATOMIC_ASSIST",
      simModeBanner: "SIM MODE | ENV-0.2 OK | 0 PL/SIL",
      hitlCard: {
        cellId: "SIM-UR5E",
        task: "pick_tray -> inspect (bounded dry-run)",
        lvl: "L1",
        speedPct: 30,
        forcePct: 50,
        status: "REQ",
        lastRefusal: null
      },
      sources: [
        { id: "sim_ur5e", type: "robot", speaker: 0, label: "SIM-UR5E", roomAngle: 12, distanceM: 2.2, elevationDeg: -5, active: true },
        { id: "sim_eng", type: "speaker", speaker: 1, label: "SPK 1 (Sim Eng)", roomAngle: -28, distanceM: 1.8, elevationDeg: 2, active: false },
        { id: "env_gate", type: "sound", speaker: 0, label: "ENV-GATE", roomAngle: 56, distanceM: 3.1, elevationDeg: 5, active: false }
      ],
      steps: [
        {
          kind: "hitl",
          sourceId: "sim_ur5e",
          cellId: "SIM-UR5E",
          lvl: "L1",
          st: "REQ",
          text: "SIM dry-run pick_tray -> inspect | robot-gate ALLOW preview"
        },
        {
          kind: KINDS.FINAL,
          sourceId: "sim_eng",
          speaker: 1,
          text: "Envelope ENV-0.2 bounds look tight in sim. Run dry-run pre-flight check?"
        },
        {
          kind: KINDS.LIVE,
          sourceId: "sim_eng",
          speaker: 1,
          text: "Verifying zero collision margin before any physical cell unlock..."
        },
        {
          kind: KINDS.FINAL,
          sourceId: "sim_eng",
          speaker: 1,
          text: "Dry-run preview clear; toggle SPOC or Change Check to test DENY."
        }
      ]
    }
  };

  var PRESETS = SCENES;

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
    DEFAULT_IPD_M: DEFAULT_IPD_M,
    FORM_FACTORS: FORM_FACTORS,
    TRUST_LEVELS: TRUST_LEVELS,
    SAFETY_FOOTER: SAFETY_FOOTER,
    SCENES: SCENES,
    PRESETS: PRESETS,
    EXAMPLE_LOCAL_FEED: EXAMPLE_LOCAL_FEED,
    wrap180: wrap180,
    clamp: clamp,
    arrowFor: arrowFor,
    foldStripBearing: foldStripBearing,
    formatBearing: formatBearing,
    sphericalToWorld: sphericalToWorld,
    headLocalToWorld: headLocalToWorld,
    worldToHeadLocal: worldToHeadLocal,
    sanitizeHeadPoseForFormFactor: sanitizeHeadPoseForFormFactor,
    projectWorldToCamera: projectWorldToCamera,
    isInFov: isInFov,
    computeStereoProjection: computeStereoProjection,
    summarizeFovTargets: summarizeFovTargets,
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
      xrViewMode: "stereo",
      mode: "mode1",
      protocolTier: "rich128",
      mtu: 247,
      oledTint: "amber",
      showOledStatus: false,
      presetId: "coffee_shop",
      playing: false,
      autoLook: false,
      stepIndex: 0,
      noiseDba: 74,
      echoLevel: "MODERATE",
      rearOffsetSamples: 0,
      yawDeg: 0,
      pitchDeg: 0,
      rollDeg: 0,
      activeSourceId: "spk1",
      activeVoiceBearingDeg: -22,
      activeDistanceM: 1.3,
      activeElevationDeg: 4,
      liveCaption: null,
      finalCaptions: [],
      lastCaptionTs: Date.now(),
      soundMarker: null,
      channelLabel: "CH: Table | Turn: SPK 2",
      privacyPill: null,
      simModeBanner: null,
      demoCard: null,
      hriState: null,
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
      draggingSourceId: null,
      headDrag: null,
      lookAnim: null,
      rafId: null,
      pulsePhase: 0,
      autoLookTargetIdx: 0,
      autoLookDwellMs: 0,
      lastRafTs: 0
    };

    var els = {
      ffButtons: document.querySelectorAll("[data-ff]"),
      modeButtons: document.querySelectorAll("[data-mode]"),
      presetButtons: document.querySelectorAll("[data-preset]"),
      protoButtons: document.querySelectorAll("[data-proto]"),
      inspectorTabs: document.querySelectorAll("[data-itab]"),
      xrViewControls: document.getElementById("xr-view-controls"),
      xrViewButtons: document.querySelectorAll("[data-xr-view]"),
      btnPlay: document.getElementById("btn-play"),
      btnStep: document.getElementById("btn-step"),
      btnClear: document.getElementById("btn-clear"),
      btnStatusToggle: document.getElementById("btn-oled-status"),
      btnOledTint: document.getElementById("btn-oled-tint"),
      btnCenterHead: document.getElementById("btn-center-head"),
      btnAutoLook: document.getElementById("btn-auto-look"),
      mtuSelect: document.getElementById("mtu-select"),
      noiseSlider: document.getElementById("noise-slider"),
      noiseVal: document.getElementById("noise-val"),
      yawSlider: document.getElementById("yaw-slider"),
      yawVal: document.getElementById("yaw-val"),
      pitchSlider: document.getElementById("pitch-slider"),
      pitchVal: document.getElementById("pitch-val"),
      rollSlider: document.getElementById("roll-slider"),
      rollVal: document.getElementById("roll-val"),
      yawLockNote: document.getElementById("yaw-lock-note"),
      viewportHost: document.getElementById("hardware-viewport"),
      ffMeta: document.getElementById("ff-meta"),
      head3dCanvas: document.getElementById("head-3d-canvas"),
      head3dReadout: document.getElementById("head3d-readout"),
      radarCanvas: document.getElementById("doa-radar"),
      radarTelemetry: document.getElementById("radar-telemetry"),
      radarLegend: document.getElementById("radar-legend"),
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

    function getSourceBySpeaker(speakerNum) {
      for (var i = 0; i < state.sources.length; i++) {
        if (state.sources[i].type === "speaker" && state.sources[i].speaker === speakerNum) {
          return state.sources[i];
        }
      }
      return null;
    }

    function getPrimaryRobotSource() {
      for (var i = 0; i < state.sources.length; i++) {
        if (state.sources[i].type === "robot") return state.sources[i];
      }
      return getSource("cell3");
    }

    function getCurrentPose() {
      return sanitizeHeadPoseForFormFactor(state.formFactor, {
        yawDeg: state.yawDeg,
        pitchDeg: state.pitchDeg,
        rollDeg: state.rollDeg
      });
    }

    function computeRelativeBearing(source) {
      if (!source) return null;
      var pose = getCurrentPose();
      var rel = wrap180(source.roomAngle - pose.yawDeg);
      if (state.formFactor === "strip-table") {
        return foldStripBearing(rel);
      }
      return rel;
    }

    function resolveCaptionWorldTarget(cap) {
      if (!cap) return { roomAngle: 0, elevationDeg: 0, distanceM: 1.8 };
      var src = cap.sourceId ? getSource(cap.sourceId) : null;
      if (src) {
        return {
          roomAngle: src.roomAngle,
          elevationDeg: src.elevationDeg || 0,
          distanceM: src.distanceM || 1.8
        };
      }
      var fallbackRoom = cap.roomAngle !== undefined && cap.roomAngle !== null ? cap.roomAngle : (cap.bearingDeg || 0);
      return {
        roomAngle: fallbackRoom,
        elevationDeg: cap.elevationDeg || 0,
        distanceM: cap.distanceM || state.activeDistanceM || 1.8
      };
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
      var pose = getCurrentPose();
      var src = getSource(state.activeSourceId);
      var rel = src ? computeRelativeBearing(src) : null;
      var proj = src
        ? projectWorldToCamera(src, pose, {
            formFactor: ff.id,
            hfovDeg: ff.camera ? ff.cameraHfovDeg : ff.hfovDeg,
            vfovDeg: ff.vfovDeg + 16
          })
        : null;
      var inCam = Boolean(ff.camera && proj && proj.inFront && Math.abs(proj.azDeg) <= ff.cameraHfovDeg / 2);
      state.activeVoiceBearingDeg = rel;
      state.activeDistanceM = src ? src.distanceM : 1.5;
      state.activeElevationDeg = proj ? proj.elDeg : src ? src.elevationDeg : 0;

      state.lastSensorFrame = encodeSensorReport({
        formFactor: state.formFactor,
        yawDeg: pose.yawDeg,
        pitchDeg: pose.pitchDeg,
        rollDeg: pose.rollDeg,
        voiceBearingDeg: rel,
        hasCamera: ff.camera,
        elevationDeg: inCam ? Number(proj.elDeg.toFixed(2)) : null,
        distanceCm: inCam ? Math.round(src.distanceM * 100) : 0
      });
    }

    function emitCaption(kind, speaker, bearingDeg, text, sourceLabel, sourceId) {
      var frames = encodeCaptionFrames(kind, speaker, bearingDeg, text, state.mtu);
      pushFrames(frames, sourceLabel || ("SPK " + speaker));
      state.lastCaptionTs = Date.now();
      state.showOledStatus = false;
      var src = sourceId ? getSource(sourceId) : sourceId === undefined ? getSourceBySpeaker(speaker) : null;
      var pose = getCurrentPose();
      var roomAngle = src ? src.roomAngle : bearingDeg !== null && bearingDeg !== undefined ? wrap180(bearingDeg + pose.yawDeg) : pose.yawDeg;
      var entry = {
        speaker: speaker,
        bearingDeg: bearingDeg,
        text: text,
        sourceLabel: sourceLabel,
        sourceId: src ? src.id : sourceId || null,
        roomAngle: roomAngle,
        elevationDeg: src ? src.elevationDeg : 0,
        distanceM: src ? src.distanceM : state.activeDistanceM
      };
      if (kind === KINDS.LIVE) {
        state.liveCaption = entry;
      } else if (kind === KINDS.FINAL) {
        state.liveCaption = null;
        state.finalCaptions.unshift(entry);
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

    function cancelHeadAnimations() {
      state.lookAnim = null;
      state.autoLook = false;
    }

    function startSmoothLookTo(targetYaw, targetPitch, targetRoll, durationMs) {
      if (!FORM_FACTORS[state.formFactor].motion) return;
      state.autoLook = false;
      state.lookAnim = {
        startTs: performance.now(),
        durationMs: durationMs || 460,
        fromYaw: state.yawDeg,
        fromPitch: state.pitchDeg,
        fromRoll: state.rollDeg,
        deltaYaw: wrap180(targetYaw - state.yawDeg),
        targetPitch: clamp(targetPitch || 0, -45, 45),
        targetRoll: clamp(targetRoll || 0, -30, 30)
      };
      ensureRafLoop();
    }

    function ensureRafLoop() {
      if (state.rafId !== null) return;
      state.lastRafTs = performance.now();
      state.rafId = window.requestAnimationFrame(onAnimationFrame);
    }

    function onAnimationFrame(ts) {
      var dt = Math.min(80, Math.max(4, ts - (state.lastRafTs || ts)));
      state.lastRafTs = ts;
      state.pulsePhase = (state.pulsePhase + dt * 0.004) % (Math.PI * 2);

      var poseChanged = false;
      var ff = FORM_FACTORS[state.formFactor];

      if (!ff.motion) {
        state.lookAnim = null;
        state.autoLook = false;
      } else if (state.lookAnim) {
        var anim = state.lookAnim;
        var t = clamp((ts - anim.startTs) / anim.durationMs, 0, 1);
        var ease = 1 - Math.pow(1 - t, 3);
        state.yawDeg = wrap180(anim.fromYaw + anim.deltaYaw * ease);
        state.pitchDeg = anim.fromPitch + (anim.targetPitch - anim.fromPitch) * ease;
        state.rollDeg = anim.fromRoll + (anim.targetRoll - anim.fromRoll) * ease;
        poseChanged = true;
        if (t >= 1) {
          state.yawDeg = Math.round(wrap180(anim.fromYaw + anim.deltaYaw));
          state.pitchDeg = Math.round(anim.targetPitch);
          state.rollDeg = Math.round(anim.targetRoll);
          state.lookAnim = null;
        }
      } else if (state.autoLook) {
        var lookTargets = state.sources.filter(function (s) {
          return s.type === "speaker" || s.type === "robot";
        });
        if (lookTargets.length) {
          var idx = state.autoLookTargetIdx % lookTargets.length;
          var target = lookTargets[idx];
          var dYaw = wrap180(target.roomAngle - state.yawDeg);
          var dPitch = clamp(target.elevationDeg || 0, -45, 45) - state.pitchDeg;
          var desiredRoll = Math.sin(ts * 0.0014) * 3.0;
          var dRoll = desiredRoll - state.rollDeg;
          var stepFrac = clamp(dt / 260, 0.03, 0.25);
          state.yawDeg = wrap180(state.yawDeg + dYaw * stepFrac);
          state.pitchDeg = clamp(state.pitchDeg + dPitch * stepFrac, -45, 45);
          state.rollDeg = clamp(state.rollDeg + dRoll * stepFrac, -30, 30);
          poseChanged = true;

          if (Math.abs(dYaw) < 2.2 && Math.abs(dPitch) < 1.5) {
            state.autoLookDwellMs += dt;
            if (state.autoLookDwellMs >= 1750) {
              state.autoLookDwellMs = 0;
              state.autoLookTargetIdx = (idx + 1) % lookTargets.length;
              state.activeSourceId = lookTargets[state.autoLookTargetIdx].id;
            }
          }
        }
      }

      if (poseChanged) {
        refreshSensorFrame();
        renderControls();
        renderViewport();
        renderRadar();
        if (state.inspectorTab === "sensors") renderInspector();
      }
      renderHead3D();

      if (state.autoLook || state.lookAnim || state.playing) {
        state.rafId = window.requestAnimationFrame(onAnimationFrame);
      } else {
        state.rafId = null;
      }
    }

    function loadPreset(presetId) {
      var p = SCENES[presetId];
      if (!p) return;
      stopPlayback();
      cancelHeadAnimations();
      state.presetId = presetId;
      state.mode = p.mode;
      state.stepIndex = 0;
      state.noiseDba = p.noiseDba;
      state.echoLevel = p.echoLevel;
      state.rearOffsetSamples = p.rearOffsetSamples;
      var ff = FORM_FACTORS[state.formFactor];
      state.yawDeg = ff.motion ? p.yawDeg || 0 : 0;
      state.pitchDeg = ff.motion ? p.pitchDeg || 0 : 0;
      state.rollDeg = ff.motion ? p.rollDeg || 0 : 0;
      state.sources = cloneSources(p.sources);
      state.activeSourceId = state.sources[0] ? state.sources[0].id : null;
      state.liveCaption = null;
      state.finalCaptions = [];
      state.soundMarker = null;
      state.diagNote = null;
      state.showOledStatus = false;
      state.channelLabel = p.channelLabel || "CH: Floor | Human + Robot Comms";
      state.privacyPill = p.privacyPill || null;
      state.simModeBanner = p.simModeBanner || null;
      state.demoCard = p.demoCard ? Object.assign({}, p.demoCard) : null;
      state.hriState = p.hriState ? Object.assign({}, p.hriState) : null;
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
      runNextStep();
      renderAll();
    }

    function runNextStep() {
      var p = SCENES[state.presetId];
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
        emitCaption(step.kind, step.speaker || 1, rel, step.text, activeSrc ? activeSrc.label : "SPK", activeSrc ? activeSrc.id : null);
        if (step.soundOverride) {
          state.soundMarker = { label: step.soundOverride, bearingDeg: rel, sourceId: activeSrc ? activeSrc.id : null };
          emitEvent(EVENT_KINDS.SOUND, step.soundOverride);
          emitCard({ t: "sound", id: step.soundOverride, bearingDeg: rel, txt: step.text }, "SOUND " + step.soundOverride);
        }
      } else if (step.kind === "sound") {
        state.soundMarker = { label: step.soundLabel, bearingDeg: rel, sourceId: activeSrc ? activeSrc.id : null };
        emitEvent(EVENT_KINDS.SOUND, step.soundLabel);
        emitCard({ t: "sound", id: step.soundLabel, bearingDeg: rel, txt: step.text }, "SOUND " + step.soundLabel);
      } else if (step.kind === "followup") {
        state.followup = { id: step.id || "FU", txt: step.text, dismissed: false };
        emitCard({ t: "followup", id: step.id || "FU", txt: step.text }, "FOLLOWUP");
      } else if (step.kind === "diag") {
        state.diagNote = step.text;
        emitCard({ t: "diag", id: "CAL", bearingDeg: rel, txt: step.text }, "DIAG");
      } else if (step.kind === "demo") {
        state.demoCard = {
          episode: step.episode || "EPISODE #14",
          stepLabel: step.stepLabel || "step 3/5",
          note: step.text
        };
        state.channelLabel = "DEMO CAPTURE | " + state.demoCard.episode + " | " + state.demoCard.stepLabel;
        emitCard({ t: "demo", id: state.demoCard.episode, bearingDeg: rel, txt: step.text }, "DEMO");
      } else if (step.kind === "hri") {
        state.hriState = {
          armId: step.armId || "ARM-1",
          intent: step.intent || step.text,
          handoffPhase: step.handoffPhase || "OFFERING"
        };
        emitCard({ t: "hri", id: state.hriState.armId, bearingDeg: rel, txt: step.text, pl: 0 }, "HRI");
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
      ensureRafLoop();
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

      var cellSrc = getPrimaryRobotSource();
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
          emitCaption(captionKind, spkId, bearing, String(item.text || ""), "LOCAL FEED", null);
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

    function getSimPreflightBannerText() {
      if (!state.simModeBanner) return null;
      var check = evaluatePreflightAction("button_confirm", state);
      if (check.allowed) {
        return "SIM MODE | ENV-0.2 OK | robot-gate ALLOW | 0 PL/SIL";
      }
      return "SIM MODE | robot-gate DENY (" + check.code + ") | 0 PL/SIL";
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
        var cellSrc = getPrimaryRobotSource();
        var cellRel = cellSrc ? computeRelativeBearing(cellSrc) : 35;
        if (state.hitlCard && state.hitlCard.status === "REQ") {
          var prefix = state.simModeBanner && String(state.hitlCard.cellId || "").indexOf("SIM") !== 0 ? "SIM " : "";
          return formatOledCaptionLines(
            prefix + state.hitlCard.cellId + " " + arrowFor(cellRel) + " " + formatCompactBearing(cellRel),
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
      if (state.demoCard && !state.liveCaption && state.finalCaptions.length === 0) {
        return formatOledCaptionLines(state.demoCard.episode, state.demoCard.stepLabel + " | 0 video BLE");
      }
      if (state.diagNote && state.presetId === "commissioning_walk" && !state.liveCaption && state.finalCaptions.length === 0) {
        return formatOledCaptionLines("[DIAG] DOA CHECK", state.diagNote);
      }
      var activeCap = state.liveCaption || state.finalCaptions[0];
      if (!activeCap) {
        return formatOledStatusLines(state);
      }
      var worldT = resolveCaptionWorldTarget(activeCap);
      var liveRel = computeRelativeBearing(worldT);
      var hdr = (activeCap.speaker ? activeCap.speaker + " " : "") + (liveRel !== null ? arrowFor(liveRel) + " " + formatCompactBearing(liveRel) : "");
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
      var pillText = state.mode === "mode2"
        ? "SPOC: " + state.spocHolder.toUpperCase() + " | CHG #" + state.changeSeq + ": " + state.changeVerdict.toUpperCase() + " | 0 PL/SIL"
        : state.privacyPill || state.channelLabel;
      var mode2Note =
        '<div class="viewport-pill ' +
        (state.mode === "mode2" ? "warn" : "") +
        '">' +
        escapeHtml(pillText) +
        "</div>";
      return (
        '<div class="monocle-stage">' +
        '<div class="monocle-optics">' +
        '<div class="monocle-label">0.96" SSD1306 128x64 (~24x12 deg) via 50/50 Beam Splitter</div>' +
        renderOledScreenHtml(lines, modeTag) +
        mode2Note +
        "</div>" +
        "</div>"
      );
    }

    function buildPeripheralCardsHtml(compact) {
      var peripheralCards = "";
      if (state.soundMarker) {
        var smSrc = state.soundMarker.sourceId ? getSource(state.soundMarker.sourceId) : null;
        var smPose = getCurrentPose();
        var smBearing = smSrc
          ? computeRelativeBearing(smSrc)
          : state.soundMarker.roomAngle !== undefined
          ? state.formFactor === "strip-table"
            ? foldStripBearing(state.soundMarker.roomAngle)
            : wrap180(state.soundMarker.roomAngle - smPose.yawDeg)
          : state.soundMarker.bearingDeg;
        peripheralCards +=
          '<div class="hud-card sound-card">' +
          '<div class="hud-card-kicker">AMBIENT SOUND MARKER</div>' +
          '<div class="hud-card-title">' +
          escapeHtml(state.soundMarker.label) +
          " | " +
          escapeHtml(formatBearing(smBearing)) +
          "</div>" +
          "</div>";
      }
      if (state.mode === "mode1" && state.demoCard) {
        peripheralCards +=
          '<div class="hud-card demo-card">' +
          '<div class="hud-card-kicker">DEMO CAPTURE | ' +
          escapeHtml(state.demoCard.episode) +
          "</div>" +
          '<div class="hud-card-title">' +
          escapeHtml(state.demoCard.stepLabel) +
          "</div>" +
          (compact ? "" : '<div class="hud-card-sub">' + escapeHtml(state.demoCard.note) + "</div>") +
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
      if (state.mode === "mode2" && state.hriState) {
        peripheralCards +=
          '<div class="hud-card hri-card">' +
          '<div class="hud-card-kicker">HRI INTENT | ' +
          escapeHtml(state.hriState.handoffPhase) +
          "</div>" +
          '<div class="hud-card-title">' +
          escapeHtml(state.hriState.intent) +
          "</div>" +
          "</div>";
      }
      if (state.mode === "mode2" && state.hitlCard) {
        var cellSrc = getPrimaryRobotSource();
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
          "% frc | HiTL confirm req</div>" +
          (state.hitlCard.lastRefusal
            ? '<div class="hud-card-refusal">' + escapeHtml(state.hitlCard.lastRefusal) + "</div>"
            : "") +
          "</div>";
      }
      return peripheralCards;
    }

    function buildTopBannersHtml() {
      var html = "";
      if (state.mode === "mode2") {
        var spocLocked = EXCLUSIVE_SPOC_HOLDERS.indexOf(state.spocHolder) !== -1 || state.spocHolder === "integrity_error";
        var chgBad = state.changeVerdict === "blocked" || state.changeVerdict === "review" || state.changeVerdict === "rejected";
        var simTxt = getSimPreflightBannerText();
        html +=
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
          "</div>";
        if (simTxt) {
          var isAllow = simTxt.indexOf("ALLOW") !== -1;
          html += '<div class="hud-banner ' + (isAllow ? "sim" : "danger") + '">' + escapeHtml(simTxt) + "</div>";
        }
      } else {
        html +=
          '<div class="hud-banner ' +
          (state.overlapWarning ? "warn" : "neutral") +
          '">' +
          escapeHtml(state.channelLabel) +
          "</div>";
        if (state.privacyPill) {
          html += '<div class="hud-banner privacy">' + escapeHtml(state.privacyPill) + "</div>";
        }
      }
      return html;
    }

    function renderDisplayGlassesViewport() {
      var ff = FORM_FACTORS["display-glasses-pod"];
      var fov = ff.hfovDeg;
      var halfFov = fov / 2;
      var pose = getCurrentPose();
      var yaw = pose.yawDeg;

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

      var topBanner = '<div class="hud-top-banners">' + buildTopBannersHtml() + "</div>";

      var leftChevrons = [];
      var rightChevrons = [];
      for (var i = 0; i < state.sources.length; i++) {
        var s = state.sources[i];
        var proj = projectWorldToCamera(s, pose, { formFactor: ff.id, hfovDeg: ff.hfovDeg, vfovDeg: ff.vfovDeg });
        var rel = proj.azDeg;
        if (!proj.inFov) {
          if (rel < 0) {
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
          } else {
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
      }

      var peripheralCards = buildPeripheralCardsHtml(false);

      var captionsToShow = [];
      if (state.liveCaption) captionsToShow.push(Object.assign({ isLive: true }, state.liveCaption));
      if (state.finalCaptions[0]) captionsToShow.push(Object.assign({ isLive: false }, state.finalCaptions[0]));
      if (state.finalCaptions[1]) captionsToShow.push(Object.assign({ isLive: false, older: true }, state.finalCaptions[1]));

      var captionsHtml = captionsToShow
        .map(function (c, idx) {
          var worldTarget = resolveCaptionWorldTarget(c);
          var proj = projectWorldToCamera(worldTarget, pose, { formFactor: ff.id, hfovDeg: ff.hfovDeg, vfovDeg: ff.vfovDeg });
          var b = proj.azDeg;
          var clampedPct = clamp(proj.inFront ? proj.screenX : b < 0 ? 18 : 82, 18, 82);
          var color = SPEAKER_COLORS[c.speaker] || SPEAKER_COLORS[0];
          var inCam = proj.inFront && Math.abs(b) <= ff.cameraHfovDeg / 2;
          var distTag = inCam ? worldTarget.distanceM.toFixed(1) + "m" : "sound only";
          var bottomPx = (state.mode === "mode2" ? 26 : 20) + idx * 54;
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
        " | P " +
        (pose.pitchDeg > 0 ? "+" : "") +
        Math.round(pose.pitchDeg) +
        " | R " +
        (pose.rollDeg > 0 ? "+" : "") +
        Math.round(pose.rollDeg) +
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

    function renderXrLensHtml(eyeMode, pose) {
      var ff = FORM_FACTORS["android-xr-dual"];
      var isMerged = eyeMode === "merged";
      var isLeft = eyeMode === "left";
      var eyeLabel = isMerged ? "MERGED BINOCULAR (54x32 deg)" : isLeft ? "LEFT EYE (54x32 deg)" : "RIGHT EYE (54x32 deg)";

      // Horizon shifts down when pitching up (+pitchDeg), tilts counter-clockwise when rolling right (+rollDeg)
      var horizonY = clamp(50 + (pose.pitchDeg / (ff.vfovDeg / 2)) * 50, -30, 130);
      var horizonRot = -pose.rollDeg;

      var targetPinsHtml = "";
      var leftChevrons = [];
      var rightChevrons = [];

      for (var i = 0; i < state.sources.length; i++) {
        var s = state.sources[i];
        var st = computeStereoProjection(s, pose, {
          formFactor: "android-xr-dual",
          hfovDeg: ff.hfovDeg,
          vfovDeg: ff.vfovDeg,
          ipdM: ff.ipdM
        });
        var ex = isMerged ? (st.leftX + st.rightX) / 2 : isLeft ? st.leftX : st.rightX;
        var ey = st.leftY;
        var visibleInEye = isMerged ? st.inFov : isLeft ? st.leftInFov : st.rightInFov;

        if (visibleInEye) {
          var color =
            s.type === "robot"
              ? "#f59e0b"
              : s.type === "sound"
              ? "#ef4444"
              : SPEAKER_COLORS[s.speaker] || "#38bdf8";
          var pinCls = s.type === "robot" ? "robot" : s.type === "sound" ? "sound" : "";
          var dispTag = !isMerged ? " dX " + st.disparityPct.toFixed(1) + "%" : "";
          targetPinsHtml +=
            '<div class="xr-target-pin" style="left:' +
            clamp(ex, 6, 94).toFixed(1) +
            "%;top:" +
            clamp(ey, 18, 76).toFixed(1) +
            '%">' +
            '<div class="xr-pin-dot ' +
            pinCls +
            '" style="background:' +
            color +
            '"></div>' +
            '<div class="xr-pin-tag" style="border-color:' +
            color +
            '">' +
            escapeHtml(s.label) +
            " " +
            s.distanceM.toFixed(1) +
            "m" +
            escapeHtml(dispTag) +
            "</div>" +
            "</div>";
        } else {
          var rel = st.azDeg;
          var vertNote = !st.inFront ? " (behind)" : Math.abs(st.ndcY) > 1 ? (st.ndcY > 0 ? " (up)" : " (down)") : "";
          if (rel < 0) {
            leftChevrons.push(
              '<div class="edge-chevron ' +
                (s.type === "robot" ? "robot" : "") +
                '">&laquo; ' +
                escapeHtml(s.label) +
                " " +
                Math.round(rel) +
                " deg" +
                vertNote +
                "</div>"
            );
          } else {
            rightChevrons.push(
              '<div class="edge-chevron ' +
                (s.type === "robot" ? "robot" : "") +
                '">' +
                escapeHtml(s.label) +
                " +" +
                Math.round(rel) +
                " deg" +
                vertNote +
                " &raquo;</div>"
            );
          }
        }
      }

      // World-anchored spatial caption tracked smoothly with IPD parallax + pitch + roll
      var activeCap = state.liveCaption || state.finalCaptions[0];
      var captionHtml = "";
      if (activeCap) {
        var worldT = resolveCaptionWorldTarget(activeCap);
        var capSt = computeStereoProjection(worldT, pose, {
          formFactor: "android-xr-dual",
          hfovDeg: ff.hfovDeg,
          vfovDeg: ff.vfovDeg,
          ipdM: ff.ipdM
        });
        var rawCapX = isMerged ? (capSt.leftX + capSt.rightX) / 2 : isLeft ? capSt.leftX : capSt.rightX;
        var capX = clamp(capSt.inFront ? rawCapX : capSt.azDeg < 0 ? 22 : 78, 22, 78);
        var capBottom = clamp((state.mode === "mode2" ? 26 : 20) + (capSt.inFront ? clamp(capSt.ndcY * 14, -6, 18) : 0), state.mode === "mode2" ? 26 : 18, 48);
        var capColor = SPEAKER_COLORS[activeCap.speaker] || SPEAKER_COLORS[0];
        var parallaxBadge = !isMerged && capSt.inFront ? " | IPD dX " + capSt.disparityPct.toFixed(1) + "%" : "";
        captionHtml =
          '<div class="xr-caption" style="left:' +
          capX.toFixed(1) +
          "%;bottom:" +
          capBottom.toFixed(0) +
          "px;border-left-color:" +
          capColor +
          '">' +
          '<div class="cap-meta" style="color:' +
          capColor +
          '">SPK ' +
          escapeHtml(activeCap.speaker) +
          " | " +
          escapeHtml(formatBearing(capSt.azDeg)) +
          ' <span class="dist-pill">' +
          worldT.distanceM.toFixed(1) +
          "m" +
          escapeHtml(parallaxBadge) +
          "</span>" +
          (state.liveCaption ? ' <span class="live-dot">LIVE</span>' : "") +
          "</div>" +
          '<div class="cap-text">' +
          escapeHtml(activeCap.text) +
          "</div>" +
          "</div>";
      }

      var peripheralCards = buildPeripheralCardsHtml(!isMerged);

      return (
        '<div class="xr-lens ' +
        (isMerged ? "merged " : "") +
        (state.mode === "mode2" ? "factory-bg" : "ambient-bg") +
        '">' +
        '<div class="xr-eye-badge">' +
        eyeLabel +
        "</div>" +
        '<div class="xr-pose-badge">Y ' +
        Math.round(pose.yawDeg) +
        " | P " +
        Math.round(pose.pitchDeg) +
        " | R " +
        Math.round(pose.rollDeg) +
        "</div>" +
        '<div class="xr-horizon-wrap" style="top:' +
        horizonY.toFixed(1) +
        "%;transform:rotate(" +
        horizonRot.toFixed(1) +
        'deg)">' +
        '<div class="xr-horizon-line"><span class="xr-horizon-tag">HORIZON 0 deg</span></div>' +
        "</div>" +
        '<div class="xr-top-banners">' +
        buildTopBannersHtml() +
        "</div>" +
        '<div class="xr-left-chevrons">' +
        leftChevrons.join("") +
        "</div>" +
        '<div class="xr-right-stack">' +
        (rightChevrons.length ? '<div class="edge-col-inline">' + rightChevrons.join("") + "</div>" : "") +
        peripheralCards +
        "</div>" +
        '<div class="sightline-reticle">+</div>' +
        targetPinsHtml +
        captionHtml +
        (state.mode === "mode2"
          ? '<div class="glasses-safety-bar">0 PL/SIL informational assist | Hardwired ISO 13850 E-stop required</div>'
          : "") +
        "</div>"
      );
    }

    function renderAndroidXrViewport() {
      var pose = getCurrentPose();
      var activeSrc = getSource(state.activeSourceId);
      var stSample = activeSrc
        ? computeStereoProjection(activeSrc, pose, { formFactor: "android-xr-dual", hfovDeg: 54, vfovDeg: 32, ipdM: DEFAULT_IPD_M })
        : null;
      var parallaxInfo =
        stSample && stSample.inFront
          ? "Active " +
            activeSrc.label +
            " (" +
            activeSrc.distanceM.toFixed(1) +
            "m): L=" +
            stSample.leftX.toFixed(1) +
            "% R=" +
            stSample.rightX.toFixed(1) +
            "% (dX " +
            stSample.disparityPct.toFixed(1) +
            "%)"
          : "Active source off-axis (look toward target to inspect IPD parallax)";

      var bodyHtml =
        state.xrViewMode === "merged"
          ? '<div class="xr-merged-wrap">' + renderXrLensHtml("merged", pose) + "</div>"
          : '<div class="xr-stereo-grid">' +
            renderXrLensHtml("left", pose) +
            renderXrLensHtml("right", pose) +
            "</div>";

      return (
        '<div class="xr-stage">' +
        '<div class="xr-status-strip">' +
        "<span>ANDROID XR DUAL | 1920x1080/eye | 54x32 deg FOV | IPD 64mm</span>" +
        "<span>" +
        escapeHtml(parallaxInfo) +
        "</span>" +
        "</div>" +
        bodyHtml +
        "</div>"
      );
    }

    function renderStripTableViewport() {
      var activeSrc = getSource(state.activeSourceId);
      var rawAngle = activeSrc ? wrap180(activeSrc.roomAngle) : 0;
      var folded = foldStripBearing(rawAngle);
      var isRearFolded = Math.abs(rawAngle) > 90;

      var activeLedIdx = Math.round(((folded + 90) / 180) * 11);
      var ledsHtml = "";
      for (var i = 0; i < 12; i++) {
        var dist = Math.abs(i - activeLedIdx);
        var cls = dist === 0 ? "led on-strong" : dist === 1 ? "led on-soft" : "led";
        ledsHtml +=
          '<div class="led-slot"><div class="' +
          cls +
          '"></div><span>' +
          (i === 0 ? "-90" : i === 5 ? "0" : i === 11 ? "+90" : "") +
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
      if (els.xrViewControls) {
        els.xrViewControls.hidden = state.formFactor !== "android-xr-dual";
      }
      if (!els.viewportHost) return;
      if (state.formFactor === "one-eye") {
        els.viewportHost.innerHTML = renderOneEyeViewport();
      } else if (state.formFactor === "strip-table") {
        els.viewportHost.innerHTML = renderStripTableViewport();
      } else if (state.formFactor === "android-xr-dual") {
        els.viewportHost.innerHTML = renderAndroidXrViewport();
      } else {
        els.viewportHost.innerHTML = renderDisplayGlassesViewport();
      }
    }

    /* ---- Pure Zero-Dependency Canvas 3D Head & Sightline Renderer ---- */

    function renderHead3D() {
      var canvas = els.head3dCanvas;
      if (!canvas || !canvas.getContext) return;
      var ctx = canvas.getContext("2d");
      var w = canvas.width;
      var h = canvas.height;
      var ff = FORM_FACTORS[state.formFactor];
      var pose = getCurrentPose();

      ctx.clearRect(0, 0, w, h);

      // Fixed observer camera slightly behind-left and elevated so +X is right, +Y is up, +Z is forward into scene
      var camPos = { x: -1.15, y: 2.35, z: -4.15 };
      var lookAt = { x: 0.0, y: 0.05, z: 0.25 };
      var fVec = { x: lookAt.x - camPos.x, y: lookAt.y - camPos.y, z: lookAt.z - camPos.z };
      var fLen = Math.hypot(fVec.x, fVec.y, fVec.z);
      var fwd = { x: fVec.x / fLen, y: fVec.y / fLen, z: fVec.z / fLen };
      var worldUp = { x: 0, y: 1, z: 0 };
      // Right = worldUp x fwd (in right-handed X=right, Y=up, Z=fwd)
      var rRaw = {
        x: worldUp.y * fwd.z - worldUp.z * fwd.y,
        y: worldUp.z * fwd.x - worldUp.x * fwd.z,
        z: worldUp.x * fwd.y - worldUp.y * fwd.x
      };
      var rLen = Math.hypot(rRaw.x, rRaw.y, rRaw.z);
      var right = { x: rRaw.x / rLen, y: rRaw.y / rLen, z: rRaw.z / rLen };
      // Camera up = fwd x right
      var up = {
        x: fwd.y * right.z - fwd.z * right.y,
        y: fwd.z * right.x - fwd.x * right.z,
        z: fwd.x * right.y - fwd.y * right.x
      };

      var focal = Math.min(w, h) * 1.18;
      var cx = w * 0.5;
      var cy = h * 0.54;

      function proj3(wx, wy, wz) {
        var dx = wx - camPos.x;
        var dy = wy - camPos.y;
        var dz = wz - camPos.z;
        var px = dx * right.x + dy * right.y + dz * right.z;
        var py = dx * up.x + dy * up.y + dz * up.z;
        var pz = dx * fwd.x + dy * fwd.y + dz * fwd.z;
        if (pz < 0.25) pz = 0.25;
        var s = focal / pz;
        return {
          x: cx + px * s,
          y: cy - py * s,
          z: pz,
          scale: s
        };
      }

      function drawPoly(pts, fillStyle, strokeStyle, lineWidth) {
        if (!pts.length) return;
        ctx.beginPath();
        ctx.moveTo(pts[0].x, pts[0].y);
        for (var i = 1; i < pts.length; i++) {
          ctx.lineTo(pts[i].x, pts[i].y);
        }
        ctx.closePath();
        if (fillStyle) {
          ctx.fillStyle = fillStyle;
          ctx.fill();
        }
        if (strokeStyle) {
          ctx.strokeStyle = strokeStyle;
          ctx.lineWidth = lineWidth || 1;
          ctx.stroke();
        }
      }

      function drawSegment(p1, p2, strokeStyle, lineWidth, dashed) {
        ctx.save();
        if (dashed) ctx.setLineDash([4, 4]);
        ctx.strokeStyle = strokeStyle;
        ctx.lineWidth = lineWidth || 1;
        ctx.beginPath();
        ctx.moveTo(p1.x, p1.y);
        ctx.lineTo(p2.x, p2.y);
        ctx.stroke();
        ctx.restore();
      }

      var floorY = -0.82;

      // 1. Floor compass rings & cardinal axes
      [1.3, 2.35, 3.15].forEach(function (radius, idx) {
        ctx.beginPath();
        for (var a = 0; a <= 48; a++) {
          var th = (a / 48) * Math.PI * 2;
          var pt = proj3(Math.sin(th) * radius, floorY, Math.cos(th) * radius);
          if (a === 0) ctx.moveTo(pt.x, pt.y);
          else ctx.lineTo(pt.x, pt.y);
        }
        ctx.strokeStyle = idx === 2 ? "rgba(56, 189, 248, 0.22)" : "rgba(51, 65, 85, 0.45)";
        ctx.lineWidth = 1;
        ctx.stroke();
      });

      drawSegment(proj3(0, floorY, -3.15), proj3(0, floorY, 3.15), "rgba(51, 65, 85, 0.55)", 1, false);
      drawSegment(proj3(-3.15, floorY, 0), proj3(3.15, floorY, 0), "rgba(51, 65, 85, 0.55)", 1, false);

      ctx.font = "9.5px ui-monospace, monospace";
      ctx.fillStyle = "#64748b";
      ctx.textAlign = "center";
      var fLbl = proj3(0, floorY, 3.38);
      var bLbl = proj3(0, floorY, -3.38);
      var lLbl = proj3(-3.45, floorY, 0);
      var rLbl = proj3(3.45, floorY, 0);
      ctx.fillText("0 deg FRONT", fLbl.x, fLbl.y);
      ctx.fillText("180 REAR", bLbl.x, bLbl.y + 6);
      ctx.fillText("-90 L", lLbl.x, lLbl.y);
      ctx.fillText("+90 R", rLbl.x, rLbl.y);

      // 2. Translucent 3D FOV Frustum Pyramid (or 180 deg strip arc)
      var origin2D = proj3(0, 0, 0);
      if (state.formFactor === "strip-table") {
        // 180 deg flat front sensing wedge + dimmed rear fold zone
        var stripPts = [proj3(0, floorY + 0.04, 0)];
        for (var sa = -90; sa <= 90; sa += 10) {
          var sRad = degToRad(sa);
          stripPts.push(proj3(Math.sin(sRad) * 2.95, floorY + 0.04, Math.cos(sRad) * 2.95));
        }
        drawPoly(stripPts, "rgba(56, 189, 248, 0.14)", "rgba(56, 189, 248, 0.55)", 1.3);

        var rearPts = [proj3(0, floorY + 0.03, 0)];
        for (var ra = 90; ra <= 270; ra += 15) {
          var rRad = degToRad(ra);
          rearPts.push(proj3(Math.sin(rRad) * 2.2, floorY + 0.03, Math.cos(rRad) * 2.2));
        }
        drawPoly(rearPts, "rgba(251, 191, 36, 0.07)", "rgba(251, 191, 36, 0.25)", 1);
      } else {
        var frustumD = 3.05;
        var halfW = Math.tan(degToRad(ff.hfovDeg / 2)) * frustumD;
        var halfH = Math.tan(degToRad(ff.vfovDeg / 2)) * frustumD;
        var localCorners = [
          { x: -halfW, y: halfH, z: frustumD },
          { x: halfW, y: halfH, z: frustumD },
          { x: halfW, y: -halfH, z: frustumD },
          { x: -halfW, y: -halfH, z: frustumD }
        ];
        var far2D = localCorners.map(function (c) {
          var wc = headLocalToWorld(c, pose.yawDeg, pose.pitchDeg, pose.rollDeg);
          return proj3(wc.x, wc.y, wc.z);
        });
        var frustumColor = state.formFactor === "android-xr-dual" ? "52, 211, 153" : state.formFactor === "one-eye" ? "251, 191, 36" : "56, 189, 248";

        // 4 side triangles + far rectangle
        drawPoly([origin2D, far2D[0], far2D[1]], "rgba(" + frustumColor + ", 0.07)", "rgba(" + frustumColor + ", 0.35)", 1);
        drawPoly([origin2D, far2D[1], far2D[2]], "rgba(" + frustumColor + ", 0.05)", "rgba(" + frustumColor + ", 0.30)", 1);
        drawPoly([origin2D, far2D[2], far2D[3]], "rgba(" + frustumColor + ", 0.06)", "rgba(" + frustumColor + ", 0.30)", 1);
        drawPoly([origin2D, far2D[3], far2D[0]], "rgba(" + frustumColor + ", 0.05)", "rgba(" + frustumColor + ", 0.30)", 1);
        drawPoly(far2D, "rgba(" + frustumColor + ", 0.08)", "rgba(" + frustumColor + ", 0.65)", 1.3);

        // Center optical sightline axis
        var axisEndW = headLocalToWorld({ x: 0, y: 0, z: frustumD }, pose.yawDeg, pose.pitchDeg, pose.rollDeg);
        drawSegment(origin2D, proj3(axisEndW.x, axisEndW.y, axisEndW.z), "rgba(" + frustumColor + ", 0.55)", 1.1, true);
      }

      // 3. Draw Wearer's 3D Head Wireframe (or Table-Top Strip Bar)
      function toHead2D(lx, ly, lz) {
        var wp = headLocalToWorld({ x: lx, y: ly, z: lz }, pose.yawDeg, pose.pitchDeg, pose.rollDeg);
        return proj3(wp.x, wp.y, wp.z);
      }

      if (state.formFactor === "strip-table") {
        // Table-top 4-mic linear bar at center of table
        var barCorners = [
          proj3(-0.62, floorY + 0.08, -0.14),
          proj3(0.62, floorY + 0.08, -0.14),
          proj3(0.62, floorY + 0.08, 0.14),
          proj3(-0.62, floorY + 0.08, 0.14)
        ];
        drawPoly(barCorners, "rgba(30, 41, 59, 0.9)", "#38bdf8", 1.5);
        [-0.45, -0.15, 0.15, 0.45].forEach(function (mx) {
          var mp = proj3(mx, floorY + 0.12, 0.02);
          ctx.fillStyle = "#38bdf8";
          ctx.beginPath();
          ctx.arc(mp.x, mp.y, 3.2, 0, Math.PI * 2);
          ctx.fill();
        });
      } else {
        // Subtle vertical stem from floor to head neck
        drawSegment(proj3(0, floorY, 0), toHead2D(0, -0.44, 0), "rgba(100, 116, 139, 0.45)", 1.2, true);

        // Cranium wireframe latitude rings
        [-0.22, 0.0, 0.22].forEach(function (ly) {
          var rRing = Math.sqrt(Math.max(0.02, 0.16 - ly * ly * 0.72));
          var pts = [];
          for (var k = 0; k < 18; k++) {
            var a = (k / 18) * Math.PI * 2;
            pts.push(toHead2D(Math.sin(a) * rRing * 0.92, ly + 0.06, Math.cos(a) * rRing));
          }
          drawPoly(pts, ly === 0 ? "rgba(15, 23, 42, 0.55)" : null, "rgba(148, 163, 184, 0.5)", 1);
        });

        // Cranium sagittal & coronal meridians
        [0, 90].forEach(function (rotDeg) {
          var pts = [];
          var rr = degToRad(rotDeg);
          for (var k = 0; k < 18; k++) {
            var a = (k / 18) * Math.PI * 2;
            var rx = Math.sin(a) * 0.36;
            var ry = Math.cos(a) * 0.41 + 0.04;
            pts.push(toHead2D(rx * Math.cos(rr), ry, rx * Math.sin(rr)));
          }
          drawPoly(pts, null, "rgba(148, 163, 184, 0.42)", 1);
        });

        // Jaw / chin contour
        var jawPts = [
          toHead2D(-0.28, -0.08, 0.1),
          toHead2D(-0.18, -0.34, 0.22),
          toHead2D(0, -0.42, 0.3),
          toHead2D(0.18, -0.34, 0.22),
          toHead2D(0.28, -0.08, 0.1)
        ];
        ctx.strokeStyle = "rgba(203, 213, 225, 0.65)";
        ctx.lineWidth = 1.2;
        ctx.beginPath();
        jawPts.forEach(function (pt, idx) {
          if (idx === 0) ctx.moveTo(pt.x, pt.y);
          else ctx.lineTo(pt.x, pt.y);
        });
        ctx.stroke();

        // Glasses frame: Left & Right lenses + bridge + temples
        var lensStroke = state.formFactor === "android-xr-dual" ? "#34d399" : state.formFactor === "one-eye" ? "#fbbf24" : "#38bdf8";
        var leftLens = [
          toHead2D(-0.35, 0.14, 0.38),
          toHead2D(-0.05, 0.14, 0.41),
          toHead2D(-0.05, -0.06, 0.41),
          toHead2D(-0.35, -0.06, 0.38)
        ];
        var rightLens = [
          toHead2D(0.05, 0.14, 0.41),
          toHead2D(0.35, 0.14, 0.38),
          toHead2D(0.35, -0.06, 0.38),
          toHead2D(0.05, -0.06, 0.41)
        ];
        drawPoly(
          leftLens,
          state.formFactor === "one-eye" ? "rgba(51, 65, 85, 0.25)" : "rgba(56, 189, 248, 0.26)",
          state.formFactor === "one-eye" ? "#64748b" : lensStroke,
          1.5
        );
        drawPoly(
          rightLens,
          state.formFactor === "android-xr-dual" ? "rgba(52, 211, 153, 0.32)" : "rgba(56, 189, 248, 0.28)",
          lensStroke,
          1.6
        );
        // Bridge & temples
        drawSegment(toHead2D(-0.05, 0.09, 0.41), toHead2D(0.05, 0.09, 0.41), lensStroke, 1.5, false);
        drawSegment(toHead2D(-0.35, 0.1, 0.38), toHead2D(-0.38, 0.08, -0.14), "#94a3b8", 1.4, false);
        drawSegment(toHead2D(0.35, 0.1, 0.38), toHead2D(0.38, 0.08, -0.14), "#94a3b8", 1.4, false);

        // 4-mic corner markers on the glasses frame
        var micCorners = [
          [-0.36, 0.13, 0.36],
          [0.36, 0.13, 0.36],
          [-0.38, 0.09, -0.12],
          [0.38, 0.09, -0.12]
        ];
        micCorners.forEach(function (mc) {
          var mp = toHead2D(mc[0], mc[1], mc[2]);
          ctx.fillStyle = "#38bdf8";
          ctx.beginPath();
          ctx.arc(mp.x, mp.y, 2.7, 0, Math.PI * 2);
          ctx.fill();
        });

        // Bright nose / facing arrow
        var noseBase = toHead2D(0, 0.0, 0.42);
        var noseTip = toHead2D(0, 0.0, 0.96);
        var noseL = toHead2D(-0.1, 0.0, 0.78);
        var noseR = toHead2D(0.1, 0.0, 0.78);
        drawSegment(noseBase, noseTip, "#f8fafc", 2.4, false);
        drawPoly([noseTip, noseL, noseR], "#f8fafc", "#f8fafc", 1);
      }

      // 4. Prepare & depth-sort 3D Room Targets (human speaker avatars, robot cell blocks, sound beacons)
      var sceneTargets = state.sources.slice();
      if (state.soundMarker && state.soundMarker.roomAngle !== undefined) {
        var hasSoundSrc = sceneTargets.some(function (s) {
          return s.label === state.soundMarker.label;
        });
        if (!hasSoundSrc) {
          sceneTargets.push({
            id: "transient-sound",
            type: "sound",
            speaker: 0,
            label: state.soundMarker.label,
            roomAngle: state.soundMarker.roomAngle,
            distanceM: 3.0,
            elevationDeg: 6
          });
        }
      }
      var renderItems = sceneTargets.map(function (src) {
        var projInfo = projectWorldToCamera(src, pose, {
          formFactor: ff.id,
          hfovDeg: ff.hfovDeg,
          vfovDeg: ff.vfovDeg
        });
        // Visual radius mapped neatly into the 3D arena while preserving exact 3D azimuth & elevation
        var visualDist = 1.45 + clamp((src.distanceM || 2.0) / 4.8, 0.12, 1.0) * 1.65;
        var wPt = sphericalToWorld(src.roomAngle, src.elevationDeg || 0, visualDist);
        var pHead = proj3(wPt.x, wPt.y, wPt.z);
        src._h3x = pHead.x;
        src._h3y = pHead.y;
        return {
          src: src,
          wPt: wPt,
          pHead: pHead,
          projInfo: projInfo
        };
      });

      // Painter's sort: farthest from observer camera first
      renderItems.sort(function (a, b) {
        return b.pHead.z - a.pHead.z;
      });

      renderItems.forEach(function (item) {
        var src = item.src;
        var wPt = item.wPt;
        var pHead = item.pHead;
        var inView = item.projInfo.inFov;
        var isActive = src.id === state.activeSourceId;
        var baseColor =
          src.type === "robot"
            ? "#f59e0b"
            : src.type === "sound"
            ? "#ef4444"
            : SPEAKER_COLORS[src.speaker] || "#38bdf8";

        var pFloor = proj3(wPt.x, floorY, wPt.z);

        // Sightline ray from glasses to IN-FOV targets
        if (inView) {
          drawSegment(origin2D, pHead, baseColor, isActive ? 2.1 : 1.35, false);
        }

        // Ground shadow + vertical elevation stem
        ctx.save();
        ctx.globalAlpha = inView ? 0.95 : 0.36;

        ctx.fillStyle = "rgba(15, 23, 42, 0.7)";
        ctx.beginPath();
        ctx.ellipse(pFloor.x, pFloor.y, 11, 4.5, 0, 0, Math.PI * 2);
        ctx.fill();
        drawSegment(pFloor, pHead, baseColor, 1, !inView);

        if (src.type === "robot") {
          // 3D Robot Cell Block (isometric pedestal cube + articulated arm mast + status beacon)
          var s = 0.24;
          var by0 = floorY;
          var by1 = Math.max(floorY + 0.42, wPt.y + 0.08);
          var c0 = proj3(wPt.x - s, by0, wPt.z - s);
          var c1 = proj3(wPt.x + s, by0, wPt.z - s);
          var c2 = proj3(wPt.x + s, by0, wPt.z + s);
          var c3 = proj3(wPt.x - s, by0, wPt.z + s);
          var t0 = proj3(wPt.x - s, by1, wPt.z - s);
          var t1 = proj3(wPt.x + s, by1, wPt.z - s);
          var t2 = proj3(wPt.x + s, by1, wPt.z + s);
          var t3 = proj3(wPt.x - s, by1, wPt.z + s);

          var fillFace = inView ? "rgba(245, 158, 11, 0.28)" : "rgba(245, 158, 11, 0.14)";
          var edgeCol = inView ? "#fbbf24" : "#b45309";
          drawPoly([c0, c1, t1, t0], fillFace, edgeCol, 1.2);
          if (wPt.x >= camPos.x) {
            drawPoly([c3, c0, t0, t3], fillFace, edgeCol, 1.2);
          } else {
            drawPoly([c1, c2, t2, t1], fillFace, edgeCol, 1.2);
          }
          drawPoly([t0, t1, t2, t3], inView ? "rgba(251, 191, 36, 0.38)" : "rgba(245, 158, 11, 0.18)", edgeCol, 1.4);

          // Articulated robot arm rising from cell block
          var baseTop = proj3(wPt.x, by1, wPt.z);
          var elbow = proj3(wPt.x - wPt.x * 0.08, by1 + 0.28, wPt.z - wPt.z * 0.08);
          var gripper = proj3(wPt.x - wPt.x * 0.16, by1 + 0.18, wPt.z - wPt.z * 0.16);
          drawSegment(baseTop, elbow, "#f8fafc", 2.4, false);
          drawSegment(elbow, gripper, "#fbbf24", 2.2, false);

          // Status beacon on robot cell
          var beaconCol =
            state.mode === "mode2" && state.hitlCard && (state.hitlCard.status === "BLOCKED" || state.hitlCard.status === "HOLD")
              ? "#f87171"
              : "#4ade80";
          ctx.fillStyle = beaconCol;
          ctx.beginPath();
          ctx.arc(elbow.x, elbow.y - 6, 4.2, 0, Math.PI * 2);
          ctx.fill();
        } else if (src.type === "sound") {
          // 3D Ambient Alert Diamond Beacon
          var rDia = inView ? 8 : 6;
          drawPoly(
            [
              { x: pHead.x, y: pHead.y - rDia },
              { x: pHead.x + rDia, y: pHead.y },
              { x: pHead.x, y: pHead.y + rDia },
              { x: pHead.x - rDia, y: pHead.y }
            ],
            baseColor,
            "#fee2e2",
            1.4
          );
          if (isActive || (state.soundMarker && state.soundMarker.label === src.label)) {
            var pulseR = 11 + Math.sin(state.pulsePhase) * 4;
            ctx.strokeStyle = "rgba(248, 113, 113, 0.75)";
            ctx.lineWidth = 1.4;
            ctx.beginPath();
            ctx.arc(pHead.x, pHead.y, pulseR, 0, Math.PI * 2);
            ctx.stroke();
          }
        } else {
          // 3D Human Speaker Avatar (torso/shoulders facing wearer + head sphere + talking wave rings)
          var facingYaw = radToDeg(Math.atan2(-wPt.x, -wPt.z));
          var fRad = degToRad(facingYaw);
          var perpX = Math.cos(fRad);
          var perpZ = -Math.sin(fRad);
          var shW = 0.22;
          var hipW = 0.14;
          var shY = wPt.y - 0.18;
          var hipY = Math.max(floorY + 0.08, wPt.y - 0.62);

          var torsoPoly = [
            proj3(wPt.x - perpX * shW, shY, wPt.z - perpZ * shW),
            proj3(wPt.x + perpX * shW, shY, wPt.z + perpZ * shW),
            proj3(wPt.x + perpX * hipW, hipY, wPt.z + perpZ * hipW),
            proj3(wPt.x - perpX * hipW, hipY, wPt.z - perpZ * hipW)
          ];
          drawPoly(torsoPoly, inView ? baseColor : "rgba(148, 163, 184, 0.35)", inView ? "#f8fafc" : baseColor, 1.1);

          // Head orb
          var headR = clamp(pHead.scale * 0.115, 5.5, 11);
          ctx.fillStyle = baseColor;
          ctx.beginPath();
          ctx.arc(pHead.x, pHead.y, headR, 0, Math.PI * 2);
          ctx.fill();
          ctx.strokeStyle = inView ? "#ffffff" : "rgba(226, 232, 240, 0.5)";
          ctx.lineWidth = inView ? 1.8 : 1;
          ctx.stroke();

          // Talking wave rings when active speaker
          if (isActive) {
            var r1 = headR + 5 + Math.sin(state.pulsePhase) * 2.5;
            var r2 = headR + 10 + Math.cos(state.pulsePhase) * 2.5;
            ctx.strokeStyle = baseColor;
            ctx.lineWidth = 1.5;
            ctx.beginPath();
            ctx.arc(pHead.x, pHead.y, r1, 0, Math.PI * 2);
            ctx.stroke();
            ctx.globalAlpha = inView ? 0.45 : 0.22;
            ctx.beginPath();
            ctx.arc(pHead.x, pHead.y, r2, 0, Math.PI * 2);
            ctx.stroke();
            ctx.globalAlpha = inView ? 0.95 : 0.36;
          }
        }

        // Target label pill
        var azRound = Math.round(wrap180(item.projInfo.azDeg));
        var lblTxt = inView
          ? src.label + " (" + src.distanceM.toFixed(1) + "m)"
          : src.label + " " + (azRound > 0 ? "+" : "") + azRound + " deg";
        ctx.font = inView ? "bold 10px ui-monospace, monospace" : "9.5px ui-monospace, monospace";
        ctx.textAlign = "center";
        ctx.fillStyle = inView ? "#f8fafc" : "#94a3b8";
        ctx.fillText(lblTxt, pHead.x, pHead.y - (src.type === "robot" ? 26 : 15));

        ctx.restore();
      });

      // 5. Corner HUD telemetry inside 3D canvas
      ctx.fillStyle = "rgba(2, 6, 23, 0.72)";
      ctx.fillRect(8, 8, 224, 34);
      ctx.strokeStyle = "rgba(56, 189, 248, 0.3)";
      ctx.lineWidth = 1;
      ctx.strokeRect(8, 8, 224, 34);
      ctx.font = "10px ui-monospace, monospace";
      ctx.textAlign = "left";
      ctx.fillStyle = "#38bdf8";
      ctx.fillText(
        "YAW " +
          (pose.yawDeg > 0 ? "+" : "") +
          Math.round(pose.yawDeg) +
          " | PITCH " +
          (pose.pitchDeg > 0 ? "+" : "") +
          Math.round(pose.pitchDeg) +
          " | ROLL " +
          (pose.rollDeg > 0 ? "+" : "") +
          Math.round(pose.rollDeg),
        14,
        22
      );
      ctx.fillStyle = "#cbd5e1";
      ctx.fillText(
        "FOV: " +
          (state.formFactor === "strip-table" ? "180 deg strip arc" : ff.hfovDeg + "x" + ff.vfovDeg + " deg") +
          (state.autoLook ? " | AUTO-LOOK ON" : ""),
        14,
        36
      );

      // 6. Update In-View / Off-FOV Readout Bar directly below 3D canvas
      if (els.head3dReadout) {
        var summary = summarizeFovTargets(sceneTargets, pose, state.formFactor);
        els.head3dReadout.innerHTML =
          '<span class="in-view-tag">In View:</span> ' +
          escapeHtml(summary.inViewText) +
          ' | <span class="off-fov-tag">Off-FOV:</span> ' +
          escapeHtml(summary.offFovText);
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
      var pose = getCurrentPose();
      var yawRad = degToRad(pose.yawDeg);

      ctx.clearRect(0, 0, w, h);

      ctx.strokeStyle = "#1e293b";
      ctx.lineWidth = 1;
      [0.33, 0.66, 1.0].forEach(function (rFrac) {
        ctx.beginPath();
        ctx.arc(cx, cy, maxR * rFrac, 0, Math.PI * 2);
        ctx.stroke();
      });

      ctx.beginPath();
      ctx.moveTo(cx, cy - maxR);
      ctx.lineTo(cx, cy + maxR);
      ctx.moveTo(cx - maxR, cy);
      ctx.lineTo(cx + maxR, cy);
      ctx.stroke();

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

      if (ff.camera) {
        var halfCam = degToRad(ff.cameraHfovDeg / 2);
        var base = -Math.PI / 2 + yawRad;
        ctx.fillStyle = "rgba(56, 189, 248, 0.10)";
        ctx.beginPath();
        ctx.moveTo(cx, cy);
        ctx.arc(cx, cy, maxR, base - halfCam, base + halfCam);
        ctx.closePath();
        ctx.fill();
      }

      if (state.formFactor !== "strip-table") {
        var halfFov = degToRad(ff.hfovDeg / 2);
        var fBase = -Math.PI / 2 + yawRad;
        ctx.strokeStyle = state.formFactor === "android-xr-dual" ? "rgba(52, 211, 153, 0.65)" : "rgba(74, 222, 128, 0.5)";
        ctx.lineWidth = 1.6;
        ctx.beginPath();
        ctx.moveTo(cx, cy);
        ctx.arc(cx, cy, maxR, fBase - halfFov, fBase + halfFov);
        ctx.closePath();
        ctx.stroke();
      }

      ctx.fillStyle = "#64748b";
      ctx.font = "10px ui-monospace, monospace";
      ctx.textAlign = "center";
      ctx.fillText("0 deg (FRONT)", cx, 14);
      ctx.fillText("180 (REAR)", cx, h - 6);
      ctx.textAlign = "left";
      ctx.fillText("-90 L", 4, cy + 3);
      ctx.textAlign = "right";
      ctx.fillText("+90 R", w - 4, cy + 3);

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

      state.sources.forEach(function (src) {
        var angRad = degToRad(src.roomAngle - 90);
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
      if (els.radarLegend) {
        els.radarLegend.textContent =
          ff.mics === "strip"
            ? "Amber rear half: 4-mic linear strip folds rear sounds to front (-90..+90 deg); yaw/pitch/roll locked to 0."
            : "Blue cone: " +
              ff.cameraHfovDeg +
              " deg camera HFOV (frames stay on-board). Green wedge: " +
              ff.hfovDeg +
              "x" +
              ff.vfovDeg +
              " deg " +
              ff.label +
              " FOV.";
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
      els.xrViewButtons.forEach(function (btn) {
        btn.classList.toggle("active", btn.getAttribute("data-xr-view") === state.xrViewMode);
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

      var poseLocked = !FORM_FACTORS[state.formFactor].motion;
      var pose = getCurrentPose();

      if (els.yawSlider) {
        els.yawSlider.disabled = poseLocked;
        els.yawSlider.value = Math.round(pose.yawDeg);
      }
      if (els.yawVal) els.yawVal.textContent = Math.round(pose.yawDeg) + " deg";

      if (els.pitchSlider) {
        els.pitchSlider.disabled = poseLocked;
        els.pitchSlider.value = Math.round(pose.pitchDeg);
      }
      if (els.pitchVal) els.pitchVal.textContent = Math.round(pose.pitchDeg) + " deg";

      if (els.rollSlider) {
        els.rollSlider.disabled = poseLocked;
        els.rollSlider.value = Math.round(pose.rollDeg);
      }
      if (els.rollVal) els.rollVal.textContent = Math.round(pose.rollDeg) + " deg";

      if (els.btnCenterHead) els.btnCenterHead.disabled = poseLocked;
      if (els.btnAutoLook) {
        els.btnAutoLook.disabled = poseLocked;
        els.btnAutoLook.classList.toggle("active", state.autoLook && !poseLocked);
        els.btnAutoLook.textContent = state.autoLook && !poseLocked ? "Stop Auto Look" : "Auto Look Around";
      }
      if (els.yawLockNote) els.yawLockNote.hidden = !poseLocked;

      if (els.noiseSlider) els.noiseSlider.value = state.noiseDba;
      if (els.noiseVal) els.noiseVal.textContent = state.noiseDba + " dBA";

      if (els.stepCounter) {
        var p = SCENES[state.presetId];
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
      renderHead3D();
      renderRadar();
      renderCommissioningReadout();
      renderInspector();
    }

    /* ---- Event Wiring ---- */

    els.ffButtons.forEach(function (btn) {
      btn.addEventListener("click", function () {
        state.formFactor = btn.getAttribute("data-ff");
        if (!FORM_FACTORS[state.formFactor].motion) {
          cancelHeadAnimations();
          state.yawDeg = 0;
          state.pitchDeg = 0;
          state.rollDeg = 0;
        }
        refreshSensorFrame();
        renderAll();
      });
    });

    els.xrViewButtons.forEach(function (btn) {
      btn.addEventListener("click", function () {
        state.xrViewMode = btn.getAttribute("data-xr-view") === "merged" ? "merged" : "stereo";
        renderControls();
        renderViewport();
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
        emitCaption(KINDS.CLEAR, 0, null, "", "CLEAR", null);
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
    if (els.btnCenterHead) {
      els.btnCenterHead.addEventListener("click", function () {
        cancelHeadAnimations();
        state.yawDeg = 0;
        state.pitchDeg = 0;
        state.rollDeg = 0;
        refreshSensorFrame();
        renderAll();
      });
    }
    if (els.btnAutoLook) {
      els.btnAutoLook.addEventListener("click", function () {
        if (!FORM_FACTORS[state.formFactor].motion) return;
        state.lookAnim = null;
        state.autoLook = !state.autoLook;
        state.autoLookDwellMs = 0;
        if (state.autoLook) {
          ensureRafLoop();
        }
        renderControls();
        renderHead3D();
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
        cancelHeadAnimations();
        state.yawDeg = parseInt(els.yawSlider.value, 10);
        refreshSensorFrame();
        renderAll();
      });
    }
    if (els.pitchSlider) {
      els.pitchSlider.addEventListener("input", function () {
        cancelHeadAnimations();
        state.pitchDeg = parseInt(els.pitchSlider.value, 10);
        refreshSensorFrame();
        renderAll();
      });
    }
    if (els.rollSlider) {
      els.rollSlider.addEventListener("input", function () {
        cancelHeadAnimations();
        state.rollDeg = parseInt(els.rollSlider.value, 10);
        refreshSensorFrame();
        renderAll();
      });
    }

    els.soundButtons.forEach(function (btn) {
      btn.addEventListener("click", function () {
        var label = btn.getAttribute("data-trigger-sound");
        var bearing = label === "ALARM" ? -115 : label === "DOORBELL" ? 62 : 18;
        var pose = getCurrentPose();
        var rel = state.formFactor === "strip-table" ? foldStripBearing(bearing) : wrap180(bearing - pose.yawDeg);
        state.soundMarker = { label: label, bearingDeg: rel, roomAngle: bearing };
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

    /* ---- Interactive 3D Head Canvas: Direct Yaw/Pitch Drag + Click-to-Look ---- */

    if (els.head3dCanvas) {
      function headCanvasCoords(ev) {
        var rect = els.head3dCanvas.getBoundingClientRect();
        return {
          x: ((ev.clientX - rect.left) * els.head3dCanvas.width) / rect.width,
          y: ((ev.clientY - rect.top) * els.head3dCanvas.height) / rect.height
        };
      }

      els.head3dCanvas.addEventListener("pointerdown", function (ev) {
        var pt = headCanvasCoords(ev);
        state.headDrag = {
          pointerId: ev.pointerId,
          startX: pt.x,
          startY: pt.y,
          startYaw: state.yawDeg,
          startPitch: state.pitchDeg,
          moved: false
        };
        els.head3dCanvas.setPointerCapture(ev.pointerId);
      });

      els.head3dCanvas.addEventListener("pointermove", function (ev) {
        if (!state.headDrag) return;
        var pt = headCanvasCoords(ev);
        var dx = pt.x - state.headDrag.startX;
        var dy = pt.y - state.headDrag.startY;
        if (Math.hypot(dx, dy) > 4) {
          state.headDrag.moved = true;
        }
        if (!state.headDrag.moved) return;
        if (!FORM_FACTORS[state.formFactor].motion) return;
        cancelHeadAnimations();
        state.yawDeg = Math.round(wrap180(state.headDrag.startYaw + dx * 0.65));
        state.pitchDeg = Math.round(clamp(state.headDrag.startPitch - dy * 0.45, -45, 45));
        refreshSensorFrame();
        renderAll();
      });

      els.head3dCanvas.addEventListener("pointerup", function (ev) {
        if (!state.headDrag) return;
        var drag = state.headDrag;
        state.headDrag = null;
        if (!drag.moved) {
          var pt = headCanvasCoords(ev);
          var hit = null;
          var bestD = 26;
          for (var i = 0; i < state.sources.length; i++) {
            var s = state.sources[i];
            if (s._h3x !== undefined) {
              var d = Math.hypot(pt.x - s._h3x, pt.y - s._h3y);
              if (d <= bestD) {
                bestD = d;
                hit = s;
              }
            }
          }
          if (hit) {
            state.activeSourceId = hit.id;
            refreshSensorFrame();
            if (FORM_FACTORS[state.formFactor].motion) {
              startSmoothLookTo(hit.roomAngle, clamp(hit.elevationDeg || 0, -45, 45), 0, 440);
            }
            renderAll();
          }
        }
      });

      els.head3dCanvas.addEventListener("pointercancel", function () {
        state.headDrag = null;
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
