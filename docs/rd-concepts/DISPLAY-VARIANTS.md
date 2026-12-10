# Display variants (R&D concepts)

> **R&D Concepts, not tested, not for building.** These are design notes for
> the concept recipes listed in [`../RD-CONCEPTS.md`](../RD-CONCEPTS.md).
> Nobody has built any of them. The published firmware does not drive most
> of the parts named here. Prices and part numbers were copied from shop
> pages and may be out of date. Nothing here is safety equipment or a
> medical device.

Three single-color (green `#5CFF9D`) concepts and one color-screen concept for the HearAura open glasses link (`BLE GATT 8E7F1A50-0871-4A2C-9D4B-6A1B5C0E0001`). The parts are DigiKey part numbers, mostly joined with STEMMA QT / Qwiic I2C cables.

See [`PINOUTS.md`](PINOUTS.md) for the planned XIAO ESP32-S3 pin use, I2C address map, microphone straps, battery wiring and optical focus sums.

---

## 1. The three single-color concepts

| Concept | Recipe ID | DigiKey Electronics | Optics Add-On | Planned parts | Meant for |
|---|---|---:|---:|---|---|
| **Tier 1: Slim Daily** | [`single-color-xr-slim`](../../recipes/single-color-xr-slim/recipe.json) | `~$83.51` | `~$35` | `0.91"` `128x32` OLED, camera-free XIAO ESP32-S3, BNO085, 2x SPH0645 stereo DOA, temple capacitive tap, 4 to 5 hr battery | Lightest of the three |
| **Tier 2: Studio Balanced** | [`single-color-xr-studio`](../../recipes/single-color-xr-studio/recipe.json) | `~$120.75` | `~$35` | `1.12"` `128x128` OLED, XIAO Sense camera (face height/distance), BNO085, 2x ICS-43434 (`65 dB` SNR), DRV2605L silent haptics, MAX17048 BLE battery %, temple tap | Developer prototype |
| **Tier 3: Higher-End Pro 360** | [`single-color-xr-pro`](../../recipes/single-color-xr-pro/recipe.json) | `~$138.65` | `~$35` DIY / `~$250` Lab / `~$300` Waveguide | Everything in Studio **plus 4x ICS-43434 quad-mic 360-degree rectangle** (meant to tell ahead from behind) + optional dual display (`128x128` SH1107 or plug-and-play `128x64` SSD1306) | R&D bench rig |

---

## 2. Display & Optics Variants

### Display Options (All STEMMA QT / Qwiic, Stocked on DigiKey)
| Variant | DigiKey Part # | Resolution | Controller | Price | Firmware Note |
|---|---|---|---|---:|---|
| **1.12" High-Density Square** *(Recommended for Studio / Pro)* | `1528-5297-ND` | `128 x 128` | `SH1107` (`0x3D`) | `$17.50` | 4 to 6 caption lines; swap U8g2 constructor in `main.cpp` to `U8G2_SH1107_128X128_F_HW_I2C` |
| **0.96" Widescreen Drop-In** *(Matches the stock firmware screen)* | `1528-1220-ND` | `128 x 64` | `SSD1306` (`0x3D`) | `$17.50` | Plug-and-play with stock `U8G2_SSD1306_128X64_NONAME_F_HW_I2C` |
| **0.91" Ultra-Slim Brow-Bar** *(Recommended for Slim)* | `1528-4440-ND` | `128 x 32` | `SSD1306` (`0x3C`) | `$12.50` | Minimal height; use `U8G2_SSD1306_128X32_UNIVISION_F_HW_I2C` |
| **0.66" Micro Corner Pod** *(Smallest possible)* | `1568-LCD-22495` | `64 x 48` | `SSD1306` (`0x3D`) | `$14.85` | Ultra-compact glance HUD; use `U8G2_SSD1306_64X48_ER_F_HW_I2C` |

**Monochrome `#5CFF9D` Green Optics Trick:** Place a thin **520 to 535 nm green optical gel** (Lee `#124 Dark Green` or `#139 Primary Green`, `~$5`) directly onto the white OLED glass. Narrow-band green should reduce color fringing through a single inexpensive BK7 glass lens. Not tried.

### Optics Options (Order Separately from DigiKey)
1. **Home AR Combiner (`~$35`, recommended starting point):**
   - `30 x 30 mm`, `1.0 mm` thick **50R/50T Plate Beam Splitter with rear AR coating** (`~$17`, meant to reduce double text)
   - `25 x 20 mm`, `1.0 mm` thick **Enhanced-Aluminum First-Surface Mirror** (`~$8`)
   - `20 mm` dia, `f = 45 to 50 mm` **Plano-Convex BK7 Glass Lens** (`~$6`)
   - **Lee `#124` / `#139` Green Optical Gel Swatch** (`~$5`)
2. **Lab-Grade Glass Upgrade (`~$250`, Edmund Optics):**
   - Edmund Optics `25 mm` 50R/50T VIS AR-coated plate beamsplitter + Stock `#65-553` `25 mm` FL MgF2-coated achromatic doublet (`~$135`).
3. **Waveguide idea (`~$300`, not sourced or tested):**
   - **JBD 0.13" Monochrome Green MicroLED + Diffractive Waveguide Dev Engine** (`640x480` over SPI). No firmware exists for it.

---

## 3. Planned assembly order (never tried)

1. **Bench bring-up (no soldering):**
   - Flash `firmware/` onto your XIAO ESP32-S3 (`pio run -t upload` or via https://hearaura.app/build-glasses/).
   - Connect `1528-4209-ND` to XIAO `D4 (SDA)`, `D5 (SCL)`, `3V3`, `GND` and daisy-chain OLED -> `BNO085` -> `DRV2605L` -> `MAX17048` with the STEMMA QT cables (`1528-4399-ND`, `1528-4210-ND`).
   - The stock firmware should print `motion: yes`; the extra parts (haptics, fuel gauge, touch) need firmware that does not exist yet.
2. **Audio Array Wiring (`PINOUTS.md` Section 3):**
   - Solder 2x mics (Slim/Studio) onto `D0 (BCLK)`, `D1 (LRCLK)`, `D2 (DOUT)` with Front-Left `SEL -> GND` and Front-Right `SEL -> 3V3`.
   - On **Higher-End Pro 360**, add Rear-Left (`SEL -> GND`) and Rear-Right (`SEL -> 3V3`) sharing `D0`/`D1` with `DOUT -> D10 (GPIO9)`. Confirm `ears: 4` on OLED status screen.
3. **Touch, haptics and battery wiring (`PINOUTS.md` Sections 4-5):**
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

For per-speaker color-coded spatial captions (`#70B5FF`, `#4ADE80`, `#FBBF24`, `#C084FC`) and color-coded alert banners with true `#000000` transparent black background (no LCD backlight glow):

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
