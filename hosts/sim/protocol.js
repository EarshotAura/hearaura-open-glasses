/**
 * HearAura Open Glasses Link - Protocol v1.1 (link: 1)
 * Zero-dependency universal JS module (works via file://, http://, or Node.js).
 *
 * Service UUID:  8E7F1A50-0871-4A2C-9D4B-6A1B5C0E0001
 * CAPTIONS UUID: 8E7F1A50-0871-4A2C-9D4B-6A1B5C0E0002 (host -> glasses, write)
 * SENSORS UUID:  8E7F1A50-0871-4A2C-9D4B-6A1B5C0E0003 (glasses -> host, notify)
 * AUDIO UUID:    8E7F1A50-0871-4A2C-9D4B-6A1B5C0E0004 (reserved)
 * ABOUT UUID:    8E7F1A50-0871-4A2C-9D4B-6A1B5C0E0005 (glasses -> host, read)
 * EVENTS UUID:   8E7F1A50-0871-4A2C-9D4B-6A1B5C0E0006 (reserved)
 */
(function (root, factory) {
  const api = factory();
  if (typeof module !== 'undefined' && module.exports) {
    module.exports = api;
  }
  if (root) {
    root.OpenGlassesProtocol = api;
  }
})(typeof globalThis !== 'undefined' ? globalThis : (typeof window !== 'undefined' ? window : this), function () {
  'use strict';

  const UUIDS = Object.freeze({
    SERVICE:  '8e7f1a50-0871-4a2c-9d4b-6a1b5c0e0001',
    CAPTIONS: '8e7f1a50-0871-4a2c-9d4b-6a1b5c0e0002',
    SENSORS:  '8e7f1a50-0871-4a2c-9d4b-6a1b5c0e0003',
    AUDIO:    '8e7f1a50-0871-4a2c-9d4b-6a1b5c0e0004',
    ABOUT:    '8e7f1a50-0871-4a2c-9d4b-6a1b5c0e0005',
    EVENTS:   '8e7f1a50-0871-4a2c-9d4b-6a1b5c0e0006',
  });

  const KIND = Object.freeze({
    LIVE:  1,
    FINAL: 2,
    CLEAR: 3,
    NOTE:  4,
    ALERT: 5,
    CARD:  6,
    RADAR: 7,
  });

  const KIND_NAMES = Object.freeze({
    1: 'LIVE',
    2: 'FINAL',
    3: 'CLEAR',
    4: 'NOTE',
    5: 'ALERT',
    6: 'CARD',
    7: 'RADAR',
  });

  const ALERT_CODE = Object.freeze({
    GENERIC:   0,
    ALARM:     1,
    SIREN:     2,
    DOORBELL:  3,
    KNOCK:     4,
    NAME:      5,
    BABY:      6,
    DOG:       7,
    LOUD_ROOM: 8,
  });

  const ALERT_CODE_NAMES = Object.freeze([
    'GENERIC',
    'ALARM/SMOKE',
    'SIREN',
    'DOORBELL',
    'KNOCK',
    'NAME CALLOUT',
    'BABY CRY',
    'DOG BARK',
    'LOUD ROOM',
  ]);

  const SEVERITY = Object.freeze({
    INFO:     0,
    NOTICE:   1,
    URGENT:   2,
    CRITICAL: 3,
  });

  const SEVERITY_NAMES = Object.freeze(['INFO', 'NOTICE', 'URGENT', 'CRITICAL']);

  const CARD_SLOT = Object.freeze({
    EPHEMERAL:  0,
    FOLLOWUP:   1,
    COMMISSION: 2,
    STATUS:     3,
    PLUGIN_1:   4,
  });

  const CARD_SLOT_NAMES = Object.freeze({
    0: 'ephemeral',
    1: 'followup',
    2: 'commission',
    3: 'status',
  });

  // bits 3..4 of CARD flags: 0=sticky, 1=6s, 2=15s, 3=60s
  const CARD_TTL_MS = Object.freeze([0, 6000, 15000, 60000]);
  const CARD_TTL_LABELS = Object.freeze(['sticky', '6s', '15s', '60s']);

  const BEARING_UNKNOWN = 0x80; // -128 signed
  const GLANCE_ENTER_DEG = 18.0;
  const GLANCE_EXIT_DEG = 13.0;
  const CAPTION_TIMEOUT_MS = 20000;

  const textEncoder = new TextEncoder();
  const textDecoder = new TextDecoder('utf-8', { fatal: false });

  function clamp(val, lo, hi) {
    return val < lo ? lo : (val > hi ? hi : val);
  }

  function wrapAngleDeg(deg) {
    let a = ((deg + 180) % 360 + 360) % 360 - 180;
    return a;
  }

  function encodeBearing(deg) {
    if (deg === null || deg === undefined || Number.isNaN(Number(deg))) {
      return BEARING_UNKNOWN;
    }
    const wrapped = wrapAngleDeg(Number(deg));
    const steps = clamp(Math.round(wrapped / 2), -127, 127);
    return steps & 0xff;
  }

  function decodeBearing(byteVal) {
    const b = byteVal & 0xff;
    const signed = b > 127 ? b - 256 : b;
    return signed === -128 ? null : signed * 2;
  }

  function arrowForDegrees(deg) {
    if (deg === null || deg === undefined || Number.isNaN(deg)) return '';
    const a = Math.abs(deg);
    if (a > 135) return 'behind';
    if (a < 25) return 'ahead';
    return deg < 0 ? 'left' : 'right';
  }

  function shortArrowForDegrees(deg) {
    if (deg === null || deg === undefined || Number.isNaN(deg)) return '*';
    const a = Math.abs(deg);
    if (a > 135) return 'v';
    if (a < 25) return '^';
    return deg < 0 ? '<' : '>';
  }

  function bytesToHex(bytes, sep) {
    const delimiter = sep === undefined ? ' ' : sep;
    const arr = bytes instanceof Uint8Array ? bytes : new Uint8Array(bytes);
    const out = new Array(arr.length);
    for (let i = 0; i < arr.length; i++) {
      out[i] = arr[i].toString(16).toUpperCase().padStart(2, '0');
    }
    return out.join(delimiter);
  }

  function hexToBytes(hexStr) {
    const cleaned = String(hexStr || '').replace(/0x/gi, '').replace(/[^0-9a-fA-F]/g, '');
    if (cleaned.length % 2 !== 0) {
      throw new Error('Hex string must contain an even number of hex digits');
    }
    const out = new Uint8Array(cleaned.length / 2);
    for (let i = 0; i < out.length; i++) {
      out[i] = parseInt(cleaned.slice(i * 2, i * 2 + 2), 16);
    }
    return out;
  }

  /**
   * Splits UTF-8 text strictly on Unicode code-point boundaries into
   * BLE ATT-sized frames with the 4-byte header [kind, arg1, bearing, flags].
   * Bit 0 of flags is set on every chunk except the last.
   */
  function chunkFrames(header, text, mtu) {
    const effectiveMtu = Math.max(23, Number(mtu) || 247);
    const maxFrameBytes = Math.max(20, effectiveMtu - 3);
    const maxPayloadBytes = Math.max(16, maxFrameBytes - 4);

    const h0 = header[0] & 0xff;
    const h1 = header[1] & 0xff;
    const h2 = header[2] & 0xff;
    const baseFlags = header[3] & 0xfe; // clear bit 0; managed per chunk

    const str = text == null ? '' : String(text);
    if (str.length === 0) {
      return [new Uint8Array([h0, h1, h2, baseFlags])];
    }

    const codePoints = Array.from(str);
    const chunks = [];
    let currentBytes = [];

    for (let i = 0; i < codePoints.length; i++) {
      const encodedChar = textEncoder.encode(codePoints[i]);
      if (currentBytes.length > 0 && currentBytes.length + encodedChar.length > maxPayloadBytes) {
        chunks.push(new Uint8Array(currentBytes));
        currentBytes = [];
      }
      for (let j = 0; j < encodedChar.length; j++) {
        currentBytes.push(encodedChar[j]);
      }
    }
    if (currentBytes.length > 0 || chunks.length === 0) {
      chunks.push(new Uint8Array(currentBytes));
    }

    const frames = new Array(chunks.length);
    for (let i = 0; i < chunks.length; i++) {
      const isMore = i < chunks.length - 1;
      const payload = chunks[i];
      const frame = new Uint8Array(4 + payload.length);
      frame[0] = h0;
      frame[1] = h1;
      frame[2] = h2;
      frame[3] = isMore ? (baseFlags | 0x01) : baseFlags;
      frame.set(payload, 4);
      frames[i] = frame;
    }
    return frames;
  }

  function encodeCaption(opts) {
    const o = opts || {};
    const kind = (o.kind !== undefined ? o.kind : KIND.LIVE) & 0xff;
    const arg1 = (o.arg1 !== undefined ? o.arg1 : (o.speaker || 0)) & 0xff;
    const bearingByte = o.bearingByte !== undefined ? (o.bearingByte & 0xff) : encodeBearing(o.bearing);
    const flags = (o.flags || 0) & 0xfe;
    return chunkFrames([kind, arg1, bearingByte, flags], o.text || '', o.mtu || 247);
  }

  function encodeAlert(opts) {
    const o = opts || {};
    const code = clamp(Number(o.code || 0), 0, 255) & 0xff;
    const severity = clamp(Number(o.severity !== undefined ? o.severity : SEVERITY.NOTICE), 0, 3);
    const clear = Boolean(o.clear);
    const bearingByte = encodeBearing(o.bearing);
    const flags = ((severity & 0x03) << 1) | (clear ? 0x08 : 0);
    return chunkFrames([KIND.ALERT, code, bearingByte, flags], clear ? '' : (o.text || ''), o.mtu || 247);
  }

  function encodeCard(opts) {
    const o = opts || {};
    const slot = clamp(Number(o.slot || 0), 0, 15) & 0x0f;
    const glanceOnly = Boolean(o.glanceOnly);
    const clear = Boolean(o.clear);
    const ttlCode = clamp(Number(o.ttlCode || 0), 0, 3);
    const bearingByte = encodeBearing(o.bearing);
    const flags = (glanceOnly ? 0x02 : 0) | (clear ? 0x04 : 0) | ((ttlCode & 0x03) << 3);
    let bodyText = '';
    if (!clear) {
      if (typeof o.text === 'string') {
        bodyText = o.text;
      } else {
        const parts = [];
        if (o.title !== undefined && o.title !== null && String(o.title).length > 0) {
          parts.push(String(o.title));
        }
        if (Array.isArray(o.lines)) {
          for (let i = 0; i < o.lines.length; i++) {
            parts.push(String(o.lines[i]));
          }
        }
        bodyText = parts.join('\n');
      }
    }
    return chunkFrames([KIND.CARD, slot, bearingByte, flags], bodyText, o.mtu || 247);
  }

  function formatRadarTokens(pips, turnLabel) {
    const tokens = [];
    if (Array.isArray(pips)) {
      for (let i = 0; i < pips.length && tokens.length < 6; i++) {
        const p = pips[i];
        const id = clamp(Number(p.id || (i + 1)), 1, 255);
        const deg = Math.round(wrapAngleDeg(Number(p.bearingDeg || 0)));
        const rawLabel = String(p.label || ('S' + id)).replace(/[|:]/g, '').replace(/\*+$/, '');
        const star = p.active ? '*' : '';
        tokens.push(id + ':' + deg + ':' + rawLabel + star);
      }
    }
    if (turnLabel && String(turnLabel).trim().length > 0) {
      tokens.push('T:' + String(turnLabel).replace(/\|/g, ' ').trim());
    }
    return tokens.join('|');
  }

  function parseRadarTokens(text) {
    const pips = [];
    let turnLabel = '';
    if (!text) return { pips, turnLabel };
    const tokens = String(text).split('|');
    for (let i = 0; i < tokens.length; i++) {
      const tok = tokens[i].trim();
      if (!tok) continue;
      if (tok.startsWith('T:') || tok.startsWith('t:')) {
        turnLabel = tok.slice(2).trim();
        continue;
      }
      if (pips.length >= 6) continue;
      const c1 = tok.indexOf(':');
      if (c1 <= 0) continue;
      const c2 = tok.indexOf(':', c1 + 1);
      if (c2 <= c1) continue;
      const id = parseInt(tok.slice(0, c1), 10);
      const bearingDeg = parseInt(tok.slice(c1 + 1, c2), 10);
      let label = tok.slice(c2 + 1).trim();
      if (Number.isNaN(id) || Number.isNaN(bearingDeg)) continue;
      let active = false;
      if (label.endsWith('*')) {
        active = true;
        label = label.slice(0, -1);
      }
      pips.push({ id, bearingDeg, label, active });
    }
    return { pips, turnLabel };
  }

  function encodeRadar(opts) {
    const o = opts || {};
    const activeSpeaker = clamp(Number(o.activeSpeaker || 0), 0, 255) & 0xff;
    const bearingByte = encodeBearing(o.bearing);
    const flags =
      (o.takeTurns ? 0x02 : 0) |
      (o.yourTurn ? 0x04 : 0) |
      (o.warn5s ? 0x08 : 0);
    const text = typeof o.text === 'string'
      ? o.text
      : formatRadarTokens(o.pips || [], o.turnLabel || '');
    return chunkFrames([KIND.RADAR, activeSpeaker, bearingByte, flags], text, o.mtu || 247);
  }

  function encodeSensors(opts) {
    const o = opts || {};
    const includeExt = Boolean(o.includeExt);
    const buf = new Uint8Array(includeExt ? 16 : 12);
    const view = new DataView(buf.buffer);

    const yaw100 = clamp(Math.round((Number(o.yaw) || 0) * 100), -32767, 32767);
    const pitch100 = clamp(Math.round((Number(o.pitch) || 0) * 100), -32767, 32767);
    const roll100 = clamp(Math.round((Number(o.roll) || 0) * 100), -32767, 32767);
    const vb100 = (o.voiceBearing === null || o.voiceBearing === undefined || Number.isNaN(Number(o.voiceBearing)))
      ? 0x7fff
      : clamp(Math.round(Number(o.voiceBearing) * 100), -32767, 32766);
    const ve100 = (o.voiceElevation === null || o.voiceElevation === undefined || Number.isNaN(Number(o.voiceElevation)))
      ? 0x7fff
      : clamp(Math.round(Number(o.voiceElevation) * 100), -32767, 32766);
    const distCm = clamp(Math.round(Number(o.voiceDistanceCm) || 0), 0, 65535);

    view.setInt16(0, yaw100, true);
    view.setInt16(2, pitch100, true);
    view.setInt16(4, roll100, true);
    view.setInt16(6, vb100, true);
    view.setInt16(8, ve100, true);
    view.setUint16(10, distCm, true);

    if (includeExt) {
      buf[12] = clamp(Math.round(Number(o.ambientDb) || 0), 0, 255) & 0xff;
      buf[13] = (Number(o.statusBits) || 0) & 0xff;
      const rssi = clamp(Math.round(Number(o.auxRssi !== undefined ? o.auxRssi : -128)), -128, 127);
      buf[14] = rssi & 0xff;
      buf[15] = (Number(o.reserved) || 0) & 0xff;
    }
    return buf;
  }

  function decodeSensorsFrame(input) {
    const bytes = typeof input === 'string' ? hexToBytes(input) : new Uint8Array(input);
    if (bytes.length < 8) {
      throw new Error('SENSORS frame must be at least 8 bytes');
    }
    const view = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
    const yaw = view.getInt16(0, true) / 100;
    const pitch = view.getInt16(2, true) / 100;
    const roll = view.getInt16(4, true) / 100;
    const rawVb = view.getInt16(6, true);
    const voiceBearing = rawVb === 0x7fff ? null : rawVb / 100;

    let voiceElevation = null;
    let voiceDistanceCm = 0;
    if (bytes.length >= 12) {
      const rawVe = view.getInt16(8, true);
      voiceElevation = rawVe === 0x7fff ? null : rawVe / 100;
      voiceDistanceCm = view.getUint16(10, true);
    }

    const hasExt = bytes.length >= 16;
    const ambientDb = hasExt ? bytes[12] : null;
    const statusBits = hasExt ? bytes[13] : null;
    const auxRssi = hasExt ? (bytes[14] > 127 ? bytes[14] - 256 : bytes[14]) : null;
    const reserved = hasExt ? bytes[15] : null;

    return {
      yaw,
      pitch,
      roll,
      voiceBearing,
      voiceElevation,
      voiceDistanceCm,
      hasExt,
      ambientDb,
      statusBits,
      auxRssi,
      reserved,
      length: bytes.length,
      rawHex: bytesToHex(bytes),
    };
  }

  function decodeCaptionFrame(input) {
    const bytes = typeof input === 'string' ? hexToBytes(input) : new Uint8Array(input);
    if (bytes.length < 4) {
      throw new Error('CAPTIONS frame must be at least 4 bytes');
    }
    const kind = bytes[0];
    const arg1 = bytes[1];
    const bearingByte = bytes[2];
    const flags = bytes[3];
    const payloadBytes = bytes.slice(4);
    const text = textDecoder.decode(payloadBytes);
    const bearingDeg = decodeBearing(bearingByte);
    const more = Boolean(flags & 0x01);

    const decoded = {};
    if (kind === KIND.LIVE || kind === KIND.FINAL || kind === KIND.CLEAR || kind === KIND.NOTE) {
      decoded.speaker = arg1;
    } else if (kind === KIND.ALERT) {
      decoded.alertCode = arg1;
      decoded.alertCodeName = ALERT_CODE_NAMES[arg1] || ('CODE_' + arg1);
      decoded.severity = (flags >> 1) & 0x03;
      decoded.severityName = SEVERITY_NAMES[decoded.severity];
      decoded.clearAlert = Boolean(flags & 0x08);
      decoded.ttlMs = decoded.severity >= 2 ? 8000 : 4000;
    } else if (kind === KIND.CARD) {
      decoded.slot = arg1 & 0x0f;
      decoded.slotName = CARD_SLOT_NAMES[decoded.slot] || ('plugin-' + decoded.slot);
      decoded.glanceOnly = Boolean(flags & 0x02);
      decoded.clearSlot = Boolean(flags & 0x04);
      decoded.ttlCode = (flags >> 3) & 0x03;
      decoded.ttlMs = CARD_TTL_MS[decoded.ttlCode];
      decoded.ttlLabel = CARD_TTL_LABELS[decoded.ttlCode];
      const split = text.split('\n');
      decoded.title = split[0] || '';
      decoded.lines = split.slice(1, 4);
    } else if (kind === KIND.RADAR) {
      decoded.activeSpeaker = arg1;
      decoded.takeTurns = Boolean(flags & 0x02);
      decoded.yourTurn = Boolean(flags & 0x04);
      decoded.warn5s = Boolean(flags & 0x08);
      const parsed = parseRadarTokens(text);
      decoded.pips = parsed.pips;
      decoded.turnLabel = parsed.turnLabel;
    }

    return {
      kind,
      kindName: KIND_NAMES[kind] || ('UNKNOWN_' + kind),
      arg1,
      bearingByte,
      bearingDeg,
      flags,
      more,
      text,
      payloadBytes,
      length: bytes.length,
      rawHex: bytesToHex(bytes),
      bytes,
      decoded,
    };
  }

  /**
   * Reassemble one or more chunked CAPTIONS frames into a single logical message.
   */
  function reassembleFrames(frameOrFrames) {
    const list = Array.isArray(frameOrFrames) ? frameOrFrames : [frameOrFrames];
    if (list.length === 0) return null;
    const first = list[0] instanceof Uint8Array || typeof list[0] === 'string'
      ? decodeCaptionFrame(list[0])
      : list[0];
    if (list.length === 1) return first;

    let combined = '';
    for (let i = 0; i < list.length; i++) {
      const f = list[i] instanceof Uint8Array || typeof list[i] === 'string'
        ? decodeCaptionFrame(list[i])
        : list[i];
      combined += f.text;
    }
    const last = list[list.length - 1] instanceof Uint8Array || typeof list[list.length - 1] === 'string'
      ? decodeCaptionFrame(list[list.length - 1])
      : list[list.length - 1];
    const header = new Uint8Array([last.kind, last.arg1, last.bearingByte, last.flags & 0xfe]);
    const payload = textEncoder.encode(combined);
    const merged = new Uint8Array(4 + payload.length);
    merged.set(header, 0);
    merged.set(payload, 4);
    return decodeCaptionFrame(merged);
  }

  /**
   * Protocol Rule 4 graceful fallback when target ABOUT.kinds is [1,2,3,4] (legacy v0.4.0).
   * Accepts a single Uint8Array, array of Uint8Array chunks, or decoded frame object.
   * Returns { frames: Uint8Array[], action: 'passthrough'|'downgraded'|'skipped', reason: string }.
   */
  function downgradeForV04(frameOrFrames, supportedKinds, mtu) {
    const kinds = Array.isArray(supportedKinds) ? supportedKinds : [1, 2, 3, 4];
    const effectiveMtu = mtu || 247;
    const logical = reassembleFrames(frameOrFrames);
    if (!logical) {
      return { frames: [], action: 'skipped', reason: 'Empty frame input' };
    }

    if (kinds.indexOf(logical.kind) !== -1) {
      const origList = Array.isArray(frameOrFrames)
        ? frameOrFrames.map(function (f) { return f instanceof Uint8Array ? f : (f.bytes || hexToBytes(f)); })
        : [logical.bytes];
      return {
        frames: origList,
        action: 'passthrough',
        reason: 'Target supports kind ' + logical.kind + ' (' + logical.kindName + ')',
      };
    }

    const fallbackKind = kinds.indexOf(KIND.NOTE) !== -1 ? KIND.NOTE : KIND.FINAL;

    if (logical.kind === KIND.ALERT) {
      if (logical.decoded.clearAlert) {
        return {
          frames: [],
          action: 'skipped',
          reason: 'Rule 4 fallback: v0.4.0 has no alert overlay to clear (skipped)',
        };
      }
      const label = logical.text || logical.decoded.alertCodeName || 'ALERT';
      const noteText = '[ALERT] ' + label;
      const frames = encodeCaption({
        kind: fallbackKind,
        speaker: 0,
        bearing: null,
        text: noteText,
        mtu: effectiveMtu,
      });
      return {
        frames,
        action: 'downgraded',
        reason: 'Rule 4 fallback: ALERT (5) downgraded to NOTE (' + fallbackKind + ') "' + noteText + '"',
      };
    }

    if (logical.kind === KIND.CARD) {
      if (logical.decoded.clearSlot) {
        return {
          frames: [],
          action: 'skipped',
          reason: 'Rule 4 fallback: v0.4.0 has no card slots (clear skipped)',
        };
      }
      if (logical.decoded.glanceOnly) {
        return {
          frames: [],
          action: 'skipped',
          reason: 'Rule 4 fallback: glance_only CARD skipped on v0.4.0 to avoid interrupting speech',
        };
      }
      const parts = [logical.decoded.title].concat(logical.decoded.lines || [])
        .map(function (s) { return String(s || '').trim(); })
        .filter(Boolean);
      const summary = parts.slice(0, 2).join(': ').slice(0, 84) || 'CARD';
      const frames = encodeCaption({
        kind: fallbackKind,
        speaker: 0,
        bearing: null,
        text: summary,
        mtu: effectiveMtu,
      });
      return {
        frames,
        action: 'downgraded',
        reason: 'Rule 4 fallback: CARD (6) downgraded to single-line NOTE (' + fallbackKind + ')',
      };
    }

    if (logical.kind === KIND.RADAR) {
      return {
        frames: [],
        action: 'skipped',
        reason: 'Rule 4 fallback: RADAR (7) skipped cleanly on v0.4.0',
      };
    }

    return {
      frames: [],
      action: 'skipped',
      reason: 'Rule 4 fallback: unsupported kind ' + logical.kind + ' skipped',
    };
  }

  /**
   * VirtualGlassesState: Mirrors firmware/src/hud_modes.h behavior exactly.
   */
  class VirtualGlassesState {
    constructor(opts) {
      const o = opts || {};
      this.firmwareVersion = o.firmwareVersion || '0.5.0';
      this.supportedKinds = o.supportedKinds
        ? o.supportedKinds.slice()
        : (this.firmwareVersion === '0.4.0' ? [1, 2, 3, 4] : [1, 2, 3, 4, 5, 6, 7]);
      this.connected = o.connected !== undefined ? Boolean(o.connected) : true;
      this.hasMotion = true;
      this.hasCamera = true;
      this.mics = o.mics || 'row';
      this.reset();
    }

    setFirmwareProfile(version) {
      if (version === '0.4.0') {
        this.firmwareVersion = '0.4.0';
        this.supportedKinds = [1, 2, 3, 4];
        // v0.4.0 does not retain v1.1 overlay states
        this.alert.active = false;
        for (let i = 0; i < 16; i++) this.cards[i].active = false;
        this.radar.active = false;
        this.radar.pips = [];
        this.radar.turnLabel = '';
      } else {
        this.firmwareVersion = '0.5.0';
        this.supportedKinds = [1, 2, 3, 4, 5, 6, 7];
      }
    }

    getAboutObject() {
      return {
        link: 1,
        firmware: this.firmwareVersion,
        screen: [128, 64],
        motion: this.hasMotion,
        mics: this.mics,
        camera: this.hasCamera,
        kinds: this.supportedKinds.slice(),
        ai: ['voice-direction', 'face-distance'],
      };
    }

    reset() {
      this.liveText = '';
      this.lastFinal = '';
      this.speaker = 0;
      this.captionBearingKnown = false;
      this.captionBearing = 0;
      this.lastCaptionAt = 0;

      this.pendingKind = 0;
      this.pendingChunks = [];

      this.alert = {
        active: false,
        code: 0,
        severity: 0,
        bearingKnown: false,
        bearing: 0,
        text: '',
        startedAtMs: 0,
        expiresAtMs: 0,
      };

      this.cards = [];
      for (let i = 0; i < 16; i++) {
        this.cards.push({
          slot: i,
          active: false,
          title: '',
          lines: [],
          glanceOnly: false,
          bearingKnown: false,
          bearing: 0,
          ttlCode: 0,
          expiresAtMs: 0,
          updatedAtMs: 0,
        });
      }

      this.radar = {
        active: false,
        activeSpeaker: 0,
        bearingKnown: false,
        bearing: 0,
        takeTurns: false,
        yourTurn: false,
        warn5s: false,
        pips: [],
        turnLabel: '',
        updatedAtMs: 0,
      };

      this.glanceActive = false;
      this.yawDeg = 0;
      this.pitchDeg = 0;
      this.rollDeg = 0;
      this.voiceBearing = null;
      this.voiceAt = 0;
      this.ambientDb = 48;
      this.ignoredUnknownFrames = 0;
    }

    /**
     * Feeds a single raw BLE CAPTIONS frame into the glasses state machine.
     * Validates kind FIRST so unknown kinds never corrupt speaker/bearing/captions.
     */
    feedFrame(input, nowMs) {
      const now = nowMs !== undefined ? nowMs : Date.now();
      const bytes = typeof input === 'string' ? hexToBytes(input) : new Uint8Array(input);
      if (bytes.length < 4) return { accepted: false, reason: 'short_frame' };

      const kind = bytes[0];
      const arg1 = bytes[1];
      const bearingDeg = decodeBearing(bytes[2]);
      const bearingKnown = bearingDeg !== null;
      const flags = bytes[3];
      const more = Boolean(flags & 0x01);

      // CRITICAL v0.5.0 isolation rule: validate kind BEFORE mutating any state.
      if (this.supportedKinds.indexOf(kind) === -1) {
        this.ignoredUnknownFrames++;
        return { accepted: false, reason: 'unknown_kind', kind };
      }

      // Multi-frame UTF-8 reassembly: discard stale buffer if kind changed mid-stream.
      if (this.pendingKind !== 0 && this.pendingKind !== kind) {
        this.pendingKind = 0;
        this.pendingChunks = [];
      }

      const payload = bytes.slice(4);
      if (more) {
        this.pendingKind = kind;
        this.pendingChunks.push(payload);
        return { accepted: true, buffered: true, kind };
      }

      let fullPayload = payload;
      if (this.pendingChunks.length > 0) {
        let totalLen = payload.length;
        for (let i = 0; i < this.pendingChunks.length; i++) {
          totalLen += this.pendingChunks[i].length;
        }
        fullPayload = new Uint8Array(totalLen);
        let offset = 0;
        for (let i = 0; i < this.pendingChunks.length; i++) {
          fullPayload.set(this.pendingChunks[i], offset);
          offset += this.pendingChunks[i].length;
        }
        fullPayload.set(payload, offset);
        this.pendingKind = 0;
        this.pendingChunks = [];
      }

      const text = textDecoder.decode(fullPayload);

      if (kind === KIND.LIVE) {
        this.speaker = arg1;
        this.captionBearingKnown = bearingKnown;
        this.captionBearing = bearingKnown ? bearingDeg : 0;
        this.liveText = text;
        this.lastCaptionAt = now;
      } else if (kind === KIND.FINAL) {
        this.speaker = arg1;
        this.captionBearingKnown = bearingKnown;
        this.captionBearing = bearingKnown ? bearingDeg : 0;
        this.lastFinal = text;
        this.liveText = '';
        this.lastCaptionAt = now;
      } else if (kind === KIND.CLEAR) {
        this.liveText = '';
        this.lastFinal = '';
        this.speaker = 0;
        this.captionBearingKnown = false;
        this.captionBearing = 0;
      } else if (kind === KIND.NOTE) {
        this.lastFinal = text;
        this.liveText = '';
        this.speaker = 0;
        this.captionBearingKnown = false;
        this.captionBearing = 0;
        this.lastCaptionAt = now;
      } else if (kind === KIND.ALERT) {
        const clearAlert = Boolean(flags & 0x08);
        if (clearAlert) {
          this.alert.active = false;
        } else {
          const severity = (flags >> 1) & 0x03;
          const ttlMs = severity >= 2 ? 8000 : 4000;
          this.alert = {
            active: true,
            code: arg1,
            severity,
            bearingKnown,
            bearing: bearingKnown ? bearingDeg : 0,
            text: text || ALERT_CODE_NAMES[arg1] || 'ALERT',
            startedAtMs: now,
            expiresAtMs: now + ttlMs,
          };
        }
        // Explicitly preserves this.lastFinal, this.liveText, this.speaker!
      } else if (kind === KIND.CARD) {
        const slot = arg1 & 0x0f;
        const clearSlot = Boolean(flags & 0x04);
        if (clearSlot) {
          this.cards[slot].active = false;
        } else {
          const glanceOnly = Boolean(flags & 0x02);
          const ttlCode = (flags >> 3) & 0x03;
          const ttlMs = CARD_TTL_MS[ttlCode];
          const split = text.split('\n');
          this.cards[slot] = {
            slot,
            active: true,
            title: split[0] || '',
            lines: split.slice(1, 4),
            glanceOnly,
            bearingKnown,
            bearing: bearingKnown ? bearingDeg : 0,
            ttlCode,
            expiresAtMs: ttlMs > 0 ? now + ttlMs : 0,
            updatedAtMs: now,
          };
        }
      } else if (kind === KIND.RADAR) {
        const parsed = parseRadarTokens(text);
        const takeTurns = Boolean(flags & 0x02);
        const yourTurn = Boolean(flags & 0x04);
        const warn5s = Boolean(flags & 0x08);
        this.radar = {
          active: parsed.pips.length > 0 || parsed.turnLabel.length > 0 || takeTurns,
          activeSpeaker: arg1,
          bearingKnown,
          bearing: bearingKnown ? bearingDeg : 0,
          takeTurns,
          yourTurn,
          warn5s,
          pips: parsed.pips,
          turnLabel: parsed.turnLabel,
          updatedAtMs: now,
        };
      }

      return { accepted: true, buffered: false, kind, text };
    }

    tick(nowMs, pitchDeg) {
      const now = nowMs !== undefined ? nowMs : Date.now();
      if (pitchDeg !== undefined && !Number.isNaN(Number(pitchDeg))) {
        this.pitchDeg = Number(pitchDeg);
      }

      // Pitch hysteresis: > +18 deg enters glance, < +13 deg exits glance
      if (!this.glanceActive && this.pitchDeg > GLANCE_ENTER_DEG) {
        this.glanceActive = true;
      } else if (this.glanceActive && this.pitchDeg < GLANCE_EXIT_DEG) {
        this.glanceActive = false;
      }

      // Expire alert TTL
      if (this.alert.active && this.alert.expiresAtMs > 0 && now >= this.alert.expiresAtMs) {
        this.alert.active = false;
      }

      // Expire card slot TTLs
      for (let i = 0; i < 16; i++) {
        const c = this.cards[i];
        if (c.active && c.expiresAtMs > 0 && now >= c.expiresAtMs) {
          c.active = false;
        }
      }
    }

    getActiveCard(glanceOnly) {
      let best = null;
      for (let i = 0; i < 16; i++) {
        const c = this.cards[i];
        if (!c.active) continue;
        if (Boolean(c.glanceOnly) !== Boolean(glanceOnly)) continue;
        if (!best || c.updatedAtMs >= best.updatedAtMs) {
          best = c;
        }
      }
      return best;
    }

    hasActiveCaptions(nowMs) {
      const now = nowMs !== undefined ? nowMs : Date.now();
      return Boolean((this.liveText.length || this.lastFinal.length) && (now - this.lastCaptionAt < CAPTION_TIMEOUT_MS));
    }

    activeView(nowMs) {
      const now = nowMs !== undefined ? nowMs : Date.now();
      if (this.alert.active) return 'ALERT';
      const glanceCard = this.getActiveCard(true);
      if (this.glanceActive && glanceCard) return 'GLANCE_CARD';
      const activeCard = this.getActiveCard(false);
      if (activeCard) return 'ACTIVE_CARD';
      if (this.hasActiveCaptions(now)) return 'CAPTIONS';
      if (glanceCard) return 'GLANCE_CARD';
      return 'STATUS';
    }
  }

  /**
   * Optional Web Bluetooth client for real ESP32-S3 glasses.
   * Stays inert if navigator.bluetooth is unavailable.
   */
  class WebBleGlassesClient {
    constructor(callbacks) {
      this.cb = callbacks || {};
      this.device = null;
      this.server = null;
      this.captionsChar = null;
      this.sensorsChar = null;
      this.aboutChar = null;
      this.about = null;
      this.connected = false;
    }

    static isSupported() {
      return typeof navigator !== 'undefined' && Boolean(navigator.bluetooth);
    }

    async connect() {
      if (!WebBleGlassesClient.isSupported()) {
        throw new Error('Web Bluetooth is not available in this browser or context');
      }
      this.device = await navigator.bluetooth.requestDevice({
        filters: [{ services: [UUIDS.SERVICE] }],
      });
      this.device.addEventListener('gattserverdisconnected', () => {
        this.connected = false;
        if (this.cb.onDisconnect) this.cb.onDisconnect();
      });

      this.server = await this.device.gatt.connect();
      const service = await this.server.getPrimaryService(UUIDS.SERVICE);
      this.captionsChar = await service.getCharacteristic(UUIDS.CAPTIONS);

      try {
        this.aboutChar = await service.getCharacteristic(UUIDS.ABOUT);
        const val = await this.aboutChar.readValue();
        const jsonStr = textDecoder.decode(new Uint8Array(val.buffer, val.byteOffset, val.byteLength));
        this.about = JSON.parse(jsonStr);
      } catch (_) {
        this.about = { link: 1, firmware: 'unknown', kinds: [1, 2, 3] };
      }

      try {
        this.sensorsChar = await service.getCharacteristic(UUIDS.SENSORS);
        await this.sensorsChar.startNotifications();
        this.sensorsChar.addEventListener('characteristicvaluechanged', (ev) => {
          const dv = ev.target.value;
          const bytes = new Uint8Array(dv.buffer, dv.byteOffset, dv.byteLength);
          try {
            const report = decodeSensorsFrame(bytes);
            if (this.cb.onSensors) this.cb.onSensors(report, bytes);
          } catch (_) {
            // Ignore malformed notification
          }
        });
      } catch (_) {
        this.sensorsChar = null;
      }

      this.connected = true;
      if (this.cb.onConnect) this.cb.onConnect(this.about, this.device.name || 'HearAura Glasses');
      return this.about;
    }

    async sendFrames(frames) {
      if (!this.connected || !this.captionsChar) return false;
      const list = Array.isArray(frames) ? frames : [frames];
      for (let i = 0; i < list.length; i++) {
        const chunk = list[i];
        if (this.captionsChar.writeValueWithoutResponse) {
          await this.captionsChar.writeValueWithoutResponse(chunk);
        } else {
          await this.captionsChar.writeValue(chunk);
        }
      }
      return true;
    }

    disconnect() {
      if (this.device && this.device.gatt && this.device.gatt.connected) {
        this.device.gatt.disconnect();
      }
      this.connected = false;
    }
  }

  /**
   * Optional local bridge.py SSE + HTTP sync client.
   * Stays completely silent when opened via file:// unless explicitly connected.
   */
  class BridgeSyncClient {
    constructor(opts) {
      const o = opts || {};
      this.baseUrl = (o.baseUrl || '').replace(/\/+$/, '');
      this.onFrame = o.onFrame || null;
      this.onStatus = o.onStatus || null;
      this.es = null;
      this.connected = false;
      this.sourceId = 'sim-' + Math.random().toString(36).slice(2, 8);
    }

    static isHttpServed() {
      return typeof location !== 'undefined' && (location.protocol === 'http:' || location.protocol === 'https:');
    }

    connect(overrideUrl) {
      if (overrideUrl) {
        this.baseUrl = String(overrideUrl).replace(/\/+$/, '');
      }
      if (!this.baseUrl) {
        if (BridgeSyncClient.isHttpServed()) {
          this.baseUrl = location.origin;
        } else {
          this.baseUrl = 'http://127.0.0.1:8765';
        }
      }
      this.disconnect();
      if (typeof EventSource === 'undefined') return;

      const handleRawData = (raw) => {
        if (!raw || !this.onFrame) return;
        try {
          const msg = JSON.parse(raw);
          if (msg && msg.sourceId === this.sourceId) return; // ignore own echo
          if (Array.isArray(msg.frames)) {
            const byteFrames = msg.frames.map(function (f) {
              return typeof f === 'string' ? hexToBytes(f) : new Uint8Array(f);
            });
            this.onFrame(byteFrames, msg);
            return;
          }
          if (typeof msg.hex === 'string') {
            this.onFrame([hexToBytes(msg.hex)], msg);
            return;
          }
          if (Array.isArray(msg.bytes)) {
            this.onFrame([new Uint8Array(msg.bytes)], msg);
            return;
          }
          if (typeof msg.kind === 'number') {
            const encoded = encodeCaption({
              kind: msg.kind,
              arg1: msg.arg1 !== undefined ? msg.arg1 : (msg.speaker || 0),
              bearing: msg.bearing !== undefined ? msg.bearing : null,
              flags: msg.flags || 0,
              text: msg.text || '',
            });
            this.onFrame(encoded, msg);
          }
        } catch (_) {
          // Fallback: treat payload as raw hex string if valid
          const trimmed = String(raw).trim();
          if (/^[0-9a-fA-F\s]+$/.test(trimmed) && trimmed.replace(/\s+/g, '').length >= 8) {
            try {
              this.onFrame([hexToBytes(trimmed)], { hex: trimmed });
            } catch (__) {
              // ignore non-frame SSE heartbeat
            }
          }
        }
      };

      try {
        const es = new EventSource(this.baseUrl + '/events');
        this.es = es;
        es.onopen = () => {
          this.connected = true;
          if (this.onStatus) this.onStatus('connected', this.baseUrl);
        };
        es.onmessage = (ev) => handleRawData(ev.data);
        es.addEventListener('frame', (ev) => handleRawData(ev.data));
        es.onerror = () => {
          this.connected = false;
          if (this.onStatus) this.onStatus('offline', this.baseUrl);
        };
      } catch (_) {
        this.connected = false;
        if (this.onStatus) this.onStatus('offline', this.baseUrl);
      }
    }

    async postFrames(frames) {
      if (!this.connected || !this.baseUrl || typeof fetch === 'undefined') return false;
      const list = Array.isArray(frames) ? frames : [frames];
      if (list.length === 0) return false;
      try {
        const hexList = list.map(function (f) { return bytesToHex(f, ''); });
        const payload = hexList.length === 1
          ? { hex: hexList[0], sourceId: this.sourceId }
          : { frames: hexList, sourceId: this.sourceId };
        await fetch(this.baseUrl + '/frame', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(payload),
        });
        return true;
      } catch (_) {
        return false;
      }
    }

    disconnect() {
      if (this.es) {
        try { this.es.close(); } catch (_) {}
        this.es = null;
      }
      this.connected = false;
    }
  }

  // ===========================================================================
  // Draft 0.6 input back-channel (simulator only)
  // ===========================================================================
  // The simulator plays the glasses' side of Sensors and Events and posts them
  // to bridge.py --sim on POST /input. bridge.py re-emits them on GET /input
  // for agent-host. The glasses decide nothing: these are raw inputs, and the
  // host applies the approval and HOLD rules (docs/PROTOCOL.md, draft 0.6).

  const EVENT_KIND = Object.freeze({ SOUND: 1, INPUT: 2, GESTURE: 3 });
  const PAGER_VERBS = Object.freeze(['APPROVE', 'DENY', 'HOLD']);
  const PAGER_MODIFIERS = Object.freeze(['tap', 'long', 'triple', 'nod', 'shake']);
  const SIM_INPUT_IDLE_MS = 100;     // 10 Hz idle pose heartbeat
  const SIM_INPUT_TRACE_MS = 40;     // 25 Hz while a gesture trace plays
  const SIM_INPUT_TICK_MS = 20;
  const SIM_INPUT_RETRY_MS = 2000;   // pause after a refused or failed post
  const SIM_INPUT_MAX_QUEUE = 8;

  /** The per-run token from a URL fragment such as '#t=abc...', or null. */
  function parseSimToken(hash) {
    const m = /(?:^#?|&)t=([A-Za-z0-9_-]{16,128})(?:&|$)/.exec(String(hash || '').replace(/^#/, ''));
    return m ? m[1] : null;
  }

  /** Builds a pager label '<VERB> <prompt_id> <seq> [modifier]'. Throws on anything the grammar forbids. */
  function formatPagerLabel(verb, promptId, seq, modifier) {
    if (PAGER_VERBS.indexOf(verb) === -1) throw new Error('verb must be APPROVE, DENY or HOLD');
    if (!Number.isInteger(promptId) || promptId < 0 || promptId > 255) throw new Error('prompt_id must be 0..255');
    if (verb === 'HOLD' && promptId !== 0) throw new Error('HOLD uses prompt_id 0');
    if (verb !== 'HOLD' && promptId === 0) throw new Error('APPROVE and DENY use prompt_id 1..255');
    if (!Number.isInteger(seq) || seq < 0 || seq > 65535) throw new Error('seq must be 0..65535');
    if (modifier !== undefined && modifier !== null && PAGER_MODIFIERS.indexOf(modifier) === -1) {
      throw new Error('unknown modifier ' + modifier);
    }
    return verb + ' ' + promptId + ' ' + seq + (modifier ? ' ' + modifier : '');
  }

  function bytesToBase64(bytes) {
    const arr = bytes instanceof Uint8Array ? bytes : new Uint8Array(bytes);
    if (typeof btoa === 'function') {
      let bin = '';
      for (let i = 0; i < arr.length; i++) bin += String.fromCharCode(arr[i]);
      return btoa(bin);
    }
    return Buffer.from(arr).toString('base64');
  }

  function minJerk(u) {
    return u * u * u * (10 - 15 * u + 6 * u * u);
  }

  /** Samples keyframes [[t_ms, dYaw, dPitch], ...] every stepMs with minimum-jerk moves. */
  function renderPoseTrace(keys, stepMs) {
    const step = stepMs || SIM_INPUT_TRACE_MS;
    const out = [];
    const end = keys[keys.length - 1][0];
    let k = 0;
    for (let t = 0; t <= end + 1e-9; t += step) {
      while (k < keys.length - 2 && t > keys[k + 1][0]) k++;
      const a = keys[k];
      const b = keys[Math.min(k + 1, keys.length - 1)];
      const u = b[0] <= a[0] ? 1 : Math.min(1, Math.max(0, (t - a[0]) / (b[0] - a[0])));
      const e = minJerk(u);
      out.push({ dYaw: a[1] + (b[1] - a[1]) * e, dPitch: a[2] + (b[2] - a[2]) * e });
    }
    return out;
  }

  /** One nod: pitch dips 14 deg and comes back in about 0.4 s, yaw still. */
  function nodTrace(stepMs) {
    return renderPoseTrace([[0, 0, 0], [200, 0, -14], [400, 0, 0], [480, 0, 0]], stepMs);
  }

  /** One shake: three yaw reversals of +-16 deg (32 deg span), about 0.2 s apart. */
  function shakeTrace(stepMs) {
    return renderPoseTrace([[0, 0, 0], [160, 16, 0], [360, -16, 0], [560, 16, 0], [720, 0, 0], [800, 0, 0]], stepMs);
  }

  /** A post function for SimInputPump: POSTs JSON with the token and resolves to the HTTP status (0 on network error). */
  function makeSimInputPost(baseUrl, token, fetchFn) {
    const f = fetchFn || (typeof fetch !== 'undefined' ? fetch : null);
    const url = String(baseUrl || '').replace(/\/+$/, '') + '/input';
    return async function post(body) {
      if (!f) return 0;
      try {
        const res = await f(url, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json', 'X-Sim-Token': String(token || '') },
          body: JSON.stringify(body),
          cache: 'no-store',
        });
        return res.status;
      } catch (_) {
        return 0;
      }
    };
  }

  const SIM_INPUT_STATUS = Object.freeze({
    200: 'live',
    0: 'offline',
    403: 'bad-token',
    404: 'no-sim',
    409: 'ble-connected',
  });

  /**
   * Posts the simulator's head pose (10 Hz while idle, 25 Hz while a Nod or
   * Shake trace plays) and pager Events to bridge.py --sim. All timing comes
   * from injected now/setTimer so node tests can drive it with a fake clock.
   */
  class SimInputPump {
    constructor(opts) {
      const o = opts || {};
      this.post = o.post;
      this.getPose = o.getPose || function () { return { yaw: 0, pitch: 0, roll: 0 }; };
      this.now = o.now || function () { return Date.now(); };
      this.setTimer = o.setTimer || function (fn, ms) { return setInterval(fn, ms); };
      this.clearTimer = o.clearTimer || function (h) { clearInterval(h); };
      this.onStatus = o.onStatus || null;
      this.running = false;
      this.status = 'stopped';
      this.seq = 0;
      this._timer = null;
      this._queue = [];
      this._draining = false;
      this._trace = null;
    }

    start() {
      if (this.running) return;
      this.running = true;
      this.seq = 0; // per-connection counter, resets on every new connection
      this._trace = null;
      this._lastSensorsAt = -Infinity;
      this._pausedUntil = 0;
      this._timer = this.setTimer(() => this.tick(), SIM_INPUT_TICK_MS);
      this.tick();
    }

    stop() {
      if (this._timer !== null) this.clearTimer(this._timer);
      this._timer = null;
      this.running = false;
      this._trace = null;
      this._queue = [];
      this._setStatus('stopped');
    }

    nextSeq() {
      const s = this.seq;
      this.seq = (this.seq + 1) & 0xffff;
      return s;
    }

    playNod() { return this._play(nodTrace()); }

    playShake() { return this._play(shakeTrace()); }

    /** Tap: one confirming input for the prompt on screen (Events kind 2). */
    tap(promptId) {
      return this.sendEvent(EVENT_KIND.INPUT, formatPagerLabel('APPROVE', promptId, this.seq, 'tap'));
    }

    /** Hold: the long-press HOLD request (Events kind 2). A software request, not an emergency stop. */
    hold() {
      return this.sendEvent(EVENT_KIND.INPUT, formatPagerLabel('HOLD', 0, this.seq, 'long'));
    }

    sendEvent(eventKind, label) {
      if (!this.running) return false;
      this.nextSeq();
      this._enqueue({ type: 'event', event_kind: eventKind, label: label });
      return true;
    }

    _play(trace) {
      if (!this.running) return false;
      this._trace = trace;
      this._traceStart = this.now();
      this._traceIdx = -1;
      this.tick();
      return true;
    }

    tick() {
      if (!this.running) return;
      const now = this.now();
      if (now < this._pausedUntil) return;
      if (this._trace) {
        const idx = Math.floor((now - this._traceStart) / SIM_INPUT_TRACE_MS);
        if (idx >= this._trace.length) {
          this._trace = null;
        } else {
          if (idx !== this._traceIdx) {
            this._traceIdx = idx;
            this._sendPose(this._trace[idx], now);
          }
          return;
        }
      }
      if (now - this._lastSensorsAt >= SIM_INPUT_IDLE_MS - SIM_INPUT_TICK_MS / 2) {
        this._sendPose(null, now);
      }
    }

    _sendPose(offset, now) {
      const pose = Object.assign({}, this.getPose());
      if (offset) {
        pose.yaw = (Number(pose.yaw) || 0) + offset.dYaw;
        pose.pitch = (Number(pose.pitch) || 0) + offset.dPitch;
      }
      this._lastSensorsAt = now;
      this._enqueue({ type: 'sensors', raw_b64: bytesToBase64(encodeSensors(pose)) });
    }

    _enqueue(body) {
      this._queue.push(body);
      // A slow bridge must not build a backlog of stale poses; events are never dropped.
      while (this._queue.length > SIM_INPUT_MAX_QUEUE) {
        const i = this._queue.findIndex(function (b) { return b.type === 'sensors'; });
        if (i === -1) break;
        this._queue.splice(i, 1);
      }
      this._drain();
    }

    async _drain() {
      if (this._draining) return;
      this._draining = true;
      try {
        while (this._queue.length && this.running) {
          const body = this._queue.shift();
          let status = 0;
          try { status = await this.post(body); } catch (_) { status = 0; }
          if (status === 200) {
            this._setStatus('live');
          } else {
            this._pausedUntil = this.now() + SIM_INPUT_RETRY_MS;
            this._queue = this._queue.filter(function (b) { return b.type !== 'sensors'; });
            this._setStatus(SIM_INPUT_STATUS[status] || ('http-' + status));
          }
        }
      } finally {
        this._draining = false;
      }
    }

    _setStatus(s) {
      if (s === this.status) return;
      this.status = s;
      if (this.onStatus) this.onStatus(s);
    }
  }

  return Object.freeze({
    UUIDS,
    KIND,
    KIND_NAMES,
    ALERT_CODE,
    ALERT_CODE_NAMES,
    SEVERITY,
    SEVERITY_NAMES,
    CARD_SLOT,
    CARD_SLOT_NAMES,
    CARD_TTL_MS,
    CARD_TTL_LABELS,
    BEARING_UNKNOWN,
    GLANCE_ENTER_DEG,
    GLANCE_EXIT_DEG,
    CAPTION_TIMEOUT_MS,
    encodeBearing,
    decodeBearing,
    arrowForDegrees,
    shortArrowForDegrees,
    bytesToHex,
    hexToBytes,
    chunkFrames,
    encodeCaption,
    encodeAlert,
    encodeCard,
    encodeRadar,
    formatRadarTokens,
    parseRadarTokens,
    encodeSensors,
    decodeCaptionFrame,
    decodeSensorsFrame,
    reassembleFrames,
    downgradeForV04,
    VirtualGlassesState,
    WebBleGlassesClient,
    BridgeSyncClient,
    EVENT_KIND,
    PAGER_VERBS,
    PAGER_MODIFIERS,
    SIM_INPUT_IDLE_MS,
    SIM_INPUT_TRACE_MS,
    SIM_INPUT_TICK_MS,
    SIM_INPUT_RETRY_MS,
    parseSimToken,
    formatPagerLabel,
    bytesToBase64,
    renderPoseTrace,
    nodTrace,
    shakeTrace,
    makeSimInputPost,
    SimInputPump,
  });
});
