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

---

## 8. Wheelchair Multimodal Assistive & Neuro XR Variant (`assistive-neuro-xr-wheelchair`)

Designed for wheelchair users who need redundant, low-fatigue communication channels (head aim, optical eye blink/wink, sip-and-puff breath, EOG/alpha-EEG, jaw/brow EMG, universal `3.5 mm` wheelchair ability switch, stereo voice mics, local AAC spoken audio, and silent temple haptics).

> **CRITICAL ELECTRICAL & NON-MEDICAL SAFETY RULES:**
> 1. **Strictly Isolated Battery Power Only:** Whenever `AD8232` or `Grove EMG` electrodes touch skin, the device MUST run **exclusively on its internal `3.7V` protected LiPo battery (`1528-1838-ND`)**. **NEVER plug in USB-C, a laptop, a wheelchair charger, or any mains-powered supply while electrodes are attached to a person.**
> 2. **Non-Medical & `0 PL/SIL`:** This is open assistive communication and human-intent research hardware, not a medical device. When paired with shared-autonomy robotics (such as Graft Robotics), all biosignal and intent streams carry **`0 PL/SIL`** credit and can only propose or confirm bounded actions behind deterministic gating, physical guarding, and an immediately reachable hardwired **ISO 13850 E-stop**.
> 3. **Fail-Closed Electrode Lead-Off (`ABSTAIN`):** `AD8232 LO+` and `LO-` wire directly to `AW9523 P3` and `P4`. If any electrode lifts or disconnects, firmware immediately displays `ELECTRODE OFF (ABSTAIN)` and suppresses biosignal triggers instead of firing on floating noise.

### 8.1 Split Weight Architecture (Featherlight Frame + Headrest/Collar Pod)

- **On the Glasses Frame (Featherlight):** `1.27"` RGB OLED + optics, `BNO085` IMU, `2x VCNL4040` optical blink/lux sensors (aimed at left/right brow or lower eyelid), `2x ICS-43434` mics, `DRV2605L` + `10 mm` coin haptic motor, `AT42QT1010` temple tap.
- **In the Collar-Clip or Wheelchair Headrest Pod:** `XIAO ESP32-S3`, `PCA9548A` mux, `AW9523` expander, `ADS1115` 16-bit ADC, `AD8232` EOG/EEG board, `Grove EMG` board, `MPRLS` sip-and-puff sensor (`2.5 mm` stainless barb -> replaceable food-grade `3/32"` silicone straw on a flexible gooseneck), `MAX98357A` + `8 Ohm 1W` AAC speaker, `3.5 mm` ability switch jack (`CP1-3523N-ND`), `MAX17048` fuel gauge, `1200 mAh` protected LiPo (`1528-1838-ND`), and `1528-1862-ND` JST-PH slide switch.

### 8.2 XIAO ESP32-S3 Pinout (Full-Duplex I2S + 20 MHz SPI + Isolated `PCA9548A` I2C)

| XIAO Pin | GPIO | Connected Signal | Notes |
|---|---|---|---|
| `D0` | `GPIO1` | Full-Duplex I2S `BCLK` | Shared clock for `2x ICS-43434` mics AND `MAX98357A` AAC speaker amp |
| `D1` | `GPIO2` | Full-Duplex I2S `LRCLK` | Shared word select for `2x ICS-43434` mics AND `MAX98357A` |
| `D2` | `GPIO3` | I2S Mic Input (`DIN`) | Front-Left (`SEL -> GND`) + Front-Right (`SEL -> 3V3`) `ICS-43434` |
| `D3` | `GPIO4` | `OLED_DC` | Data/Command pin for `1.27"` `SSD1351` RGB OLED |
| `D4` / `D5` | `GPIO5` / `GPIO6` | I2C STEMMA QT (`SDA` / `SCL`) | Drives **`PCA9548A` (`0x70`)** master bus only (clean `~5 kOhm` pull-up load!) |
| `D6` | `GPIO43` | I2S AAC Speech Output (`DOUT`) | Drives `MAX98357A DIN` (USB-C native CDC serial on `GPIO19/20` stays unaffected) |
| `D7` | `GPIO44` | Spare | Free for external wheelchair UART or interrupt line |
| `D8` | `GPIO7` | `SPI_SCK` | 20 MHz hardware SPI clock to RGB OLED |
| `D9` | `GPIO8` | `OLED_CS` | Chip Select for RGB OLED |
| `D10` | `GPIO9` | `SPI_MOSI` | 20 MHz hardware SPI data to RGB OLED |

### 8.3 `PCA9548A` (`0x70`) 8-Channel Isolated I2C Map

Isolating all 8 I2C boards behind `PCA9548A` prevents `10 kOhm` pull-up overload and lets two fixed-address `VCNL4040` (`0x60`) sensors detect independent left-eye and right-eye winks.

| PCA9548A Channel | Connected Board | DigiKey Part # | I2C Addr | Function |
|---|---|---|---|---|
| **Ch 0** | `BNO085` 9-DOF IMU | `1528-4754-ND` | `0x4A` | Head aim, cursor dwell, micro-nods, motion-artifact rejection |
| **Ch 1** | `ADS1115` 16-Bit 4-Ch ADC | `1528-1085-ND` | `0x48` | `A0`=`AD8232` EOG/alpha-EEG out; `A1`=`Grove EMG` out; `A2`=spare FSR; `A3`=mid-rail ref |
| **Ch 2** | `MPRLS` 0-25 PSI Ported Sensor | `1528-2713-ND` | `0x18` | Soft/hard **sip-and-puff** breath switch via `2.5 mm` barbed straw |
| **Ch 3** | Left `VCNL4040` Prox/Lux | `1528-4161-ND` | `0x60` | Contactless left-eye blink/wink + ambient lux auto-dimming |
| **Ch 4** | Right `VCNL4040` Prox/Lux | `1528-4161-ND` | `0x60` | Contactless right-eye blink/wink + ambient lux auto-dimming |
| **Ch 5** | `DRV2605L` Haptic Driver | `1528-1346-ND` | `0x5A` | Silent temple tactile confirmation (`1528-1177-ND` coin motor) |
| **Ch 6** | `AW9523` 16-Ch GPIO Expander | `1528-4886-ND` | `0x58` | `P0`=`OLED_RST`, `P1`=`AT42QT1010`, `P2`=`3.5 mm` wheelchair switch jack (active-LOW), `P3`=`AD8232 LO+`, `P4`=`AD8232 LO-`, `P5`=`MAX98357A SD` mute, `P6-P15` spare |
| **Ch 7** | `MAX17048` Fuel Gauge | `1528-5580-ND` | `0x36` | `1200 mAh` isolated LiPo State-of-Charge % telemetry over BLE |

### 8.4 Analog & Power Isolation Notes

- **Quiet `3V3` Biosignal Rail:** Power `AD8232` (`3.3V`, `1.65V` mid-rail) and `Grove EMG` (`3.3V`, `1.5V` standby, `0 to 3.3V` output) directly from XIAO `3V3`, feeding `ADS1115` configured at `+/-4.096V` PGA gain.
- **Speaker Rail Separation:** Power `MAX98357A VIN` from the switched `VBAT` rail (`3.5V to 4.2V`, after the `1528-1862-ND` slide switch) rather than `3V3`, so spoken AAC audio peaks never inject ripple into the microvolt EOG/EMG front-ends.
- **Universal Wheelchair Switch Jack (`CP1-3523N-ND`):** Wire jack **Tip** to `AW9523 P2` (internal pull-up enabled) and **Sleeve** to `GND`. Any standard `3.5 mm` mono assistive switch (Ablenet Jelly Bean, Spec Switch, Buddy Button, headrest/chin switch) works immediately with zero adapters.
- **8-Channel EEG Expansion (HearAura Neuro BLE):** Do not sample scalp EEG with ESP32's internal ADC. To scale beyond 1-ch EOG/alpha-EEG + 1-ch EMG into full 8-channel around-ear Auditory Attention Decoding (AAD), keep this exact glasses rig and pair a battery-powered wireless **PiEEG IronBCI (`TI ADS1299` 8-ch 24-bit 250 Hz BLE, `$420`) + Open-cEEGrid flexible around-ear arrays (`~$100 to $200`)** over the OpenGlasses Neuro BLE biosignal service.

---

## 9. HearAura Neuro Pro: Standalone 16-Ch `ADS1299` Wireless PCB Architecture

For the custom 4-layer PCB high-end R&D module ([`recipes/hearaura-neuro-pro/recipe.json`](../recipes/hearaura-neuro-pro/recipe.json), full live-verified 18-line DigiKey BOM in [`HEARAURA-NEURO-PRO-BOM.md`](HEARAURA-NEURO-PRO-BOM.md)), neural acquisition runs on a dedicated **Seeed XIAO `nRF52840`** (`1597-102010448-ND`) decoupled from the OpenGlasses `ESP32-S3` display/audio core:

| Bus / Domain | Connected ICs | Architecture Notes |
|---|---|---|
| **High-Speed SPI Bus (`nRF52840 SPIM`)** | `2x ADS1299IPAG` (daisy-chained or dual `CS`) + `ADPD4100` (fNIRS) + `AD5940` (EDA) | Share master `CLK` (`2.048 MHz`) and `START` pin between both `ADS1299` chips for phase-locked 16-channel `500 to 1,000 SPS` sampling; wire `ADS1299 #1 DRDY` to MCU interrupt |
| **Low-Speed I2C Bus (`nRF52840 TWIM`)** | `CEVA BNO086` (`0x4A`) + `2x MAXM86161` PPG (via I2C mux / separate bus since fixed `0x62` address) | Synchronizes head motion artifact rejection with bilateral around-ear PPG |
| **USB-UVC Host Transport (Separate)** | `2x Camemake OV9281` IR global-shutter cameras | Connects directly to Raspberry Pi / host USB (never routed through `nRF52840` BLE) |
| **Partitioned Analog / Digital Power Tree** | Upstream `3.7V -> 5.5V` low-noise boost (or bipolar `+/-2.5V` split rail) -> `2x TPS7A2050` (`5.0V` AVDD) + `2x TPS7A2033` (`3.3V` DVDD/IO) | `ADS1299` requires `AVDD - AVSS >= 4.75V`; never feed `TPS7A2050` directly from a 1S LiPo; isolate/time-multiplex `AD5940` excitation from `ADS1299` EEG inputs; strictly battery-only isolated operation whenever electrodes contact skin |

---

## 10. Workplace & Helmet Industrial Variants (Shared SPI `RFM95W` LoRa / `DWM3000` UWB + `PCA9548A`)

All five workplace and helmet showcase recipes ([`WORKPLACE-ROBOT-HELMET-BOMS.md`](WORKPLACE-ROBOT-HELMET-BOMS.md)) use the exact same zero-conflict `XIAO ESP32-S3` pinout so you can hot-swap STEMMA QT sensor cartridges (`MLX90640`, `AMG8833`, `VL53L1X`, `VL53L5CX`, `ADXL375`, `SCD41`, `BME688`, `SGP41`, `VEML7700`, `PA1010D` / `SAM-M10Q`) without re-wiring the main helmet harness:

| XIAO Pin | GPIO | Shared Industrial Helmet Role | Notes |
|---|---|---|---|
| `D0` / `D1` / `D2` | `GPIO1` / `2` / `3` | Stereo I2S `BCLK` / `LRCLK` / `DIN` | `2x ICS-43434` (`120 dB SPL` AOP mics; Left `SEL -> GND`, Right `SEL -> 3V3`) |
| `D3` | `GPIO4` | `OLED_DC` | Data/Command pin for `1.27"` `SSD1351` RGB OLED |
| `D4` / `D5` | `GPIO5` / `GPIO6` | I2C STEMMA QT (`SDA` / `SCL`) -> `PCA9548A` (`0x70`) | Isolates pull-ups and address collisions (e.g., `VEML7700` `0x10` + `PA1010D` `0x10`, or dual `0x29` ToF sensors!) |
| `D6` | `GPIO43` | `RADIO_CS` *(LoRa/UWB builds)* OR `MAX98357A DIN` *(speaker builds)* | Hardware Chip Select for `RFM95W` LoRa (`1528-1667-ND`) or `DWM3000EVB` UWB (`2312-DWM3000EVB-ND`); if combining BOTH UWB and `MAX98357A` (Warehouse build), move `DWM3000 CS` to `AW9523 P6` |
| `D7` | `GPIO44` | `SPI_MISO` | Shared SPI read line for `RFM95W` LoRa / `DWM3000EVB` UWB *(native USB-C on `GPIO19/20` stays untouched)* |
| `D8` / `D9` / `D10` | `GPIO7` / `8` / `9` | `SPI_SCK` / `OLED_CS` / `SPI_MOSI` | Shared hardware SPI bus (`20 MHz` RGB OLED + `8 MHz` LoRa/UWB, gated by separate `CS` pins) |
| `AW9523 P0..P6` | I2C `0x58` (`PCA9548A Ch 6`) | `P0`=`OLED_RST`, `P1`=`RADIO_RST`, `P2`=`RADIO_INT/DIO0`, `P3`=`3.5 mm` glove switch (`CP1-3523N-ND`, active-LOW), `P4`=`AT42QT1010`, `P5`=`MAX98357A SD`, `P6`=aux `CS` | Leaves `P7-P15` free for helmet status LEDs or extra glove buttons |

### `PCA9548A` (`0x70`) Industrial Sensor Channel Convention
- `Ch 0`: `BNO085` (`0x4A`) - 9-DOF helmet heading & dead-reckoning
- `Ch 1`: Thermal camera (`MLX90640` `0x33` or `AMG8833` `0x69`)
- `Ch 2`: Rangefinder / 3D depth (`VL53L1X` `0x29` or `VL53L5CX` `0x29`)
- `Ch 3`: Gas / environment (`BME688` `0x77` + `SCD41` `0x62` or `SGP41` `0x59`)
- `Ch 4`: Outdoor light / GNSS (`VEML7700` `0x10` on `Ch 4`; `PA1010D` `0x10` or `SAM-M10Q` `0x42` on `Ch 5` alongside `DRV2605L` `0x5A` so `VEML7700` and `PA1010D` `0x10` never collide!)
- `Ch 5`: `DRV2605L` (`0x5A`) + optional `PA1010D` (`0x10`) / `SAM-M10Q` (`0x42`)
- `Ch 6`: `AW9523` (`0x58`) + optional `ADXL375` (`0x53`)
- `Ch 7`: `MAX17048` (`0x36`) - rear-brim `1200 mAh` protected LiPo counterweight telemetry




