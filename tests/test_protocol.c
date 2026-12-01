// Host unit tests for Open Glasses Link v1 (firmware 0.5.0) protocol state
// machine in firmware/src/hud_modes.h.
// cc -O2 -Wall -Wextra -o test_protocol tests/test_protocol.c && ./test_protocol
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include "../firmware/src/hud_modes.h"

static int failures = 0;

#define CHECK(cond, msg)                                                     \
  do {                                                                       \
    if (!(cond)) {                                                           \
      failures++;                                                            \
      printf("FAIL line %d: %s\n", __LINE__, (msg));                         \
    }                                                                        \
  } while (0)

static int send_frame(HudState *st, uint8_t kind, uint8_t arg1, int8_t raw_bearing,
                      uint8_t flags, const char *text, uint32_t now_ms) {
  uint8_t buf[512];
  size_t text_len = text ? strlen(text) : 0u;
  if (text_len > sizeof(buf) - 4u) text_len = sizeof(buf) - 4u;
  buf[0] = kind;
  buf[1] = arg1;
  buf[2] = (uint8_t)raw_bearing;
  buf[3] = flags;
  if (text_len > 0u) memcpy(buf + 4u, text, text_len);
  return hud_feed_frame(st, buf, 4u + text_len, now_ms);
}

static void test_ios_161_compat(void) {
  HudState st;
  hud_init(&st);
  CHECK(hud_active_view(&st, 1000u) == HUD_VIEW_STATUS, "initial view is STATUS");

  // kind=1 Live
  CHECK(send_frame(&st, HUD_KIND_LIVE, 2, -15, 0, "Hello world", 1000u) == 1, "live accepted");
  CHECK(strcmp(st.liveText, "Hello world") == 0, "liveText set");
  CHECK(st.lastFinal[0] == '\0', "lastFinal empty after live");
  CHECK(st.speaker == 2, "speaker set");
  CHECK(st.captionBearingKnown == 1 && st.captionBearing == -30, "bearing -15 * 2 = -30");
  CHECK(hud_active_view(&st, 1500u) == HUD_VIEW_CAPTIONS, "view is CAPTIONS during live");

  // Live replaces previous live
  CHECK(send_frame(&st, HUD_KIND_LIVE, 2, -14, 0, "Hello world today", 1500u) == 1, "live replaced");
  CHECK(strcmp(st.liveText, "Hello world today") == 0, "liveText replaced");

  // kind=2 Final with unknown bearing (0x80)
  CHECK(send_frame(&st, HUD_KIND_FINAL, 3, HUD_BEARING_UNKNOWN, 0, "Done speaking.", 2000u) == 1, "final accepted");
  CHECK(st.liveText[0] == '\0', "liveText cleared on final");
  CHECK(strcmp(st.lastFinal, "Done speaking.") == 0, "lastFinal committed");
  CHECK(st.speaker == 3, "speaker updated on final");
  CHECK(st.captionBearingKnown == 0, "0x80 bearing is unknown");
  CHECK(hud_active_view(&st, 21999u) == HUD_VIEW_CAPTIONS, "final visible before 20s timeout");
  CHECK(hud_active_view(&st, 22000u) == HUD_VIEW_STATUS, "final expires at 20s timeout");

  // kind=4 Note
  CHECK(send_frame(&st, HUD_KIND_NOTE, 5, 10, 0, "Translation ready", 30000u) == 1, "note accepted");
  CHECK(strcmp(st.lastFinal, "Translation ready") == 0, "note stored in lastFinal");
  CHECK(st.liveText[0] == '\0', "note clears liveText");
  CHECK(st.speaker == 0, "note clears speaker");
  CHECK(st.captionBearingKnown == 0, "note clears bearingKnown");
  CHECK(hud_active_view(&st, 31000u) == HUD_VIEW_CAPTIONS, "note shows CAPTIONS");

  // kind=3 Clear
  CHECK(send_frame(&st, HUD_KIND_CLEAR, 0, HUD_BEARING_UNKNOWN, 0, "", 32000u) == 1, "clear accepted");
  CHECK(st.liveText[0] == '\0' && st.lastFinal[0] == '\0', "clear empties captions");
  CHECK(st.speaker == 0, "clear resets speaker");
  CHECK(hud_active_view(&st, 32001u) == HUD_VIEW_STATUS, "clear returns to STATUS");
}

static void test_unknown_kind_non_mutation(void) {
  HudState st;
  hud_init(&st);
  CHECK(send_frame(&st, HUD_KIND_FINAL, 2, -10, 0, "Keep this final", 5000u) == 1, "setup final");
  CHECK(send_frame(&st, HUD_KIND_LIVE, 2, -10, 0, "Keep this live", 5200u) == 1, "setup live");

  HudState before = st;
  const uint8_t bad_kinds[4] = {0, 8, 99, 255};
  for (size_t i = 0u; i < 4u; i++) {
    CHECK(send_frame(&st, bad_kinds[i], 9, 45, 0, "SHOULD NOT APPLY", 6000u + (uint32_t)i) == 0,
          "unknown kind ignored");
    CHECK(memcmp(&st, &before, sizeof(HudState)) == 0, "unknown kind leaves entire state untouched");
  }

  // Short frame (< 4 bytes) must also be ignored cleanly.
  uint8_t short_pkt[3] = {1, 1, 0};
  CHECK(hud_feed_frame(&st, short_pkt, 3u, 6100u) == 0, "short frame ignored");
  CHECK(memcmp(&st, &before, sizeof(HudState)) == 0, "short frame leaves state untouched");

  // Unknown kind arriving mid-fragment must NOT corrupt an in-flight multi-frame message.
  CHECK(send_frame(&st, HUD_KIND_FINAL, 4, 5, HUD_FLAG_MORE, "Part A ", 7000u) == 0, "chunk 1 buffered");
  CHECK(send_frame(&st, 99, 1, 1, 0, "noise", 7010u) == 0, "unknown mid-fragment ignored");
  CHECK(send_frame(&st, HUD_KIND_FINAL, 4, 5, 0, "Part B", 7020u) == 1, "chunk 2 committed");
  CHECK(strcmp(st.lastFinal, "Part A Part B") == 0, "mid-fragment unknown did not corrupt reassembly");
}

static void test_multiframe_and_kind_change(void) {
  HudState st;
  hud_init(&st);

  // 3-chunk UTF-8 reassembly
  CHECK(send_frame(&st, HUD_KIND_FINAL, 1, 12, HUD_FLAG_MORE, "One, ", 1000u) == 0, "chunk 1");
  CHECK(st.lastFinal[0] == '\0', "not committed on chunk 1");
  CHECK(send_frame(&st, HUD_KIND_FINAL, 1, 12, HUD_FLAG_MORE, "two, ", 1010u) == 0, "chunk 2");
  CHECK(st.lastFinal[0] == '\0', "not committed on chunk 2");
  CHECK(send_frame(&st, HUD_KIND_FINAL, 1, 12, 0, "three!", 1020u) == 1, "chunk 3 commits");
  CHECK(strcmp(st.lastFinal, "One, two, three!") == 0, "3 chunks joined");
  CHECK(st.speaker == 1 && st.captionBearing == 24, "header applied on commit");

  // Kind change mid-fragment discards stale pending buffer.
  CHECK(send_frame(&st, HUD_KIND_LIVE, 1, 0, HUD_FLAG_MORE, "Stale fragment ", 2000u) == 0, "stale start");
  uint8_t urgent_flags = (uint8_t)(HUD_SEV_URGENT << HUD_ALERT_SEV_SHIFT);
  CHECK(send_frame(&st, HUD_KIND_ALERT, HUD_ALERT_ALARM, 0, urgent_flags, "SMOKE ALARM", 2050u) == 1,
        "alert after kind change commits cleanly");
  CHECK(strcmp(st.alert.text, "SMOKE ALARM") == 0, "stale fragment discarded on kind change");
}

static void test_alert_overlay_ttl_and_clear(void) {
  HudState st;
  hud_init(&st);
  CHECK(send_frame(&st, HUD_KIND_FINAL, 2, -20, 0, "Meet at gate B4.", 1000u) == 1, "seed final");

  // Normal severity (notice -> 4s TTL)
  uint8_t notice_flags = (uint8_t)(HUD_SEV_NOTICE << HUD_ALERT_SEV_SHIFT);
  CHECK(send_frame(&st, HUD_KIND_ALERT, HUD_ALERT_DOORBELL, 20, notice_flags, "DOORBELL", 2000u) == 1,
        "notice alert applied");
  CHECK(st.alert.active == 1, "alert active");
  CHECK(st.alert.code == HUD_ALERT_DOORBELL, "alert code stored");
  CHECK(st.alert.severity == HUD_SEV_NOTICE, "alert severity stored");
  CHECK(st.alert.bearingKnown == 1 && st.alert.bearingDeg == 40, "alert bearing +40 deg");
  CHECK(st.alert.ttlMs == 4000u && st.alert.expiresAtMs == 6000u, "normal alert TTL is 4s");
  CHECK(strcmp(st.lastFinal, "Meet at gate B4.") == 0, "alert preserves lastFinal");
  CHECK(st.speaker == 2 && st.captionBearing == -40, "alert preserves speaker and bearing");
  CHECK(hud_active_view(&st, 5999u) == HUD_VIEW_ALERT, "alert visible at 3999ms");
  CHECK(hud_tick(&st, 6000u, 0.0f) == 1, "tick expires normal alert at 4000ms");
  CHECK(st.alert.active == 0, "alert cleared after TTL");
  CHECK(strcmp(st.lastFinal, "Meet at gate B4.") == 0, "lastFinal still preserved after alert expires");
  CHECK(hud_active_view(&st, 6000u) == HUD_VIEW_CAPTIONS, "view returns to CAPTIONS");

  // Urgent/critical severity (8s TTL) + omni bearing + empty label fallback
  uint8_t crit_flags = (uint8_t)(HUD_SEV_CRITICAL << HUD_ALERT_SEV_SHIFT);
  CHECK(send_frame(&st, HUD_KIND_ALERT, HUD_ALERT_SIREN, HUD_BEARING_UNKNOWN, crit_flags, "", 7000u) == 1,
        "critical alert applied");
  CHECK(st.alert.ttlMs == 8000u && st.alert.expiresAtMs == 15000u, "critical alert TTL is 8s");
  CHECK(st.alert.bearingKnown == 0, "omni alert bearing unknown");
  CHECK(strcmp(st.alert.text, "SIREN") == 0, "empty alert label uses code default");
  CHECK(hud_active_view(&st, 14999u) == HUD_VIEW_ALERT, "critical alert visible at 7999ms");

  // Explicit clear_alert flag (bit 3) clears immediately without touching lastFinal
  CHECK(send_frame(&st, HUD_KIND_ALERT, 0, HUD_BEARING_UNKNOWN, HUD_ALERT_FLAG_CLEAR, "", 9000u) == 1,
        "clear_alert accepted");
  CHECK(st.alert.active == 0, "clear_alert deactivates alert");
  CHECK(strcmp(st.lastFinal, "Meet at gate B4.") == 0, "clear_alert preserves lastFinal");
  CHECK(hud_active_view(&st, 9000u) == HUD_VIEW_CAPTIONS, "view returns to CAPTIONS after clear_alert");
}

static void test_cards_glance_hysteresis_and_ttl(void) {
  HudState st;
  hud_init(&st);
  CHECK(send_frame(&st, HUD_KIND_LIVE, 1, 0, 0, "Talking now", 1000u) == 1, "active speech");

  // Slot 1: glance_only sticky follow-up card
  uint8_t glance_sticky = HUD_CARD_FLAG_GLANCE_ONLY;
  CHECK(send_frame(&st, HUD_KIND_CARD, HUD_SLOT_FOLLOWUP, HUD_BEARING_UNKNOWN, glance_sticky,
                   "FOLLOW-UP\r\nSend deck\r\nBook room 4B\r\nEmail Sam\r\nIgnored 5th line", 1500u) == 1,
        "followup glance card accepted");
  CHECK(st.cards[HUD_SLOT_FOLLOWUP].active == 1, "slot 1 active");
  CHECK(st.cards[HUD_SLOT_FOLLOWUP].glanceOnly == 1, "slot 1 glanceOnly");
  CHECK(st.cards[HUD_SLOT_FOLLOWUP].ttlMs == 0u, "slot 1 sticky");
  CHECK(strcmp(st.cards[HUD_SLOT_FOLLOWUP].title, "FOLLOW-UP") == 0, "card title parsed");
  CHECK(st.cards[HUD_SLOT_FOLLOWUP].lineCount == 3, "card has 3 body lines");
  CHECK(strcmp(st.cards[HUD_SLOT_FOLLOWUP].lines[0], "Send deck") == 0, "body line 0");
  CHECK(strcmp(st.cards[HUD_SLOT_FOLLOWUP].lines[1], "Book room 4B") == 0, "body line 1");
  CHECK(strcmp(st.cards[HUD_SLOT_FOLLOWUP].lines[2], "Email Sam") == 0, "body line 2");

  // Never interrupts active speech when pitch <= +18 deg
  CHECK(hud_tick(&st, 1600u, 0.0f) == 0, "pitch 0 no change");
  CHECK(hud_active_view(&st, 1600u) == HUD_VIEW_CAPTIONS, "glance card does not interrupt speech");
  CHECK(hud_tick(&st, 1700u, 18.0f) == 0, "pitch 18.0 does not enter glance");
  CHECK(st.glanceActive == 0, "glanceActive still 0 at 18.0");

  // Pitch > +18 deg enters glance
  CHECK(hud_tick(&st, 1800u, 18.5f) == 1, "pitch 18.5 enters glance");
  CHECK(st.glanceActive == 1, "glanceActive is 1");
  CHECK(hud_active_view(&st, 1800u) == HUD_VIEW_GLANCE_CARD, "glance card revealed on pitch > 18");
  CHECK(hud_select_card(&st, 1800u, 1) == HUD_SLOT_FOLLOWUP, "slot 1 selected for glance");

  // Hysteresis band [13, 18] stays active
  CHECK(hud_tick(&st, 1900u, 15.0f) == 0, "pitch 15 stays in glance");
  CHECK(st.glanceActive == 1, "glanceActive remains 1 at 15.0");
  CHECK(hud_tick(&st, 2000u, 13.0f) == 0, "pitch 13.0 stays in glance");
  CHECK(st.glanceActive == 1, "glanceActive remains 1 at 13.0");

  // Pitch < +13 deg exits glance
  CHECK(hud_tick(&st, 2100u, 12.5f) == 1, "pitch 12.5 exits glance");
  CHECK(st.glanceActive == 0, "glanceActive back to 0");
  CHECK(hud_active_view(&st, 2100u) == HUD_VIEW_CAPTIONS, "back to captions after glance exit");

  // Slot 2: non-glance commissioning card with 15s TTL
  uint8_t comm_flags = (uint8_t)(HUD_CARD_TTL_15S << HUD_CARD_TTL_SHIFT);
  CHECK(send_frame(&st, HUD_KIND_CARD, HUD_SLOT_COMMISSION, 0, comm_flags,
                   "ROOM: ROW D\nSIG -61dBm PA:OK\nDLY 14ms SNR 22dB\nZONE: PASS", 2200u) == 1,
        "commissioning card accepted");
  CHECK(st.cards[HUD_SLOT_COMMISSION].ttlMs == 15000u, "commissioning TTL 15s");
  CHECK(st.cards[HUD_SLOT_COMMISSION].expiresAtMs == 17200u, "commissioning expiresAt 17200");
  CHECK(hud_active_view(&st, 2200u) == HUD_VIEW_ACTIVE_CARD, "non-glance card takes foreground");
  CHECK(hud_select_card(&st, 2200u, 0) == HUD_SLOT_COMMISSION, "slot 2 selected");

  // Slot 4 (plugin) with 6s TTL overrides slot 2 as newest non-glance card
  uint8_t plugin_flags = (uint8_t)(HUD_CARD_TTL_6S << HUD_CARD_TTL_SHIFT);
  CHECK(send_frame(&st, HUD_KIND_CARD, 4, HUD_BEARING_UNKNOWN, plugin_flags,
                   "TIMER\n02:15 remaining", 3000u) == 1,
        "plugin card accepted");
  CHECK(hud_select_card(&st, 3000u, 0) == 4, "newest active card (slot 4) selected");

  // Clear slot 4 -> falls back to slot 2
  CHECK(send_frame(&st, HUD_KIND_CARD, 4, HUD_BEARING_UNKNOWN, HUD_CARD_FLAG_CLEAR_SLOT, "", 3500u) == 1,
        "clear slot 4");
  CHECK(st.cards[4].active == 0 && st.cards[HUD_SLOT_COMMISSION].active == 1,
        "clear_slot only clears target slot");
  CHECK(hud_select_card(&st, 3500u, 0) == HUD_SLOT_COMMISSION, "slot 2 active again");

  // Out-of-range slot rejected
  CHECK(send_frame(&st, HUD_KIND_CARD, 16, HUD_BEARING_UNKNOWN, 0, "BAD SLOT", 3600u) == 0,
        "slot >= 16 rejected");

  // Commissioning card expires at 17200ms -> back to captions (live expires at 21000ms)
  CHECK(hud_tick(&st, 17200u, 0.0f) == 1, "slot 2 expired at 15s");
  CHECK(st.cards[HUD_SLOT_COMMISSION].active == 0, "slot 2 inactive after expiry");
  CHECK(hud_active_view(&st, 17200u) == HUD_VIEW_CAPTIONS, "back to captions");

  // Slot 5 (plugin) with 60s TTL verifies ttl=3 encoding and expiry
  uint8_t ttl60_flags = (uint8_t)(HUD_CARD_TTL_60S << HUD_CARD_TTL_SHIFT);
  CHECK(send_frame(&st, HUD_KIND_CARD, 5, HUD_BEARING_UNKNOWN, ttl60_flags,
                   "STATUS\nLink OK", 22000u) == 1, "60s card accepted");
  CHECK(st.cards[5].ttlMs == 60000u && st.cards[5].expiresAtMs == 82000u, "60s TTL exact");
  CHECK(hud_tick(&st, 81999u, 0.0f) == 0 && st.cards[5].active == 1, "60s card alive at 59999ms");
  CHECK(hud_tick(&st, 82000u, 0.0f) == 1 && st.cards[5].active == 0, "60s card expires at 60000ms");

  // Once captions time out at 21000ms (idle), sticky glance_only card reveals even at pitch=0
  CHECK(hud_active_view(&st, 82000u) == HUD_VIEW_GLANCE_CARD, "glance card reveals when idle");
}

static void test_radar_parsing_and_take_turns(void) {
  HudState st;
  hud_init(&st);

  uint8_t flags = (uint8_t)(HUD_RADAR_FLAG_TAKE_TURNS | HUD_RADAR_FLAG_YOUR_TURN | HUD_RADAR_FLAG_WARN_5S);
  CHECK(send_frame(&st, HUD_KIND_RADAR, 2, 0, flags,
                   "1:-38:Alex|2:0:Priya*|3:42:Marcus|T:NEXT 18s", 10000u) == 1,
        "radar frame accepted");
  CHECK(st.radar.active == 1, "radar active");
  CHECK(st.radar.activeSpeaker == 2, "activeSpeaker is 2");
  CHECK(st.radar.bearingKnown == 1 && st.radar.bearingDeg == 0, "radar bearing 0");
  CHECK(st.radar.takeTurns == 1 && st.radar.yourTurn == 1 && st.radar.warn5s == 1, "radar flags set");
  CHECK(st.radar.pipCount == 3, "3 pips parsed");
  CHECK(st.radar.pips[0].id == 1 && st.radar.pips[0].bearingDeg == -38 &&
            st.radar.pips[0].active == 0 && strcmp(st.radar.pips[0].label, "Alex") == 0,
        "pip 0 Alex");
  CHECK(st.radar.pips[1].id == 2 && st.radar.pips[1].bearingDeg == 0 &&
            st.radar.pips[1].active == 1 && strcmp(st.radar.pips[1].label, "Priya") == 0,
        "pip 1 Priya active with * stripped");
  CHECK(st.radar.pips[2].id == 3 && st.radar.pips[2].bearingDeg == 42 &&
            st.radar.pips[2].active == 0 && strcmp(st.radar.pips[2].label, "Marcus") == 0,
        "pip 2 Marcus");
  CHECK(strcmp(st.radar.turnLabel, "NEXT 18s") == 0, "turn label parsed");
  CHECK(hud_active_view(&st, 15000u) == HUD_VIEW_CAPTIONS, "fresh radar shows CAPTIONS view");

  // Cap at 6 pips and skip malformed tokens safely
  CHECK(send_frame(&st, HUD_KIND_RADAR, 0, HUD_BEARING_UNKNOWN, HUD_RADAR_FLAG_TAKE_TURNS,
                   "bad|0:10:Zero|1:-60:A|2:-40:B|3:-20:C|4:0:D*|5:20:E|6:40:F|7:60:G|T:YOUR TURN", 16000u) == 1,
        "7 pips + malformed tokens handled");
  CHECK(st.radar.pipCount == HUD_MAX_RADAR_PIPS, "capped at 6 pips");
  CHECK(st.radar.pips[3].active == 1 && strcmp(st.radar.pips[3].label, "D") == 0, "star active works without arg1");
  CHECK(strcmp(st.radar.turnLabel, "YOUR TURN") == 0, "turn label parsed after 7th pip");

  // Radar expires after HUD_RADAR_TTL_MS (10s)
  CHECK(hud_tick(&st, 26000u, 0.0f) == 1, "radar expires after 10s");
  CHECK(st.radar.active == 0, "radar inactive after expiry");
  CHECK(hud_active_view(&st, 26000u) == HUD_VIEW_STATUS, "returns to STATUS after radar expires");
}

static void test_view_priority_and_rollover(void) {
  HudState st;
  hud_init(&st);

  // Set up all 4 layers simultaneously near uint32_t rollover!
  uint32_t t0 = 0xFFFFF000u;
  CHECK(send_frame(&st, HUD_KIND_FINAL, 1, 0, 0, "Caption active", t0) == 1, "layer: caption");
  CHECK(send_frame(&st, HUD_KIND_CARD, HUD_SLOT_COMMISSION, HUD_BEARING_UNKNOWN, 0,
                   "COMMISSION\nSIG -58dBm", t0 + 10u) == 1, "layer: active card");
  CHECK(send_frame(&st, HUD_KIND_CARD, HUD_SLOT_FOLLOWUP, HUD_BEARING_UNKNOWN, HUD_CARD_FLAG_GLANCE_ONLY,
                   "FOLLOW-UP\nCall clinic", t0 + 20u) == 1, "layer: glance card");
  uint8_t sev_urgent = (uint8_t)(HUD_SEV_URGENT << HUD_ALERT_SEV_SHIFT);
  CHECK(send_frame(&st, HUD_KIND_ALERT, HUD_ALERT_ALARM, 0, sev_urgent, "FIRE ALARM", t0 + 30u) == 1,
        "layer: alert");
  CHECK(hud_tick(&st, t0 + 40u, 22.0f) == 1, "enter glance pitch");

  // 1. ALERT wins over glance + active card + captions
  CHECK(hud_active_view(&st, t0 + 40u) == HUD_VIEW_ALERT, "priority 1: ALERT");

  // Rollover test: alert expires at t0 + 30 + 8000 = 0x00000F5Eu
  uint32_t after_rollover = t0 + 30u + 7999u;
  CHECK(hud_active_view(&st, after_rollover) == HUD_VIEW_ALERT, "alert still active across uint32 rollover");
  CHECK(hud_tick(&st, t0 + 30u + 8000u, 22.0f) == 1, "alert expires cleanly after uint32 rollover");

  // 2. GLANCE_CARD wins when pitch > 18 deg
  CHECK(hud_active_view(&st, t0 + 30u + 8000u) == HUD_VIEW_GLANCE_CARD, "priority 2: GLANCE_CARD on head-up");

  // 3. Pitch down -> ACTIVE_CARD wins over CAPTIONS
  CHECK(hud_tick(&st, t0 + 30u + 8100u, 5.0f) == 1, "exit glance pitch");
  CHECK(hud_active_view(&st, t0 + 30u + 8100u) == HUD_VIEW_ACTIVE_CARD, "priority 3: ACTIVE_CARD");

  // 4. Clear active card -> CAPTIONS wins over glance card
  CHECK(send_frame(&st, HUD_KIND_CARD, HUD_SLOT_COMMISSION, HUD_BEARING_UNKNOWN, HUD_CARD_FLAG_CLEAR_SLOT,
                   "", t0 + 30u + 8200u) == 1, "clear active card");
  CHECK(hud_active_view(&st, t0 + 30u + 8200u) == HUD_VIEW_CAPTIONS, "priority 4: CAPTIONS");

  // 5. Captions expire (> 20s after t0) -> idle GLANCE_CARD reveals
  CHECK(hud_active_view(&st, t0 + 20001u) == HUD_VIEW_GLANCE_CARD, "priority 5: idle GLANCE_CARD");

  // 6. Clear glance card -> STATUS
  CHECK(send_frame(&st, HUD_KIND_CARD, HUD_SLOT_FOLLOWUP, HUD_BEARING_UNKNOWN, HUD_CARD_FLAG_CLEAR_SLOT,
                   "", t0 + 20100u) == 1, "clear glance card");
  CHECK(hud_active_view(&st, t0 + 20100u) == HUD_VIEW_STATUS, "priority 6: STATUS");
}

int main(void) {
  test_ios_161_compat();
  test_unknown_kind_non_mutation();
  test_multiframe_and_kind_change();
  test_alert_overlay_ttl_and_clear();
  test_cards_glance_hysteresis_and_ttl();
  test_radar_parsing_and_take_turns();
  test_view_priority_and_rollover();

  printf(failures ? "%d FAILED\n" : "all protocol tests passed\n", failures);
  return failures != 0;
}
