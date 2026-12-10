# HearAura OpenGlasses: Complete Hardware Pinouts & Wiring Diagrams

Verified directly against [`firmware/src/main.cpp`](../firmware/src/main.cpp) and [`firmware/src/eye.cpp`](../firmware/src/eye.cpp) for **Seeed Studio XIAO ESP32-S3** (`1597-113991114-ND`) and **Seeed Studio XIAO ESP32-S3 Sense** (`1597-113991115-ND`).

Zero pin conflicts exist between I2C, dual/quad I2S microphones, capacitive temple touch, UART0 serial debug, and the Sense OV2640 camera (`GPIO 10-18, 38-40, 47-48`).

> **Important:** Do not insert a microSD card into the XIAO ESP32-S3 Sense expansion board. The microSD slot shares `D8`, `D9`, and `D10` (`GPIO 7, 8, 9`).

---

## 1. Master XIAO ESP32-S3 Pinout Table

| XIAO Pin | ESP32-S3 GPIO | Subsystem | Connected Signal(s) | Notes |
|---|---|---|---|---|
| `D0` | `GPIO1` | I2S Mic Bus | `BCLK` / `SCK` on ALL I2S mics (2 or 4) | Shared clock across front + rear pairs |
| `D1` | `GPIO2` | I2S Mic Bus | `LRCLK` / `WS` on ALL I2S mics (2 or 4) | Shared word select across front + rear pairs |
| `D2` | `GPIO3` | I2S Front Pair | `DOUT` / `SD` from Front-Left + Front-Right mics | Left mic `SEL` -> `GND`; Right mic `SEL` -> `3V3` |
| `D3` | `GPIO4` | Array Geometry Strap | Open = Stereo/Rectangle; tie to `GND` = 4-Mic Row | Read at boot (`PIN_ROW` with `INPUT_PULLUP`) |
| `D4` | `GPIO5` | I2C STEMMA QT Bus | `SDA` (Blue STEMMA QT wire) | Daisy-chains OLED, BNO085, DRV2605L, MAX17048 |
| `D5` | `GPIO6` | I2C STEMMA QT Bus | `SCL` (Yellow STEMMA QT wire) | `400 kHz` Fast Mode I2C |
| `D6` | `GPIO43` | UART0 / Flex | `TX` (free on DIY glasses; fixed I2S on reSpeaker Flex) | Keep free for serial debug |
| `D7` | `GPIO44` | UART0 | `RX` (free on DIY glasses) | Keep free for serial debug |
| `D8` | `GPIO7` | Temple Touch Input | `AT42QT1010` `OUT` pin (`PIN_TOUCH`) | Active-HIGH momentary tap (Keep Moment / Recenter) |
| `D9` | `GPIO8` | Spare / Interrupt | Optional `BNO085 INT` or `MAX17048 ALRT` | Free for future interrupt or second touch pad |
| `D10` | `GPIO9` | I2S Rear Pair (Pro) | `DOUT` / `SD` from Rear-Left + Rear-Right mics | Rear-Left `SEL` -> `GND`; Rear-Right `SEL` -> `3V3` (unused on 2-mic Slim/Studio builds) |
| `3V3` | `3.3V` Rail | Logic Power | STEMMA QT Red wire + Mics `3V3` + AT42QT1010 `VDD` | Regulated 3.3V output from XIAO |
| `GND` | `GND` | Common Ground | STEMMA QT Black wire + Mics `GND` + AT42QT1010 `GND` | Star/bus ground across both temples |
| `BAT+` (back pad) | Battery `+` | Power Input | `EG1218` Slide Switch center pin -> `MAX17048` JST-PH Out `+` | Charges via XIAO USB-C when switch is ON |
| `BAT-` (back pad) | Battery `-` | Battery Ground | `MAX17048` JST-PH Out `-` (Black wire) | Verify polarity before plugging in LiPo |

---

## 2. I2C STEMMA QT Bus Map (Zero Address Collisions)

All four I2C peripherals chain together with **zero I2C soldering** using `1528-4209-ND` (XIAO header -> STEMMA QT), `1528-4399-ND` (50 mm), and `1528-4210-ND` (100 mm):

```text
XIAO ESP32-S3 (D4=SDA Blue, D5=SCL Yellow, 3V3 Red, GND Black)
   |
   +--> [0x3D / 0x3C] Monochrome OLED Display (5297 / 326 / 4440 / LCD-22495)
           |
           +--> [0x4A] Adafruit BNO085 9-DOF IMU (4754)
                   |
                   +--> [0x5A] Adafruit DRV2605L Haptic Driver (2305) ---> [10 mm Coin Motor 1201]
                           |
                           +--> [0x36] Adafruit MAX17048 Fuel Gauge (5580)
```

| Device | DigiKey Part # | Default I2C Address | Alternate Address | Pull-Ups & Notes |
|---|---|---|---|---|
| **1.12" 128x128 SH1107 OLED** | `1528-5297-ND` | `0x3D` | `0x3C` (solder jumper) | 1-line U8g2 change: `U8G2_SH1107_128X128_F_HW_I2C` |
| **0.96" 128x64 SSD1306 OLED** | `1528-1220-ND` | `0x3D` | `0x3C` | Plug-and-play with stock firmware (`U8G2_SSD1306_128X64`) |
| **0.91" 128x32 SSD1306 OLED** | `1528-4440-ND` | `0x3C` | N/A | Slim brow-bar (`U8G2_SSD1306_128X32`) |
| **0.66" 64x48 Micro OLED** | `1568-LCD-22495` | `0x3D` | `0x3C` | Minimalist pod (`U8G2_SSD1306_64X48_ER`) |
| **BNO085 9-DOF IMU** | `1528-4754-ND` | `0x4A` | `0x4B` (`DI` jumper) | Hardware sensor fusion quaternions (10 Hz BLE uplink) |
| **DRV2605L Haptic Driver** | `1528-1346-ND` | `0x5A` | Fixed | Connects `OUT+` / `OUT-` directly to coin motor `1528-1177-ND` |
| **MAX17048 Fuel Gauge** | `1528-5580-ND` | `0x36` | Fixed | Reads LiPo cell voltage & State-of-Charge % directly from JST-PH port |

*Pull-up check:* Each Adafruit STEMMA QT board includes `10 kOhm` pull-ups on `SDA`/`SCL`. Four boards in parallel yield `2.5 kOhm` total pull-up resistance, which is right in the ideal `2.2 kOhm` to `4.7 kOhm` sweet spot for `3.3V` `400 kHz` I2C.

---

## 3. Stereo (2-Mic) & 360-Degree Quad (4-Mic) I2S Microphone Wiring

Applies identically to **Adafruit ICS-43434** (`1528-6049-ND`, recommended `65 dB` SNR) and **Adafruit SPH0645LM4H** (`1528-1908-ND`):

| Mic Role | Mount Location | `3V` | `GND` | `BCLK` | `LRCL` / `WS` | `DOUT` | `SEL` (Channel Strap) |
|---|---|---|---|---|---|---|---|
| **Front-Left** | Left temple front (near hinge) | `3V3` | `GND` | `D0` (GPIO1) | `D1` (GPIO2) | `D2` (GPIO3) | **`GND`** (Left channel) |
| **Front-Right** | Right temple front (near hinge) | `3V3` | `GND` | `D0` (GPIO1) | `D1` (GPIO2) | `D2` (GPIO3) | **`3V3`** (Right channel) |
| **Rear-Left** *(Pro 4-mic)* | Left temple rear (behind ear, `~9 cm` back) | `3V3` | `GND` | `D0` (GPIO1) | `D1` (GPIO2) | `D10` (GPIO9) | **`GND`** (Left channel) |
| **Rear-Right** *(Pro 4-mic)* | Right temple rear (behind ear, `~9 cm` back) | `3V3` | `GND` | `D0` (GPIO1) | `D1` (GPIO2) | `D10` (GPIO9) | **`3V3`** (Right channel) |

*Routing tip:* Run the 4-conductor `30 AWG` silicone ribbon (`1528-2692-ND`) neatly tucked along the top rim across the nose bridge carrying `[3V3, GND, BCLK(D0), LRCL(D1)]` plus a slim return strand for `DOUT(D2)` (and `D10` on the 4-mic Pro build). Keep left/right spacing near `14 cm` (`MIC_WIDTH = 0.14f` in `main.cpp`) and front/rear spacing near `9 cm` (`MIC_DEPTH = 0.09f`).

---

## 4. Safe Wearable Power Tree (Zero Live Battery Soldering)

```text
[400 mAh Protected LiPo 1528-2731-ND]
          |
     (JST-PH plug)
          v
[MAX17048 Fuel Gauge 1528-5580-ND]  <-- STEMMA QT I2C (0x36) to XIAO
   (Pass-through JST-PH Port 2)
          |
  [JST-PH Pigtail 1528-261-ND]
     |                    |
   (Red +)             (Black -)
     v                    |
[EG1218 Slide Switch]     |
  (EG1903-ND)             |
     |                    |
     v                    v
[XIAO BAT+ Pad]      [XIAO BAT- Pad]
```

**Wearable LiPo Safety Rules:**
1. Always use a **protected LiPo pouch with built-in PCM** (`1528-2731-ND` `400 mAh` or `1528-4237-ND` `350 mAh`), mounted inside a **rigid 3D-printed rear-left temple pod** (never bent, punctured, or taped bare against skin).
2. Double-check JST-PH polarity with a multimeter before plugging into `MAX17048` (Adafruit standard: facing the keyed plug top, Red `+` on left, Black `-` on right).
3. Flip the `EG1218` slide switch **ON** while charging over XIAO's USB-C port (`~100 mA` built-in charge current), and **OFF** for transport or storage.

---

## 5. Temple Touch (`AT42QT1010`) & Haptic Wiring

### Capacitive Temple Touch (`1528-1782-ND`)
| AT42QT1010 Pin | XIAO ESP32-S3 Connection | Notes |
|---|---|---|
| `VDD` | `3V3` | `1.8V - 5.5V` logic safe |
| `GND` | `GND` | Common ground |
| `OUT` | `D8` (`GPIO7`) | Active-HIGH on finger tap; software debounced (`250 ms`) |
| `PAD` (sensor hole) | 15 x 5 mm copper tape strip on outer right temple | Cover with Kapton tape or thin matte-black 3D-printed temple skin (senses cleanly through `1 mm` plastic) |

### Silent Temple Haptics (`1528-1346-ND` + `1528-1177-ND`)
- Connect `DRV2605L` to the STEMMA QT I2C bus (`0x5A`).
- Solder the two leads of the `10 mm` vibrating coin motor (`1528-1177-ND`) to `DRV2605L` `+` and `-` pads (polarity does not matter for ERM motors).
- Glue the coin motor flat against the inside wall of the right temple tip (near the mastoid bone behind the ear) so a short `DRV2605L` Waveform #1 (`Strong Click`) feels crisp and stays completely silent to everyone nearby.

---

## 6. Optical Geometry & Weight Balance

- **Left Temple Pod (Counterweight):** `400 mAh` LiPo (`~9 g`) + `MAX17048` + Front-Left (+ Rear-Left) mic(s).
- **Right Temple Pod (Compute + Optics):** `XIAO ESP32-S3` (`~3 g`) + `BNO085` + `DRV2605L` + coin motor + `AT42QT1010` + `EG1218` switch + Front-Right (+ Rear-Right) mic(s) + OLED optical tube.
- **Collimator Focus Equation:** For a `f = 50 mm` plano-convex lens focusing the virtual captions comfortably at `2.0 m` (`d_i = -2000 mm`):
  `d_o = (50 * 2000) / (2000 + 50) = 48.8 mm` optical path length from OLED face (via first-surface mirror) to lens center.
- **Anti-Ghosting Checklist:**
  1. Line the inside of the 3D-printed optical tube with **matte-black paint or velvet tape** to absorb stray light.
  2. Put the **AR-coated face** of the 50/50 beam splitter away from the eye / mirror reflection path to suppress double text.
  3. Lay the **Lee #124 / #139 green gel** flat on the OLED glass to eliminate chromatic aberration and match HearAura's `#5CFF9D` optical waveguide palette.
  4. Enable horizontal display flip in firmware (`oled.setFlipMode(1)` or mirrored U8g2 rotation) so reflected text reads left-to-right.

---

## 7. Multi-Color RGB OLED Variant (SPI `SSD1351` / `SSD1331` Pinout)

For the **Multi-Color RGB OLED XR Glasses** (`recipes/multi-color-xr-rgb/recipe.json`) using a self-emissive 16-bit full-color OLED (`1528-1198-ND` 1.27" `128x96`, `1528-684-ND` 0.96" `96x64`, or `1528-1431-ND` 1.5" `128x128`):

- **Why Self-Emissive RGB OLED (Never IPS TFT LCD):** Black `#000000` pixels turn completely off, so colored speaker captions (`#70B5FF` Sky, `#4ADE80` Mint, `#FBBF24` Amber, `#C084FC` Iris) float cleanly over the real world with zero gray backlight rectangle.
- **No Green Gel + Use an Achromatic Doublet:** Remove the green gel filter and pair with an **achromatic doublet collimator** (`f = 25 to 50 mm`) so red, green, and blue focus in the same plane with zero color fringing.

### XIAO ESP32-S3 Pinout for Multi-Color SPI RGB OLED + Stereo ICS-43434 + AW9523

| XIAO Pin | GPIO | Connected Signal | Notes |
|---|---|---|---|
| `D0` | `GPIO1` | Stereo I2S `BCLK` | Both `ICS-43434` mics (Left + Right temples) |
| `D1` | `GPIO2` | Stereo I2S `LRCLK` | Both `ICS-43434` mics |
| `D2` | `GPIO3` | Stereo I2S `DOUT` | Front-Left (`SEL -> GND`) + Front-Right (`SEL -> 3V3`) |
| `D3` | `GPIO4` | `OLED_DC` | Data/Command pin on `SSD1351` / `SSD1331` |
| `D4` / `D5` | `GPIO5` / `GPIO6` | I2C STEMMA QT (`SDA` / `SCL`) | `BNO085 (0x4A)` -> `DRV2605L (0x5A)` -> `MAX17048 (0x36)` -> `AW9523 (0x58)` (zero conflicts!) |
| `D6` / `D7` | `GPIO43` / `GPIO44` | UART0 `TX` / `RX` | Kept completely free for USB/serial debug |
| `D8` | `GPIO7` | `SPI_SCK` (`CL` / `SCLK`) | 20 MHz hardware SPI clock to RGB OLED |
| `D9` | `GPIO8` | `OLED_CS` (`OC`) | Chip Select for RGB OLED |
| `D10` | `GPIO9` | `SPI_MOSI` (`SI` / `DIN`) | 20 MHz hardware SPI data to RGB OLED *(do not fit a microSD card)* |
| `AW9523 P0` | I2C `0x58` | `OLED_RST` (`R`) | Clean hardware reset for `SSD1351` / `SSD1331` |
| `AW9523 P1` | I2C `0x58` | `AT42QT1010 OUT` | Capacitive temple tap (with 14 spare GPIOs remaining on `AW9523`) |
| `3V3` / `GND` | Power | `OLED 3Vo/VIN` + `GND` | Tie OLED `VIN` to `3V3` (`SSD1351`/`SSD1331` breakouts include onboard boost regulator for OLED panel voltage) |

