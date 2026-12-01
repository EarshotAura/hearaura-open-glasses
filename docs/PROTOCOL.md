# Open glasses link, version 1

Any Bluetooth LE device that offers this service can be driven by any app
that speaks it. The glasses side is in `../firmware/`. The first app is
HearAura on iPhone; nothing in the link is particular to HearAura, to
iPhone, or to captions from speech. `../hosts/` lists the apps and has a
small example that runs on a laptop.

Two words used below: the **glasses** are the device you wear, and the
**host** is whatever drives them (a phone, a laptop, a small computer in a
pocket).

## Where the thinking happens

The link does not care. Three places are possible, and a build can mix them:

- **On the host.** Turning speech into text, translating, summarising,
  answering a question. The host sends the result as text.
- **On the glasses.** The board finds where a voice is and how far away a
  face is today. Other things a small board can recognise by itself (a
  doorbell, a name being called, a wake word) have a channel reserved below.
- **Somewhere else.** A host may pass work to another machine. That is the
  host's business and its privacy promise to make; the link carries only
  what the tables below say.

## Service

| | UUID | Direction | Properties |
|---|---|---|---|
| Service | `8E7F1A50-0871-4A2C-9D4B-6A1B5C0E0001` | | advertise this UUID |
| Captions | `8E7F1A50-0871-4A2C-9D4B-6A1B5C0E0002` | host to glasses | write without response |
| Sensors | `8E7F1A50-0871-4A2C-9D4B-6A1B5C0E0003` | glasses to host | notify (optional) |
| Audio | `8E7F1A50-0871-4A2C-9D4B-6A1B5C0E0004` | glasses to host | notify (reserved) |
| About | `8E7F1A50-0871-4A2C-9D4B-6A1B5C0E0005` | glasses to host | read (optional) |
| Events | `8E7F1A50-0871-4A2C-9D4B-6A1B5C0E0006` | glasses to host | notify (reserved) |

Only Captions is required. No pairing or bonding is needed.

## Rules that keep old and new working together

1. Bytes that are defined never change meaning.
2. New things get a new kind number or a new characteristic.
3. Glasses ignore a caption kind they do not know without changing existing
   state (`speaker`, `bearing`, `liveText`, `lastFinal`, or `lastCaptionAt`).
   Hosts ignore a characteristic, an About field, trailing sensor bytes, or
   an event they do not know.
4. A host reads About, if it is there, before sending anything newer than
   kinds 1 to 3, and checks `ABOUT.kinds` before sending kinds 5 to 7.

## Caption frames (host to glasses)

Every `CAPTIONS` (`...0002`) write uses the same 4-byte header followed by
UTF-8 text: `[kind, arg1, bearing, flags, utf8...]`.

| Byte | Meaning |
|---|---|
| 0 | `kind`: frame kind (see below) |
| 1 | `arg1`: speaker number for kinds 1 to 4 (`0` = unknown or nobody, `1..255` = anonymous speaker); `alert_code` for kind 5; `slot` for kind 6; `active_speaker` for kind 7 |
| 2 | `bearing`: signed 8-bit integer in steps of 2 degrees relative to straight ahead, positive to the wearer's right. `-128` (`0x80`) = unknown or omni |
| 3 | `flags`: bit 0 (`0x01`) = `more` (more frames of this payload follow). Bits 1 to 7 are `0` for kinds 1 to 4 and defined per kind for kinds 5 to 7 |
| 4... | UTF-8 text. Text is split only between characters, so each frame is valid UTF-8 on its own |

| Kind | Name | Meaning |
|---|---|---|
| 1 | Live | The sentence being spoken. Replaces the previous live text. Byte-identical across all versions |
| 2 | Final | A finished sentence. Commits to `lastFinal` and clears live text. Byte-identical across all versions |
| 3 | Clear | Captions stopped. Clears live text, `lastFinal`, speaker, and active radar strip. Byte-identical across all versions |
| 4 | Note | Text that nobody said (a translation, an assistant answer, a summary, or a fallback alert). Shown like a final sentence with no speaker. Byte-identical across all versions |
| 5 | Alert | Non-destructive sound or safety alert overlay with auto-TTL; preserves `lastFinal` underneath |
| 6 | Card | Structured multi-line HUD card in a numbered slot (`0..15`), optional head-up glance gating and TTL |
| 7 | Radar | Multi-speaker spatial radar pips and optional Take Turns cue for the caption top strip |
| 8 to 127 | Reserved | Reserved for later versions of this link |
| 128 to 255 | Private | Yours: for experiments between your own host and your own glasses |

A long payload arrives as several frames; join them until a frame with bit 0
clear. If `kind` changes mid-fragment, discard the incomplete fragment and
start fresh with the new frame. Live text is sent at most five times a
second. Ask for a large MTU (185 or more is typical on iPhone) and never
send less than 20 bytes a frame.

Starting in firmware `0.5.0`, the glasses validate `kind` before touching
any field. Unknown `kind` bytes (`0`, `8..255`) are dropped immediately so
they never overwrite `speaker`, `bearing`, `liveText`, `lastFinal`, or
`lastCaptionAt` (and never disturb an in-flight multi-frame caption).

A minimal display shows the newest live text, and replaces it with nothing
on clear. A fuller one keeps the last one or two final sentences above it,
draws each speaker in its own colour, and puts the text on the side the
bearing points to.

### Kind 5: Alert (`ALERT`)

A non-destructive overlay for ambient sound markers and safety alerts. When
the alert expires or is cleared, `lastFinal`, `liveText`, `speaker`, and
`bearing` are still intact underneath.

- `arg1`: `alert_code`
  - `0` = `generic`
  - `1` = `alarm` (smoke or fire alarm)
  - `2` = `siren`
  - `3` = `doorbell`
  - `4` = `knock`
  - `5` = `name` (wearer's name called)
  - `6` = `baby`
  - `7` = `dog`
  - `8` = `loud_room`
- `bearing`: signed 2-degree steps toward the sound source, or `0x80` for omni/unknown.
- `flags`:
  - bit 0 (`0x01`): `more` (continuation frame)
  - bits 1..2 (`(flags >> 1) & 0x03`): `severity` (`0` = info, `1` = notice, `2` = urgent, `3` = critical)
  - bit 3 (`0x08`): `clear_alert` (dismiss the active alert immediately without touching captions or cards)
- Payload: short plain UTF-8 label (for example `SMOKE ALARM` or `DOORBELL`).
  If empty, firmware substitutes a short default label for `alert_code`.
- Auto-TTL: `4 s` for `info` and `notice` (`severity` 0 or 1); `8 s` for
  `urgent` and `critical` (`severity` 2 or 3). Non-critical alerts keep a
  muted bottom line of `lastFinal` visible on 128x64 screens.

### Kind 6: Card (`CARD`)

A structured plain-UTF-8 card stored in one of 16 numbered slots (`0..15`),
used for glanceable follow-ups, room commissioning readouts, status
summaries, and open host plugins.

- `arg1`: `slot` (`0..15`; slots `16..255` are ignored)
  - `0` = ephemeral
  - `1` = follow-up
  - `2` = room commissioning
  - `3` = status
  - `4..15` = host plugins
- `bearing`: optional directional anchor in 2-degree steps, or `0x80` if none.
- `flags`:
  - bit 0 (`0x01`): `more` (continuation frame)
  - bit 1 (`0x02`): `glance_only` (reveal when head pitch rises above `+18` degrees or when captions are idle; never interrupt active speech. Exit hysteresis is below `+13` degrees)
  - bit 2 (`0x04`): `clear_slot` (clear only this slot)
  - bits 3..4 (`(flags >> 3) & 0x03`): `ttl` (`0` = sticky, `1` = `6 s`, `2` = `15 s`, `3` = `60 s`)
- Payload: newline-delimited (`\n`) plain UTF-8 text. Line 1 is the title
  bar and lines 2 to 4 are body lines (`<= 21` characters per line is
  recommended for 128x64 monochrome OLED screens).

### Kind 7: Radar (`RADAR`)

A compact multi-speaker spatial strip and optional Take Turns cue rendered
across the top 10 pixels of the caption view.

- `arg1`: `active_speaker` (`0` = none, `1..255` = active speaker ID).
- `bearing`: active speaker bearing in 2-degree steps, or `0x80` if unknown.
- `flags`:
  - bit 0 (`0x01`): `more` (continuation frame)
  - bit 1 (`0x02`): `take_turns_on`
  - bit 2 (`0x04`): `your_turn`
  - bit 3 (`0x08`): `warn_5s` (five-second turn warning)
- Payload: pipe-delimited (`|`) UTF-8 tokens:
  - Speaker pips: `<id>:<bearing_deg>:<label>` (up to 6 speakers, bearing
    in signed degrees). Append `*` to `<label>` to mark that speaker active
    (or match `active_speaker` in `arg1`).
  - Optional turn cue: `T:<turn label>` (for example `T:NEXT 18s` or
    `T:YOUR TURN`).
  - Example: `1:-38:Alex|2:0:Priya*|3:42:Marcus|T:NEXT 18s`
- Freshness: the radar strip expires automatically after 10 seconds without
  an update, or immediately on `kind = 3` (`Clear`).

### View priority on 128x64 glasses

1. Active `ALERT` (highest priority; preserves `lastFinal` underneath)
2. `CARD` with `glance_only` set when head pitch hysteresis is active (`> +18` deg enter, `< +13` deg exit)
3. Active non-glance `CARD` (most recently updated slot)
4. `CAPTIONS` (live or final text within 20 s, plus top Radar Strip while fresh)
5. `CARD` with `glance_only` set when idle (no active captions or fresh radar)
6. Hardware status page

### Backward compatibility and `ABOUT.kinds` fallback

Shipped hosts such as HearAura iOS 1.6.1 only send `kind = 1, 2, 3` with
`flags` bit 0 and parse bytes `0..11` of `SENSORS`. Firmware `0.5.0` keeps
that wire contract byte-identical.

When a newer host connects to older `v0.4.0` glasses (`ABOUT.kinds` is
`[1,2,3,4]`, or `ABOUT` is absent so only `[1,2,3]` are assumed):

- `ALERT` (`kind = 5`): downgrade to `kind = 4` (`Note`) prefixed with
  `[ALERT] ` (or `kind = 2` if `4` is not in `ABOUT.kinds`).
- `CARD` (`kind = 6`): downgrade non-glance cards to a single-line `kind = 4`
  (`Note`) summary (or `kind = 2` if `4` is unsupported). Skip `glance_only`
  cards so they do not interrupt active speech.
- `RADAR` (`kind = 7`): skip sending.

## Sensor reports (glasses to host, optional)

Eight bytes, about ten times a second. Each value is a little-endian signed
16-bit count of hundredths of a degree.

| Bytes | Meaning |
|---|---|
| 0-1 | Yaw: which way the head points. Grows turning right. Any fixed zero. |
| 2-3 | Pitch |
| 4-5 | Roll |
| 6-7 | Voice bearing: where the loudest voice is relative to straight ahead, positive to the right. `0x7FFF` = nobody speaking |

Glasses with a camera may send four more bytes (twelve in all). The camera
picture stays on the glasses; only these numbers are sent.

| Bytes | Meaning |
|---|---|
| 8-9 | Voice elevation: how far above (positive) or below straight ahead the speaker's face is, same units. `0x7FFF` = unknown |
| 10-11 | Voice distance in centimetres, unsigned, estimated from the size of the face. `0` = unknown |

Bytes `0..11` never change layout so HearAura iOS 1.6.1 and other existing
hosts continue to parse every report unchanged (hosts check `len >= 8` and
`len >= 12` and ignore any trailing bytes).

Glasses that report ambient sound or auxiliary commissioning telemetry may
append four optional trailing bytes (sixteen in all). When no camera is
present, populate bytes `8..11` with `0x7FFF` and `0x0000` before appending
bytes `12..15`.

| Bytes | Type | Meaning |
|---|---|---|
| 12 | `uint8` | `ambientDb`: estimated ambient sound level in dB SPL (`0` = unknown) |
| 13 | `uint8` | `statusBits`: reserved glasses status bitfield (`0` = none) |
| 14 | `int8` | `auxRssi`: auxiliary loop or broadcast receiver RSSI in dBm (`-128` / `0x80` = unknown) |
| 15 | `uint8` | `reserved`: set to `0` |

What a host does with these is up to it. HearAura adds yaw and voice bearing
to get a direction in the room, and numbers speakers by direction: voices
within 25 degrees of each other are one person, up to six people. Nobody is
identified and nothing about a voice is stored. The speaker number and the
bearing relative to the head's current direction then come back in every
caption frame.

## About (glasses to host, optional)

One read returns a short piece of JSON saying what these glasses are, so a
host can decide what to send:

```json
{"link":1,"firmware":"0.5.0","screen":[128,64],"motion":true,
 "mics":"row","camera":true,"kinds":[1,2,3,4,5,6,7],"ai":["voice-direction","face-distance"]}
```

| Field | Meaning |
|---|---|
| `link` | The version of this document the glasses follow |
| `firmware` | The glasses' own program version, for people to read |
| `screen` | Width and height in pixels of a screen on the glasses, or `null` |
| `motion` | Whether sensor reports carry real head direction |
| `mics` | `none`, `pair`, `row`, `corners` or `strip` |
| `camera` | Whether there is a camera |
| `kinds` | The caption kinds the glasses understand |
| `ai` | What the glasses work out by themselves. Today: `voice-direction`, `face-distance`. New names may appear; ignore ones you do not know |

Glasses without About are treated as understanding kinds 1 to 3.

## Audio (reserved)

Planned: the glasses' microphone as 16 kHz mono mu-law: a 4-byte big-endian
sequence number, then one byte per sample. No host subscribes to it yet.

## Events (reserved)

Planned: things the glasses recognise by themselves, sent when they happen:
one byte for the kind of event, then a short UTF-8 label (for example a
sound the board has learned, or a wake word). Nothing sends or reads it yet.
It is here so that a board that can recognise something has a place to say
so without changing anything above.

A picture channel is deliberately not reserved. Pictures staying on the
glasses is a promise this project makes to the people the camera points at.

## Not tested on hardware

`firmware/src/doa.h` holds the direction maths. `tests/test_doa.c` runs it on
simulated sound: `cc -O2 -o test_doa tests/test_doa.c -lm && ./test_doa`.
`firmware/src/hud_modes.h` holds the protocol frame parser and HUD state
machine. `tests/test_protocol.c` exercises all frame kinds, unknown-kind
isolation, multi-frame chunking, alert TTLs, card glance hysteresis, and
radar parsing: `cc -O2 -o test_protocol tests/test_protocol.c && ./test_protocol`.
The caption and sensor byte formats are pinned by unit tests in the HearAura
app. As of this writing the link has not been exercised on real hardware. If
you build against it, open a build report.
