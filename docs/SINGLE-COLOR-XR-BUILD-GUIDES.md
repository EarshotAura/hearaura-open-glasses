# Single-Color (`#5CFF9D`) XR Glasses Build Guides (DigiKey Edition)

Three tiered, home-buildable monochrome green XR glasses guides engineered for **HearAura OpenGlasses** (`BLE GATT 8E7F1A50-0871-4A2C-9D4B-6A1B5C0E0001`). Every electronics part uses a verified **DigiKey** part number and chains over solder-minimal **STEMMA QT / Qwiic** I2C cables.

See [`PINOUTS.md`](PINOUTS.md) for the exact zero-conflict XIAO ESP32-S3 pinout, I2C address map, I2S stereo/quad mic straps, safe LiPo power tree, and optical focus math.

---

## 1. Choose Your Build Tier

| Tier | Recipe ID | DigiKey Electronics | Optics Add-On | Key Capabilities | Best For |
|---|---|---:|---:|---|---|
| **Tier 1: Slim Daily** | [`single-color-xr-slim`](../recipes/single-color-xr-slim/recipe.json) | `~$83.51` | `~$35` | `0.91"` `128x32` OLED, camera-free XIAO ESP32-S3, BNO085, 2x SPH0645 stereo DOA, temple capacitive tap, 4 to 5 hr battery | Lightest everyday captions frame |
| **Tier 2: Studio Balanced** | [`single-color-xr-studio`](../recipes/single-color-xr-studio/recipe.json) | `~$120.75` | `~$35` | `1.12"` `128x128` OLED, XIAO Sense camera (face height/distance), BNO085, 2x ICS-43434 (`65 dB` SNR), DRV2605L silent haptics, MAX17048 BLE battery %, temple tap | Best overall daily + developer prototype |
| **Tier 3: Higher-End Pro 360** | [`single-color-xr-pro`](../recipes/single-color-xr-pro/recipe.json) | `~$138.65` | `~$35` DIY / `~$250` Lab / `~$300` Waveguide | Everything in Studio **plus 4x ICS-43434 quad-mic 360-degree rectangle** (resolves ahead vs. behind) + optional dual display (`128x128` SH1107 or plug-and-play `128x64` SSD1306) | Flagship home XR bench & R&D rig |

---

## 2. Display & Optics Variants

### Display Options (All STEMMA QT / Qwiic, Stocked on DigiKey)
| Variant | DigiKey Part # | Resolution | Controller | Price | Firmware Note |
|---|---|---|---|---:|---|
| **1.12" High-Density Square** *(Recommended for Studio / Pro)* | `1528-5297-ND` | `128 x 128` | `SH1107` (`0x3D`) | `$17.50` | 4 to 6 caption lines; swap U8g2 constructor in `main.cpp` to `U8G2_SH1107_128X128_F_HW_I2C` |
| **0.96" Widescreen Drop-In** *(Zero-code-change stock match)* | `1528-1220-ND` | `128 x 64` | `SSD1306` (`0x3D`) | `$17.50` | Plug-and-play with stock `U8G2_SSD1306_128X64_NONAME_F_HW_I2C` |
| **0.91" Ultra-Slim Brow-Bar** *(Recommended for Slim)* | `1528-4440-ND` | `128 x 32` | `SSD1306` (`0x3C`) | `$12.50` | Minimal height; use `U8G2_SSD1306_128X32_UNIVISION_F_HW_I2C` |
| **0.66" Micro Corner Pod** *(Smallest possible)* | `1568-LCD-22495` | `64 x 48` | `SSD1306` (`0x3D`) | `$14.85` | Ultra-compact glance HUD; use `U8G2_SSD1306_64X48_ER_F_HW_I2C` |

**Monochrome `#5CFF9D` Green Optics Trick:** Place a thin **520 to 535 nm green optical gel** (Lee `#124 Dark Green` or `#139 Primary Green`, `~$5`) directly onto the white OLED glass. Narrow-band green eliminates chromatic aberration through an inexpensive single BK7 glass lens and produces an Even-G1/G2-style phosphor green HUD on pure black.

### Optics Options (Order Separately from DigiKey)
1. **Home AR Combiner (`~$35`, recommended starting point):**
   - `30 x 30 mm`, `1.0 mm` thick **50R/50T Plate Beam Splitter with rear AR coating** (`~$17`, eliminates double-text ghosting)
   - `25 x 20 mm`, `1.0 mm` thick **Enhanced-Aluminum First-Surface Mirror** (`~$8`)
   - `20 mm` dia, `f = 45 to 50 mm` **Plano-Convex BK7 Glass Lens** (`~$6`)
   - **Lee `#124` / `#139` Green Optical Gel Swatch** (`~$5`)
2. **Lab-Grade Glass Upgrade (`~$250`, Edmund Optics):**
   - Edmund Optics `25 mm` 50R/50T VIS AR-coated plate beamsplitter + Stock `#65-553` `25 mm` FL MgF2-coated achromatic doublet (`~$135`).
3. **Future Waveguide Drop-In (`~$300`, Even G1/G2 thinness):**
   - **JBD 0.13" Monochrome Green MicroLED + Diffractive Waveguide Dev Engine** (`640x480` over SPI), keeping the exact same XIAO + BNO085 + ICS-43434 + haptic + touch harness.

---

## 3. Step-by-Step Assembly Sequence

1. **Bench Bring-Up (Zero Soldering):**
   - Flash `firmware/` onto your XIAO ESP32-S3 (`pio run -t upload` or via https://hearaura.app/build-glasses/).
   - Connect `1528-4209-ND` to XIAO `D4 (SDA)`, `D5 (SCL)`, `3V3`, `GND` and daisy-chain OLED -> `BNO085` -> `DRV2605L` -> `MAX17048` with the STEMMA QT cables (`1528-4399-ND`, `1528-4210-ND`).
   - Confirm OLED prints `motion: yes` and HearAura on iPhone/Android connects over BLE.
2. **Audio Array Wiring (`PINOUTS.md` Section 3):**
   - Solder 2x mics (Slim/Studio) onto `D0 (BCLK)`, `D1 (LRCLK)`, `D2 (DOUT)` with Front-Left `SEL -> GND` and Front-Right `SEL -> 3V3`.
   - On **Higher-End Pro 360**, add Rear-Left (`SEL -> GND`) and Rear-Right (`SEL -> 3V3`) sharing `D0`/`D1` with `DOUT -> D10 (GPIO9)`. Confirm `ears: 4` on OLED status screen.
3. **Touch, Haptics & Safe Power Tree (`PINOUTS.md` Sections 4-5):**
   - Wire `AT42QT1010` (`1528-1782-ND`) `OUT -> D8 (GPIO7)` and attach a `15 x 5 mm` copper-tape pad to the outer right temple.
   - Solder the `10 mm` coin motor (`1528-1177-ND`) to `DRV2605L` `+`/`-`.
   - Plug the `400 mAh` protected LiPo (`1528-2731-ND`) into `MAX17048` Port 1; wire `1528-261-ND` from Port 2 through the `EG1218` slide switch (`EG1903-ND`) on the red `+` wire to XIAO `BAT+`/`BAT-` back pads (verify polarity with a multimeter first).
4. **Optics Alignment & Balance (`PINOUTS.md` Section 6):**
   - Mount the `400 mAh` LiPo + `MAX17048` on the **left temple** to counterbalance the XIAO + optical tube on the **right temple**.
   - Set OLED-to-lens path length to `48.8 mm` (`+/- 3 mm` focus slider) for relaxed `2.0 m` virtual focus, line the tube matte black, place the green gel flat on the OLED, and enable horizontal display flip in firmware.

---

## 4. DigiKey Fast Add CSVs (`https://www.digikey.com/ordering/fastadd`)

### Tier 1: Slim Daily (`~$83.51`)
```csv
1,1597-113991114-ND
1,1528-4440-ND
1,1528-4754-ND
2,1528-1908-ND
1,1528-1782-ND
1,1528-2731-ND
1,1528-261-ND
1,EG1903-ND
2,1528-4399-ND
1,1528-4210-ND
1,1528-4209-ND
1,1528-2692-ND
```

### Tier 2: Studio Balanced (`~$120.75`)
```csv
1,1597-113991115-ND
1,1528-5297-ND
1,1528-4754-ND
2,1528-6049-ND
1,1528-1782-ND
1,1528-1346-ND
1,1528-1177-ND
1,1528-2731-ND
1,1528-5580-ND
1,1528-261-ND
1,1528-1862-ND
1,EG1903-ND
2,1528-4399-ND
1,1528-4210-ND
1,1528-4209-ND
1,1528-2692-ND
```

### Tier 3: Higher-End Pro 360 (`~$138.65`)
```csv
1,1597-113991115-ND
1,1528-5297-ND
1,1528-4754-ND
4,1528-6049-ND
1,1528-1782-ND
1,1528-1346-ND
1,1528-1177-ND
1,1528-2731-ND
1,1528-5580-ND
1,1528-261-ND
1,1528-1862-ND
1,EG1903-ND
2,1528-4399-ND
1,1528-4210-ND
1,1528-4209-ND
1,1528-2692-ND
```
*(Optional: add `1,1528-1220-ND` (`$17.50`) if you also want the plug-and-play `0.96"` `128x64` SSD1306 display alongside the `1.12"` `128x128` SH1107.)*

---

## 5. Multi-Color RGB OLED XR Glasses Variant (`recipes/multi-color-xr-rgb/recipe.json`)

For per-speaker color-coded spatial captions (`#70B5FF`, `#4ADE80`, `#FBBF24`, `#C084FC`) and color-coded alert banners with true `#000000` transparent black background (zero IPS LCD backlight glow):

| Color OLED Variant | DigiKey Part # | Resolution | Driver | Price | Fit |
|---|---|---|---|---:|---|
| **1.27" Full-Color RGB OLED** *(Recommended)* | `1528-1198-ND` | `128 x 96` | `SSD1351` (SPI) | `$29.95` | Best balance of 4 to 5 colored caption lines & eyewear tube size |
| **0.96" Compact RGB OLED** | `1528-684-ND` | `96 x 64` | `SSD1331` (SPI) | `$29.95` | Slimmest multi-color optical housing |
| **1.50" Large Square RGB OLED** | `1528-1431-ND` | `128 x 128` | `SSD1351` (SPI) | `$39.95` | Largest multi-speaker spatial card canvas |

### Multi-Color RGB OLED DigiKey Fast Add CSV (`$127.54` live DigiKey total w/ standard XIAO ESP32S3, or `~$137.43` w/ XIAO Sense)
*(Saved DigiKey List: https://www.digikey.com/en/mylists/list/674ZDVLP1D. Adds `1528-4886-ND` AW9523 I2C GPIO expander for clean `OLED_RST` + temple touch while keeping `D6/D7` UART0 free; uses stereo `2x 1528-6049-ND` ICS-43434 mics since `D8/D9/D10` drive 20 MHz SPI. See [`PINOUTS.md`](PINOUTS.md#7-multi-color-rgb-oled-variant-spi-ssd1351--ssd1331-pinout).)*

```csv
1,1597-113991114-ND
1,1528-1198-ND
1,1528-4754-ND
2,1528-6049-ND
1,1528-4886-ND
1,1528-1782-ND
1,1528-1346-ND
1,1528-1177-ND
1,1528-2731-ND
1,1528-5580-ND
1,1528-261-ND
1,1528-1862-ND
2,1528-4399-ND
2,1528-4210-ND
1,1528-4209-ND
1,1528-2692-ND
```
*(Swap Line 1 to `1,1597-113991115-ND` if you want the XIAO ESP32S3 Sense camera; swap Line 2 to `1,1528-684-ND` for compact `0.96"` or `1,1528-1431-ND` for `1.5"`.)*

---

## 6. Wheelchair Multimodal Assistive & Neuro XR Glasses (`recipes/assistive-neuro-xr-wheelchair/recipe.json`)

The penultimate assistive communication XR build for wheelchair users who benefit from **multiple independent, fatigue-resistant communication channels** in one modular glasses + collar/headrest pod system.

### 7 Built-In Communication & Intent Modalities

| Modality | DigiKey Hardware | Best When |
|---|---|---|
| **1. Head Aim, Dwell & Micro-Nods** | `BNO085` 9-DOF IMU (`1528-4754-ND`) | Hands-free cursor selection and subtle yes/no confirmation |
| **2. Contactless Left/Right Blink & Wink** | `2x VCNL4040` IR Prox + Lux (`1528-4161-ND`) | Zero-gel, zero-electrode rapid wink/blink selection + automatic screen dimming |
| **3. Sip-and-Puff Breath Switch** | `MPRLS` 0-25 PSI Ported Sensor (`1528-2713-ND`) + food-grade `3/32"` silicone straw | Classic wheelchair standard (4 states: soft sip, hard sip, soft puff, hard puff); works with eyes closed |
| **4. Surface EOG / Alpha-EEG + Lead-Off Safety** | `SparkFun AD8232` (`1568-12650-ND`) + `1568-12970-ND` cable + `2x 1568-12969-ND` Ag/AgCl pads -> `ADS1115` (`1528-1085-ND`) | Deliberate eye-glance EOG & forehead alpha-EEG experiments with instant hardware `LO+/LO-` fail-closed `ABSTAIN` |
| **5. Surface Muscle EMG (Jaw / Brow / Cheek)** | `Seeed Grove EMG` (`1597-1070-ND`) -> `ADS1115` (`1528-1085-ND`) | Sub-120 ms silent selection from subtle micro-contractions |
| **6. Universal `3.5 mm` Wheelchair Ability Switch + Temple Tap** | `Same Sky SJ1-3523N` (`CP1-3523N-ND`) + `AT42QT1010` (`1528-1782-ND`) -> `AW9523` (`1528-4886-ND`) | Direct plug-in for existing Ablenet Jelly Bean, Spec, chin, or headrest switches |
| **7. Whisper Stereo Mics + Local AAC Voice Speaker + Silent Haptics** | `2x ICS-43434` (`1528-6049-ND`) + `MAX98357A` (`1528-1696-ND`, MPN `3006`) + `8 Ohm 1W` Speaker (`1528-4227-ND`) + `DRV2605L` (`1528-1346-ND`) + Coin Motor (`1528-1177-ND`) | Captures faint speech and room speaker DOA, speaks chosen AAC phrases aloud locally, and confirms selections privately behind the ear |

> **Mandatory Safety Rules:**
> - **Battery-Only Isolated Operation:** Never connect USB-C or any wall/wheelchair charger while EOG/EEG/EMG electrodes touch skin.
> - **Non-Medical & `0 PL/SIL`:** Open assistive research/communication hardware only. Any robotics intent integration carries `0 PL/SIL` and must stay behind deterministic gating and a hardwired **ISO 13850 E-stop**.
> - **8-Channel Around-Ear EEG Upgrade (Off-DigiKey):** Pair a battery-powered **PiEEG IronBCI (`TI ADS1299` 8-ch 24-bit 250 Hz BLE, `$420`) + Open-cEEGrid flexible around-ear arrays (`~$100 to $200`)** over OpenGlasses Neuro BLE when stepping up to full Auditory Attention Decoding (AAD).

### Wheelchair Multimodal Assistive XR DigiKey Fast Add CSV (`$292.00` live DigiKey total, 27 lines / 37 units)

*(Saved DigiKey List: https://www.digikey.com/en/mylists/list/2D7LPA61MF. See [`PINOUTS.md`](PINOUTS.md#8-wheelchair-multimodal-assistive--neuro-xr-variant-assistive-neuro-xr-wheelchair) for the zero-conflict `PCA9548A` 8-channel I2C map, full-duplex I2S wiring, and `AW9523` fail-closed `LO+/LO-` pinout.)*

```csv
1,1597-113991114-ND
1,1528-1198-ND
1,1528-4754-ND
1,1528-5626-ND
1,1528-1085-ND
1,1568-12650-ND
1,1568-12970-ND
2,1568-12969-ND
1,1597-1070-ND
1,1528-2713-ND
2,1528-4161-ND
2,1528-6049-ND
1,1528-1696-ND
1,1528-4227-ND
1,1528-4886-ND
1,CP1-3523N-ND
1,1528-1782-ND
1,1528-1346-ND
1,1528-1177-ND
1,1528-1838-ND
1,1528-5580-ND
1,1528-261-ND
1,1528-1862-ND
6,1528-4399-ND
2,1528-4210-ND
1,1528-4209-ND
2,1528-2692-ND
```
*(Order food-grade `2.5 mm` / `3/32"` ID silicone tubing separately for the MPRLS sip-and-puff straw, plus your preferred optics kit. Swap Line 2 to `1,1528-684-ND` `0.96"` RGB OLED or `1,1528-1431-ND` `1.5"` RGB OLED if `1528-1198-ND` sells out.)*


