// Open glasses link v1 (firmware 0.5.0) HUD state machine and frame parser.
// Plain C99 with no Arduino or ESP dependencies, so the same header builds
// cleanly in firmware/src/main.cpp (C++) and tests/test_protocol.c (C99).
#ifndef HEARAURA_HUD_MODES_H
#define HEARAURA_HUD_MODES_H

#include <stddef.h>
#include <stdint.h>
#include <string.h>

#ifdef __cplusplus
extern "C" {
#endif

// ---- Protocol constants (see docs/PROTOCOL.md) -----------------------------

#define HUD_KIND_LIVE   1
#define HUD_KIND_FINAL  2
#define HUD_KIND_CLEAR  3
#define HUD_KIND_NOTE   4
#define HUD_KIND_ALERT  5
#define HUD_KIND_CARD   6
#define HUD_KIND_RADAR  7

#define HUD_BEARING_UNKNOWN ((int8_t)-128)  // 0x80 raw byte

// Common flag across all CAPTIONS frame kinds.
#define HUD_FLAG_MORE 0x01

// kind = 5 (ALERT) alert codes and flags.
#define HUD_ALERT_GENERIC   0
#define HUD_ALERT_ALARM     1
#define HUD_ALERT_SIREN     2
#define HUD_ALERT_DOORBELL  3
#define HUD_ALERT_KNOCK     4
#define HUD_ALERT_NAME      5
#define HUD_ALERT_BABY      6
#define HUD_ALERT_DOG       7
#define HUD_ALERT_LOUD_ROOM 8

#define HUD_SEV_INFO     0
#define HUD_SEV_NOTICE   1
#define HUD_SEV_URGENT   2
#define HUD_SEV_CRITICAL 3

#define HUD_ALERT_SEV_SHIFT  1
#define HUD_ALERT_SEV_MASK   0x06
#define HUD_ALERT_FLAG_CLEAR 0x08

#define HUD_ALERT_TTL_NORMAL_MS 4000u
#define HUD_ALERT_TTL_URGENT_MS 8000u

// kind = 6 (CARD) slots, flags, and TTLs.
#define HUD_SLOT_EPHEMERAL    0
#define HUD_SLOT_FOLLOWUP     1
#define HUD_SLOT_COMMISSION   2
#define HUD_SLOT_STATUS       3
#define HUD_SLOT_PLUGIN_FIRST 4
#define HUD_CARD_SLOTS        16

#define HUD_CARD_FLAG_GLANCE_ONLY 0x02
#define HUD_CARD_FLAG_CLEAR_SLOT  0x04
#define HUD_CARD_TTL_SHIFT        3
#define HUD_CARD_TTL_MASK         0x18

#define HUD_CARD_TTL_STICKY 0
#define HUD_CARD_TTL_6S     1
#define HUD_CARD_TTL_15S    2
#define HUD_CARD_TTL_60S    3

// kind = 7 (RADAR) flags.
#define HUD_RADAR_FLAG_TAKE_TURNS 0x02
#define HUD_RADAR_FLAG_YOUR_TURN  0x04
#define HUD_RADAR_FLAG_WARN_5S    0x08

// Timings and glance pitch hysteresis.
#define HUD_CAPTION_TTL_MS   20000u
#define HUD_RADAR_TTL_MS     10000u
#define HUD_GLANCE_ENTER_DEG 18.0f
#define HUD_GLANCE_EXIT_DEG  13.0f

// Buffer bounds.
#define HUD_TEXT_MAX        256
#define HUD_PENDING_MAX     384
#define HUD_ALERT_TEXT_MAX  96
#define HUD_CARD_BODY_LINES 3
#define HUD_CARD_LINE_MAX   48
#define HUD_MAX_RADAR_PIPS  6
#define HUD_RADAR_LABEL_MAX 24
#define HUD_RADAR_TURN_MAX  32

// ---- State structures ------------------------------------------------------

typedef enum {
  HUD_VIEW_STATUS = 0,
  HUD_VIEW_CAPTIONS = 1,
  HUD_VIEW_ACTIVE_CARD = 2,
  HUD_VIEW_GLANCE_CARD = 3,
  HUD_VIEW_ALERT = 4
} HudView;

typedef struct {
  uint8_t active;
  uint8_t code;
  uint8_t severity;
  uint8_t bearingKnown;
  int16_t bearingDeg;
  uint32_t ttlMs;
  uint32_t expiresAtMs;
  char text[HUD_ALERT_TEXT_MAX];
} HudAlert;

typedef struct {
  uint8_t active;
  uint8_t slot;
  uint8_t glanceOnly;
  uint8_t bearingKnown;
  int16_t bearingDeg;
  uint8_t lineCount;
  uint32_t ttlMs;
  uint32_t updatedAtMs;
  uint32_t expiresAtMs;
  uint32_t seq;
  char title[HUD_CARD_LINE_MAX];
  char lines[HUD_CARD_BODY_LINES][HUD_CARD_LINE_MAX];
} HudCard;

typedef struct {
  uint8_t id;
  uint8_t active;
  int16_t bearingDeg;
  char label[HUD_RADAR_LABEL_MAX];
} HudRadarPip;

typedef struct {
  uint8_t active;
  uint8_t activeSpeaker;
  uint8_t bearingKnown;
  int16_t bearingDeg;
  uint8_t takeTurns;
  uint8_t yourTurn;
  uint8_t warn5s;
  uint8_t pipCount;
  uint32_t updatedAtMs;
  HudRadarPip pips[HUD_MAX_RADAR_PIPS];
  char turnLabel[HUD_RADAR_TURN_MAX];
} HudRadar;

typedef struct {
  char liveText[HUD_TEXT_MAX];
  char lastFinal[HUD_TEXT_MAX];
  uint8_t speaker;
  uint8_t captionBearingKnown;
  int16_t captionBearing;
  uint8_t hasCaptionAt;
  uint32_t lastCaptionAt;

  uint8_t pendingKind;
  uint16_t pendingLen;
  char pendingText[HUD_PENDING_MAX];

  HudAlert alert;
  HudCard cards[HUD_CARD_SLOTS];
  uint32_t cardSeq;
  HudRadar radar;

  uint8_t glanceActive;
} HudState;

// ---- Internal helpers ------------------------------------------------------

static inline int hud_is_known_kind(uint8_t kind) {
  return kind >= HUD_KIND_LIVE && kind <= HUD_KIND_RADAR;
}

static inline int hud_is_expired(uint32_t now_ms, uint32_t ttl_ms, uint32_t expires_at_ms) {
  if (ttl_ms == 0u) return 0;
  return (int32_t)(now_ms - expires_at_ms) >= 0;
}

static inline uint32_t hud_card_ttl_ms(uint8_t ttl_code) {
  switch (ttl_code & 0x03u) {
    case HUD_CARD_TTL_6S:  return 6000u;
    case HUD_CARD_TTL_15S: return 15000u;
    case HUD_CARD_TTL_60S: return 60000u;
    default:               return 0u;
  }
}

static inline const char *hud_alert_default_label(uint8_t code) {
  switch (code) {
    case HUD_ALERT_ALARM:     return "ALARM";
    case HUD_ALERT_SIREN:     return "SIREN";
    case HUD_ALERT_DOORBELL:  return "DOORBELL";
    case HUD_ALERT_KNOCK:     return "KNOCK";
    case HUD_ALERT_NAME:      return "NAME CALLED";
    case HUD_ALERT_BABY:      return "BABY CRY";
    case HUD_ALERT_DOG:       return "DOG BARK";
    case HUD_ALERT_LOUD_ROOM: return "LOUD ROOM";
    default:                  return "ALERT";
  }
}

// Trim a UTF-8 buffer in place so a truncation never splits a multi-byte char.
static inline size_t hud_utf8_trim_len(const char *buf, size_t len) {
  if (len == 0u) return 0u;
  size_t i = len;
  while (i > 0u && (((uint8_t)buf[i - 1u]) & 0xC0u) == 0x80u) {
    i--;
  }
  if (i == 0u) return 0u;
  uint8_t lead = (uint8_t)buf[i - 1u];
  size_t need = 1u;
  if ((lead & 0x80u) == 0x00u) need = 1u;
  else if ((lead & 0xE0u) == 0xC0u) need = 2u;
  else if ((lead & 0xF0u) == 0xE0u) need = 3u;
  else if ((lead & 0xF8u) == 0xF0u) need = 4u;
  else return i - 1u;
  size_t have = len - (i - 1u);
  return (have < need) ? (i - 1u) : len;
}

// Copy at most dst_cap - 1 bytes, stopping at NUL or src_len, UTF-8 safe.
static inline void hud_copy_str(char *dst, size_t dst_cap, const char *src, size_t src_len) {
  if (dst_cap == 0u) return;
  size_t n = 0u;
  size_t limit = dst_cap - 1u;
  while (n < src_len && n < limit && src[n] != '\0') {
    dst[n] = src[n];
    n++;
  }
  if (n < src_len && src[n] != '\0') {
    n = hud_utf8_trim_len(dst, n);
  }
  dst[n] = '\0';
}

static inline int hud_parse_signed_int(const char *s, size_t len, int *out) {
  if (len == 0u) return 0;
  size_t i = 0u;
  int neg = 0;
  if (s[i] == '-') {
    neg = 1;
    i++;
  } else if (s[i] == '+') {
    i++;
  }
  if (i >= len) return 0;
  int val = 0;
  for (; i < len; i++) {
    if (s[i] < '0' || s[i] > '9') return 0;
    if (val < 100000) val = val * 10 + (s[i] - '0');
  }
  *out = neg ? -val : val;
  return 1;
}

static inline void hud_clear_pending(HudState *st) {
  st->pendingKind = 0u;
  st->pendingLen = 0u;
  st->pendingText[0] = '\0';
}

static inline void hud_apply_card(HudState *st, uint8_t slot, int8_t raw_bearing,
                                  uint8_t flags, const char *text, size_t text_len,
                                  uint32_t now_ms) {
  HudCard *card = &st->cards[slot];
  if ((flags & HUD_CARD_FLAG_CLEAR_SLOT) != 0 || text_len == 0u) {
    memset(card, 0, sizeof(*card));
    return;
  }

  memset(card, 0, sizeof(*card));
  card->active = 1u;
  card->slot = slot;
  card->glanceOnly = (flags & HUD_CARD_FLAG_GLANCE_ONLY) ? 1u : 0u;
  card->bearingKnown = (raw_bearing != HUD_BEARING_UNKNOWN) ? 1u : 0u;
  card->bearingDeg = card->bearingKnown ? (int16_t)((int)raw_bearing * 2) : 0;
  card->ttlMs = hud_card_ttl_ms((uint8_t)((flags & HUD_CARD_TTL_MASK) >> HUD_CARD_TTL_SHIFT));
  card->updatedAtMs = now_ms;
  card->expiresAtMs = card->ttlMs ? (now_ms + card->ttlMs) : 0u;
  card->seq = ++st->cardSeq;

  // Split newline-delimited payload: line 0 = title, lines 1..3 = body.
  size_t pos = 0u;
  size_t line_idx = 0u;
  while (pos < text_len && line_idx < (size_t)(1 + HUD_CARD_BODY_LINES)) {
    size_t start = pos;
    while (pos < text_len && text[pos] != '\n') pos++;
    size_t seg_len = pos - start;
    if (seg_len > 0u && text[start + seg_len - 1u] == '\r') seg_len--;
    if (line_idx == 0u) {
      hud_copy_str(card->title, sizeof(card->title), text + start, seg_len);
    } else {
      hud_copy_str(card->lines[line_idx - 1u], sizeof(card->lines[0]), text + start, seg_len);
      card->lineCount = (uint8_t)line_idx;
    }
    line_idx++;
    if (pos >= text_len) break;
    pos++;  // skip '\n'
  }
}

static inline void hud_apply_radar(HudState *st, uint8_t active_speaker, int8_t raw_bearing,
                                   uint8_t flags, const char *text, size_t text_len,
                                   uint32_t now_ms) {
  memset(&st->radar, 0, sizeof(st->radar));
  st->radar.activeSpeaker = active_speaker;
  st->radar.bearingKnown = (raw_bearing != HUD_BEARING_UNKNOWN) ? 1u : 0u;
  st->radar.bearingDeg = st->radar.bearingKnown ? (int16_t)((int)raw_bearing * 2) : 0;
  st->radar.takeTurns = (flags & HUD_RADAR_FLAG_TAKE_TURNS) ? 1u : 0u;
  st->radar.yourTurn = (flags & HUD_RADAR_FLAG_YOUR_TURN) ? 1u : 0u;
  st->radar.warn5s = (flags & HUD_RADAR_FLAG_WARN_5S) ? 1u : 0u;
  st->radar.updatedAtMs = now_ms;

  size_t pos = 0u;
  while (pos < text_len) {
    size_t start = pos;
    while (pos < text_len && text[pos] != '|') pos++;
    size_t tok_len = pos - start;
    const char *tok = text + start;

    if (tok_len >= 2u && tok[0] == 'T' && tok[1] == ':') {
      hud_copy_str(st->radar.turnLabel, sizeof(st->radar.turnLabel), tok + 2u, tok_len - 2u);
    } else if (tok_len > 0u && st->radar.pipCount < HUD_MAX_RADAR_PIPS) {
      // Expected format: "<id>:<bearing_deg>:<label>" (optional trailing '*' marks active)
      size_t c1 = 0u;
      while (c1 < tok_len && tok[c1] != ':') c1++;
      if (c1 > 0u && c1 < tok_len) {
        size_t c2 = c1 + 1u;
        while (c2 < tok_len && tok[c2] != ':') c2++;
        int id_val = 0;
        int deg_val = 0;
        if (hud_parse_signed_int(tok, c1, &id_val) && id_val >= 1 && id_val <= 255 &&
            hud_parse_signed_int(tok + c1 + 1u, c2 - (c1 + 1u), &deg_val)) {
          if (deg_val < -180) deg_val = -180;
          if (deg_val > 180) deg_val = 180;
          HudRadarPip *pip = &st->radar.pips[st->radar.pipCount++];
          pip->id = (uint8_t)id_val;
          pip->bearingDeg = (int16_t)deg_val;
          pip->active = (active_speaker != 0 && pip->id == active_speaker) ? 1u : 0u;
          pip->label[0] = '\0';
          if (c2 < tok_len) {
            const char *lbl = tok + c2 + 1u;
            size_t lbl_len = tok_len - (c2 + 1u);
            if (lbl_len > 0u && lbl[lbl_len - 1u] == '*') {
              pip->active = 1u;
              lbl_len--;
            }
            hud_copy_str(pip->label, sizeof(pip->label), lbl, lbl_len);
          }
        }
      }
    }

    if (pos < text_len && text[pos] == '|') pos++;
  }

  st->radar.active = (st->radar.pipCount > 0 || st->radar.turnLabel[0] != '\0' ||
                      st->radar.takeTurns || st->radar.yourTurn || st->radar.warn5s)
                         ? 1u
                         : 0u;
}

// ---- Public API ------------------------------------------------------------

static inline void hud_init(HudState *st) {
  if (!st) return;
  memset(st, 0, sizeof(*st));
}

// Feed one raw CAPTIONS BLE write frame into the HUD state machine.
// Returns 1 if a complete message was committed, 0 if ignored or buffering.
static inline int hud_feed_frame(HudState *st, const uint8_t *bytes, size_t len, uint32_t now_ms) {
  if (!st || !bytes || len < 4u) return 0;

  uint8_t kind = bytes[0];
  // Validate kind FIRST so unknown kinds never mutate speaker, bearing,
  // captions, pending buffers, or timestamps.
  if (!hud_is_known_kind(kind)) return 0;

  uint8_t arg1 = bytes[1];
  int8_t raw_bearing = (int8_t)bytes[2];
  uint8_t flags = bytes[3];
  const char *chunk = (const char *)(bytes + 4u);
  size_t chunk_len = len - 4u;

  // Discard any incomplete multi-frame buffer if kind changed mid-fragment.
  if (st->pendingKind != 0 && st->pendingKind != kind) {
    hud_clear_pending(st);
  }

  // Append chunk into pendingText safely.
  if (chunk_len > 0u) {
    size_t avail = (size_t)(HUD_PENDING_MAX - 1) - (size_t)st->pendingLen;
    size_t to_copy = chunk_len < avail ? chunk_len : avail;
    if (to_copy > 0u) {
      memcpy(st->pendingText + st->pendingLen, chunk, to_copy);
      st->pendingLen = (uint16_t)(st->pendingLen + to_copy);
      if (to_copy < chunk_len) {
        st->pendingLen = (uint16_t)hud_utf8_trim_len(st->pendingText, st->pendingLen);
      }
      st->pendingText[st->pendingLen] = '\0';
    }
  }
  st->pendingKind = kind;

  // Wait for remaining fragments when bit 0 (more) is set.
  if ((flags & HUD_FLAG_MORE) != 0) return 0;

  const char *payload = st->pendingText;
  size_t payload_len = (size_t)st->pendingLen;

  int applied = 1;
  switch (kind) {
    case HUD_KIND_LIVE:
      st->speaker = arg1;
      st->captionBearingKnown = (raw_bearing != HUD_BEARING_UNKNOWN) ? 1u : 0u;
      st->captionBearing = st->captionBearingKnown ? (int16_t)((int)raw_bearing * 2) : 0;
      hud_copy_str(st->liveText, sizeof(st->liveText), payload, payload_len);
      st->hasCaptionAt = 1u;
      st->lastCaptionAt = now_ms;
      break;

    case HUD_KIND_FINAL:
      st->speaker = arg1;
      st->captionBearingKnown = (raw_bearing != HUD_BEARING_UNKNOWN) ? 1u : 0u;
      st->captionBearing = st->captionBearingKnown ? (int16_t)((int)raw_bearing * 2) : 0;
      hud_copy_str(st->lastFinal, sizeof(st->lastFinal), payload, payload_len);
      st->liveText[0] = '\0';
      st->hasCaptionAt = 1u;
      st->lastCaptionAt = now_ms;
      break;

    case HUD_KIND_CLEAR:
      st->liveText[0] = '\0';
      st->lastFinal[0] = '\0';
      st->speaker = 0u;
      st->captionBearingKnown = 0u;
      st->captionBearing = 0;
      st->hasCaptionAt = 0u;
      st->lastCaptionAt = 0u;
      memset(&st->radar, 0, sizeof(st->radar));
      break;

    case HUD_KIND_NOTE:
      hud_copy_str(st->lastFinal, sizeof(st->lastFinal), payload, payload_len);
      st->liveText[0] = '\0';
      st->speaker = 0u;
      st->captionBearingKnown = 0u;
      st->captionBearing = 0;
      st->hasCaptionAt = 1u;
      st->lastCaptionAt = now_ms;
      break;

    case HUD_KIND_ALERT:
      if ((flags & HUD_ALERT_FLAG_CLEAR) != 0) {
        memset(&st->alert, 0, sizeof(st->alert));
      } else {
        uint8_t sev = (uint8_t)((flags & HUD_ALERT_SEV_MASK) >> HUD_ALERT_SEV_SHIFT);
        uint32_t ttl = (sev >= HUD_SEV_URGENT) ? HUD_ALERT_TTL_URGENT_MS : HUD_ALERT_TTL_NORMAL_MS;
        st->alert.active = 1u;
        st->alert.code = arg1;
        st->alert.severity = sev;
        st->alert.bearingKnown = (raw_bearing != HUD_BEARING_UNKNOWN) ? 1u : 0u;
        st->alert.bearingDeg = st->alert.bearingKnown ? (int16_t)((int)raw_bearing * 2) : 0;
        st->alert.ttlMs = ttl;
        st->alert.expiresAtMs = now_ms + ttl;
        if (payload_len > 0u) {
          hud_copy_str(st->alert.text, sizeof(st->alert.text), payload, payload_len);
        } else {
          const char *fallback = hud_alert_default_label(arg1);
          hud_copy_str(st->alert.text, sizeof(st->alert.text), fallback, strlen(fallback));
        }
      }
      break;

    case HUD_KIND_CARD:
      if (arg1 >= HUD_CARD_SLOTS) {
        applied = 0;
      } else {
        hud_apply_card(st, arg1, raw_bearing, flags, payload, payload_len, now_ms);
      }
      break;

    case HUD_KIND_RADAR:
      hud_apply_radar(st, arg1, raw_bearing, flags, payload, payload_len, now_ms);
      break;

    default:
      applied = 0;
      break;
  }

  hud_clear_pending(st);
  return applied;
}

// Advance timers (expire alerts, cards, radar) and update pitch glance hysteresis.
// Returns 1 if any visible state changed, 0 otherwise.
static inline int hud_tick(HudState *st, uint32_t now_ms, float pitch_deg) {
  if (!st) return 0;
  int changed = 0;

  if (st->alert.active && hud_is_expired(now_ms, st->alert.ttlMs, st->alert.expiresAtMs)) {
    memset(&st->alert, 0, sizeof(st->alert));
    changed = 1;
  }

  for (int i = 0; i < HUD_CARD_SLOTS; i++) {
    if (st->cards[i].active &&
        hud_is_expired(now_ms, st->cards[i].ttlMs, st->cards[i].expiresAtMs)) {
      memset(&st->cards[i], 0, sizeof(st->cards[i]));
      changed = 1;
    }
  }

  if (st->radar.active && (uint32_t)(now_ms - st->radar.updatedAtMs) >= HUD_RADAR_TTL_MS) {
    memset(&st->radar, 0, sizeof(st->radar));
    changed = 1;
  }

  // Ignore NaN pitch values without requiring <math.h>.
  if (pitch_deg == pitch_deg) {
    if (!st->glanceActive && pitch_deg > HUD_GLANCE_ENTER_DEG) {
      st->glanceActive = 1u;
      changed = 1;
    } else if (st->glanceActive && pitch_deg < HUD_GLANCE_EXIT_DEG) {
      st->glanceActive = 0u;
      changed = 1;
    }
  }

  return changed;
}

static inline int hud_alert_is_live(const HudState *st, uint32_t now_ms) {
  if (!st || !st->alert.active) return 0;
  return !hud_is_expired(now_ms, st->alert.ttlMs, st->alert.expiresAtMs);
}

static inline int hud_captions_are_live(const HudState *st, uint32_t now_ms) {
  if (!st || !st->hasCaptionAt) return 0;
  if (st->liveText[0] == '\0' && st->lastFinal[0] == '\0') return 0;
  return (uint32_t)(now_ms - st->lastCaptionAt) < HUD_CAPTION_TTL_MS;
}

static inline int hud_radar_is_fresh(const HudState *st, uint32_t now_ms) {
  if (!st || !st->radar.active) return 0;
  return (uint32_t)(now_ms - st->radar.updatedAtMs) < HUD_RADAR_TTL_MS;
}

// Pick the most recently updated active card matching `want_glance` (0 or 1).
// Returns slot index 0..15, or -1 if none is active.
static inline int hud_select_card(const HudState *st, uint32_t now_ms, int want_glance) {
  if (!st) return -1;
  int best = -1;
  uint32_t best_seq = 0u;
  for (int i = 0; i < HUD_CARD_SLOTS; i++) {
    const HudCard *c = &st->cards[i];
    if (!c->active) continue;
    if ((c->glanceOnly ? 1 : 0) != (want_glance ? 1 : 0)) continue;
    if (hud_is_expired(now_ms, c->ttlMs, c->expiresAtMs)) continue;
    if (best < 0 || (int32_t)(c->seq - best_seq) > 0) {
      best = i;
      best_seq = c->seq;
    }
  }
  return best;
}

// Decide which HUD view should render right now.
// Priority:
//   1. ALERT (non-destructive overlay)
//   2. GLANCE_CARD when pitch hysteresis is active (> +18 deg)
//   3. ACTIVE_CARD (non-glance foreground card, e.g. commissioning/plugin)
//   4. CAPTIONS (live/final captions or fresh radar strip)
//   5. GLANCE_CARD when idle (no active speech)
//   6. STATUS (hardware readiness page)
static inline HudView hud_active_view(const HudState *st, uint32_t now_ms) {
  if (!st) return HUD_VIEW_STATUS;
  if (hud_alert_is_live(st, now_ms)) return HUD_VIEW_ALERT;
  int glance_slot = hud_select_card(st, now_ms, 1);
  if (st->glanceActive && glance_slot >= 0) return HUD_VIEW_GLANCE_CARD;
  if (hud_select_card(st, now_ms, 0) >= 0) return HUD_VIEW_ACTIVE_CARD;
  if (hud_captions_are_live(st, now_ms) || hud_radar_is_fresh(st, now_ms)) {
    return HUD_VIEW_CAPTIONS;
  }
  if (glance_slot >= 0) return HUD_VIEW_GLANCE_CARD;
  return HUD_VIEW_STATUS;
}

#ifdef __cplusplus
}
#endif

#endif
