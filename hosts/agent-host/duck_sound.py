#!/usr/bin/env python3
"""duck_sound.py: house sounds become an alert, a card or a stop. Never motion.

Stdlib only. agent-host hands every sound event (Events kind 1, docs/PROTOCOL.md)
to the one SoundHandler duck.py builds with `--duck`. The handler is given
four things and nothing else:

- `stop(reason)`: the duck's shared stop path. It sends robot.stop, the duck
  stays standing, and it answers what it sent.
- `notify(fields)`: draws one alert or card on the glasses.
- `in_flight()`: whether a duck action is running right now.
- `tier`: PRACTICE or REAL, for the card.

It holds no connection to the duck, so it cannot ask the duck for anything
but a stop. A sound never creates a prompt and never answers one: a prompt needs
the wearer's own double tap.

The labels it knows are fixed (SOUND_CODES, the kind 5 alert codes). Any
other label is ignored and logged. The trigger is a label the glasses or a
test sends; there is no microphone classifier here.

While a duck action is in flight: the stop goes out first, then a kind 5
alert, then a card in slot 6, `STOP SENT: doorbell`. duck.py follows that
with STOPPED or STOP NOT CONFIRMED once it has read the duck back. To go on,
the agent sends a new plan and the wearer double taps a new card.

While the duck is idle: the alert, and a notice card whose last line is
`sound never moves it`. Nothing goes to the duck.
"""
import logging
import time

# Label -> kind 5 alert_code (docs/PROTOCOL.md): 1 alarm, 2 siren, 3 doorbell,
# 4 knock, 7 dog, 8 loud_room.
SOUND_CODES = {
    "doorbell": 3,
    "alarm": 1,
    "smoke_alarm": 1,
    "siren": 2,
    "knock": 4,
    "dog": 7,
    "loud_room": 8,
}
ALERT_TEXT = {
    "doorbell": "DOORBELL", "alarm": "ALARM", "smoke_alarm": "SMOKE ALARM",
    "siren": "SIREN", "knock": "KNOCK", "dog": "DOG", "loud_room": "LOUD ROOM",
}
# The word a 21-character card row has room for.
CARD_WORD = {"smoke_alarm": "smoke", "loud_room": "loud room"}
# Alarms and sirens are critical (3); the rest are urgent (2).
SEVERITY = {"alarm": 3, "smoke_alarm": 3, "siren": 3}
DEFAULT_SEVERITY = 2
REPEAT_S = 2.0  # the same label again within this is one sound, not two

SLOT = 6
CARD_TTL_S = 15
IDLE_FOOTER = "sound never moves it"
NOTHING_SENT = "nothing sent to duck"

log = logging.getLogger("agent-host.duck-sound")


def normalize(label):
    """'Smoke alarm' -> 'smoke_alarm'. Anything not a plain word list -> ''."""
    if not isinstance(label, str):
        return ""
    words = label.strip().lower().replace("-", " ").replace("_", " ").split()
    return "_".join(words) if words and all(w.isalpha() for w in words) else ""


class SoundHandler:
    """Turns one sound label into a stop, an alert and a card. See the module docstring."""

    def __init__(self, stop, notify, in_flight, tier, clock=time.monotonic):
        if tier not in ("PRACTICE", "REAL"):
            raise ValueError("tier must be PRACTICE or REAL")
        self._stop = stop
        self._notify = notify
        self._in_flight = in_flight
        self.tier = tier
        self.clock = clock
        self._last = {}  # label -> when it was last handled
        self.ignored = []  # labels not on the list, newest last
        self.handled = []  # (label, "stop" | "notice"), newest last

    def __call__(self, raw_label):
        label = normalize(raw_label)
        if label not in SOUND_CODES:
            self.ignored.append(str(raw_label)[:48])
            log.info("sound %r is not on the list: ignored", str(raw_label)[:48])
            return {"action": "ignored", "label": str(raw_label)[:48]}
        now = self.clock()
        last = self._last.get(label)
        if last is not None and now - last < REPEAT_S:
            return {"action": "repeat", "label": label}
        self._last[label] = now
        code, text = SOUND_CODES[label], ALERT_TEXT[label]
        severity = SEVERITY.get(label, DEFAULT_SEVERITY)
        if self._in_flight():
            # The stop first: nothing drawn may delay it.
            sent = self._stop("sound:" + label)
            ok = bool(isinstance(sent, dict) and sent.get("sent"))
            err = str(sent.get("error") or "") if isinstance(sent, dict) else "no answer"
            self._alert(text, code, severity, "DUCK STOP SENT" if ok else "STOP NOT SENT")
            word = CARD_WORD.get(label, label)
            if ok:
                rows = [f"STOP SENT: {word}", self.tier, "not confirmed yet", "pick the duck up"]
            else:
                title = "LANE BLOCKED" if err == "lane_blocked" else "STOP NOT SENT"
                rows = [title, self.tier, f"heard {word}", "pick the duck up"]
            self._card(rows)
            self.handled.append((label, "stop"))
            log.info("sound %s while the duck was busy: stop %s", label, "sent" if ok else "NOT sent")
            return {"action": "stop", "label": label, "sent": ok}
        self._alert(text, code, severity, "duck idle")
        self._card([f"HEARD: {CARD_WORD.get(label, label)}", self.tier, NOTHING_SENT, IDLE_FOOTER])
        self.handled.append((label, "notice"))
        log.info("sound %s while the duck was idle: alert only", label)
        return {"action": "notice", "label": label}

    def _alert(self, text, code, severity, line):
        self._notify({"kind": "alert", "title": text, "lines": [self.tier, line],
                      "severity": severity, "code": code})

    def _card(self, rows):
        self._notify({"kind": "card", "slot": SLOT, "title": rows[0], "lines": rows[1:],
                      "ttl_s": CARD_TTL_S})
