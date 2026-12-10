# Workplace, Industrial & Helmet XR + Robot Companion BOMs (DigiKey Edition)

Five modular, home-buildable workplace and helmet-mounted XR visor BOMs built on the **same HearAura OpenGlasses core** (`XIAO ESP32-S3` + `BNO085` + `PCA9548A` + `AW9523` + `1.27"` RGB OLED + `2x ICS-43434` high-SPL mics + `DRV2605L` haptics + rear-brim `1200 mAh` protected LiPo) and engineered to pair directly with **Graft Robotics** (`robot-gate` `:8785`, signed `ROBOT.md`, `0 PL/SIL`) across construction, CNC machine shops, firefighting R&D demos, warehouse AMR fleets, and off-grid field/agricultural robotics.

Every single sensor uses a verified **DigiKey** part number over solder-minimal **STEMMA QT / Qwiic** I2C or shared hardware **SPI**.

> **MANDATORY PPE, INDUSTRIAL & LIFE-SAFETY BOUNDARIES:**
> 1. **Never Drill or Modify Certified PPE:** Mount every hard-hat, bump-cap, safety-eyewear, and helmet visor exclusively via non-invasive external brim clips, accessory slots, or breakaway Velcro straps. Never drill, heat, or apply solvents to ANSI Z89.1 / EN 397 hard hats, ANSI Z87.1 safety glasses, or SCBA helmets.
> 2. **Non-NFPA / Non-Intrinsically-Safe R&D Hardware:** The Firefighter / Rescue Thermal Visor (`workplace-firefighter-thermal-visor`) is strictly a **robotics training and R&D demonstrator**. Standard LiPo cells, 3D-printed housings, and hobby CO2/VOC/thermal sensors are **NOT** NFPA 1971, NFPA 1982, NIOSH SCBA, UL 913, or ATEX certified and must **NEVER** enter live fires, IDLH smoke, or explosive atmospheres.
> 3. **Zero Safety-Integrity Credit (`0 PL/SIL`):** All HUD overlays, thermal/gas indicators, UWB/ToF proximity alerts, LoRa links, and impact-triggered `software_hold` broadcasts provide **`0 PL/SIL`**. They never replace certified gas detectors, TICs, PASS alarms, machine door interlocks, safety light curtains, forklift lidar scanners, or immediately reachable hardwired **ISO 13850 E-stops**.

---

## 1. Choose Your Workplace & Robot-Companion Variant

| Variant | Recipe ID | Live DigiKey Subtotal & List | Paired Robots (Graft Robotics Presets) | Wild Signature Capabilities |
|---|---|---|---|---|
| **1. Construction Hard-Hat Spotter** | [`workplace-construction-hardhat`](../recipes/workplace-construction-hardhat/recipe.json) | **`$230.24`** ([DigiKey List](https://www.digikey.com/en/mylists/list/RDEDDX5PBI)) | Site rovers, robotic excavators, mobile cobots (`clearpath-husky`, `boston-spot`) | `4 m` laser ToF landmark dropping, `+/-200g` hard-hat impact/fall `software_hold`, diesel `NOx/VOC` air cue, `120k lux` sun auto-brightness, `915 MHz` LoRa site link, earmuff-piercing haptics |
| **2. CNC & Cobot Tending-Cell HUD** | [`workplace-cnc-machinery-cobot`](../recipes/workplace-cnc-machinery-cobot/recipe.json) | **`$224.29`** ([DigiKey List](https://www.digikey.com/en/mylists/list/K4GVNIOTC6)) | CNC tending arms (`cnc-haas-vf2`, `cnc-tormach-1100mx`, `cnc-fanuc-robodrill`, `ur5e`, `ur10e`, `fanuc-crx10`) | Live `8x8` IR thermal spindle/billet hotspot readout (upgradeable to `32x24` `MLX90640`), coolant-mist/VOC index, signed `ROBOT.md` tier + swept-path HUD, glove-friendly `3.5 mm` pendant switch |
| **3. Firefighter / Rescue Thermal Visor (Demo)** | [`workplace-firefighter-thermal-visor`](../recipes/workplace-firefighter-thermal-visor/recipe.json) | **`$335.24`** ([DigiKey List](https://www.digikey.com/en/mylists/list/6VY6EIXNKT)) | Scout quadrupeds & rescue UGVs (`unitree-go2`, `boston-spot`, `clearpath-husky`) | **Live `32x24` `MLX90640` false-color thermal heatmap overlay** on RGB OLED, photoacoustic `CO2`, VOC + barometric floor-altitude delta, `+/-200g` man-down LoRa beacon |
| **4. Warehouse / AMR Fleet Visor** | [`workplace-warehouse-fleet-uwb`](../recipes/workplace-warehouse-fleet-uwb/recipe.json) | **`$223.03`** ([DigiKey List](https://www.digikey.com/en/mylists/list/PM7HKJNK7O)) | Logistics AMRs & bin cobots (`turtlebot4`, `clearpath-husky`, `ur10e`) | `8x8` 64-zone 3D ToF depth matrix, **Qorvo `DWM3000` UWB sub-10 cm AMR/forklift bearing**, hands-free QR/bin camera (`XIAO Sense`), spoken audio pick confirmations, 8-hr `1200 mAh` shift LiPo |
| **5. Off-Grid Field / Ag Commander Helmet** | [`workplace-field-ag-lora-gnss`](../recipes/workplace-field-ag-lora-gnss/recipe.json) | **`$228.24`** ([DigiKey List](https://www.digikey.com/en/mylists/list/21PE1MMMR0)) | Field tractors, orchard rovers & inspection drones (`ag-isobus-tractor`, `ag-orchard-rover`, `ag-greenhouse-gantry`) | **GNSS GPS geofence HUD**, multi-km `915 MHz` LoRa link (zero cell needed), `4 m` laser geo-waypoint tagger (`BNO085 + GPS + ToF`), spray-drift weather/baro, `120k lux` daylight contrast |
| **6. Combined Expansion Pack (All 13 Swap-In Sensors)** | All 5 demos on 1 core | **`$425.00`** ([DigiKey List](https://www.digikey.com/en/mylists/list/6IO3BOA8PP)) | All presets above | One of every specialty sensor (`MLX90640`, `AMG8833`, `VL53L1X`, `VL53L5CX`, `ADXL375`, `SCD41`, `BME688`, `SGP41`, `VEML7700`, `RFM95W`, `PA1010D`, `SAM-M10Q`, `DWM3000EVB`) to hot-swap onto a single helmet core |

*(All five share the exact same `$137.29` industrial helmet core: `XIAO ESP32-S3`, `1.27"` RGB OLED, `BNO085`, `PCA9548A`, `AW9523`, `2x ICS-43434`, `DRV2605L` + coin motor, `1200 mAh` protected LiPo, `MAX17048`, JST-PH pigtail + switch breakout, STEMMA QT cables, and silicone ribbon. Order your preferred optics kit separately; for blazing outdoor sun on Builds 1 and 5, you can swap Line 2 `1528-1198-ND` `$29.95` to `1528-5297-ND` `1.12"` monochrome OLED `$17.50` + Lee `#124` green gel for higher daylight contrast.)*

---

## 2. Variant 1: Construction Hard-Hat Spatial Spotter (`~$230.24`)

### How It Showcases Human + Robot Teamwork
- **Laser-Point Spatial Keep-Outs:** Look at a fresh trench edge, scaffold leg, or rebar stack and tap your glove switch -> `BNO085` heading + `VL53L1X` `4 m` laser range (`1528-3967-ND`) drops a live coordinate landmark into the Graft Robotics cell map (`0 PL/SIL`) so site rovers and mobile cobots see new dynamic zones immediately.
- **Noisy Job-Site Hazard Captions & Haptics:** Dual `120 dB SPL` `ICS-43434` mics ignore clipping near concrete saws while directional arrows + mastoid haptics cut through hearing protection (`CRANE SWING LEFT`, `ROVER 4 m BEHIND`).
- **Impact / Fall `software_hold` Broadcast:** If `ADXL375` (`+/-200g`, `1528-5374-ND`) registers a hard-hat strike or high-g fall, the helmet immediately broadcasts a `915 MHz` LoRa (`RFM95W`, `1528-1667-ND`) alert and triggers local `software_hold` (`0 PL/SIL`) on paired site robots.

### DigiKey Fast Add CSV (`workplace-construction-hardhat`)
```csv
1,1597-113991114-ND
1,1528-1198-ND
1,1528-4754-ND
1,1528-5626-ND
1,1528-4886-ND
1,1528-3967-ND
1,1528-5374-ND
1,1528-6455-ND
1,1528-2891-ND
1,1528-1667-ND
2,1528-6049-ND
1,CP1-3523N-ND
1,1528-1346-ND
1,1528-1177-ND
1,1528-1838-ND
1,1528-5580-ND
1,1528-261-ND
1,1528-1862-ND
5,1528-4399-ND
2,1528-4210-ND
1,1528-4209-ND
2,1528-2692-ND
```

---

## 3. Variant 2: CNC Machine Shop & Cobot Tending-Cell HUD (`~$224.29`)

### How It Showcases Human + Robot Teamwork
- **Glanceable Graft Robotics Cell State:** Walk up to a `Haas VF-2`, `Tormach 1100MX`, or `FANUC Robodrill` cobot tending cell wearing ANSI Z87.1 safety glasses. The clip-on HUD floats the signed `ROBOT.md` trust tier (`L0_OBSERVE` / `L1_ATOMIC` / `L3_FROZEN`), live swept-path approval status, and fixture tray slot count right in your upper-right field of view.
- **Instant Thermal Spindle & Hot-Billet Check:** `AMG8833` `8x8` IR thermal array (`1528-2409-ND`, `$44.95`; swap to `MLX90640` `1528-4407-ND` `$74.95` for `32x24` up to `+300 C`) flags hot 6061 aluminum chips, warm hydraulic manifolds, or overheating cobot servos before your gloved hand or gripper touches them.
- **Glove-On Confirmation & Coolant-Mist Monitoring:** Plug a belt or foot industrial switch into `CP1-3523N-ND` to confirm bounded `L1_ATOMIC` cycle previews without pulling off cut-resistant gloves, while `BME688` (`1528-5046-ND`) tracks enclosure VOC/coolant mist.

### DigiKey Fast Add CSV (`workplace-cnc-machinery-cobot`)
```csv
1,1597-113991114-ND
1,1528-1198-ND
1,1528-4754-ND
1,1528-5626-ND
1,1528-4886-ND
1,1528-2409-ND
1,1528-5046-ND
1,1528-3967-ND
2,1528-6049-ND
1,CP1-3523N-ND
1,1528-1782-ND
1,1528-1346-ND
1,1528-1177-ND
1,1528-1838-ND
1,1528-5580-ND
1,1528-261-ND
1,1528-1862-ND
5,1528-4399-ND
2,1528-4210-ND
1,1528-4209-ND
2,1528-2692-ND
```
*(Swap Line 6 `1528-2409-ND` to `1528-4407-ND` for `32x24` `MLX90640` thermal resolution up to `+300 C`.)*

---

## 4. Variant 3: Firefighter / Search-and-Rescue Thermal Vision & Hazmat Visor (R&D Demo, `~$335.24`)

> **NON-NFPA TRAINING & ROBOTICS SHOWCASE ONLY:** Never wear standard LiPo cells or hobby sensors into live structural fires, IDLH smoke, or explosive atmospheres. Designed strictly for lab, stage, trade-show, and cold-smoke robotics demonstrations.

### How It Showcases Human + Robot Teamwork
- **True False-Color Thermal HUD Overlay:** `MLX90640` (`1528-4407-ND`, `32x24` 55-deg Far-IR camera) renders a live Ironbow/thermal heatmap directly onto the `1.27"` self-emissive RGB OLED (`1528-1198-ND`) so cold pixels remain transparent black (`#000000`) while hot surfaces glow bright amber/white over real-world vision!
- **Quadruped / UGV Scout Pairing over `915 MHz` LoRa:** Pair the visor with a `Unitree Go2`, `Boston Dynamics Spot`, or tracked rescue UGV (`RFM95W`, `1528-1667-ND`). Send the robot ahead down a simulated hallway; receive its live thermal hotspots and camera cues in your visor while your visor streams `SCD41` true photoacoustic `CO2` (`1528-5190-ND`), `BME688` barometric floor-altitude (`1528-5046-ND`), `BNO085` dead-reckoning heading, and `ADXL375` man-down impact telemetry back to incident command.

### DigiKey Fast Add CSV (`workplace-firefighter-thermal-visor`)
```csv
1,1597-113991114-ND
1,1528-1198-ND
1,1528-4754-ND
1,1528-5626-ND
1,1528-4886-ND
1,1528-4407-ND
1,1528-5190-ND
1,1528-5046-ND
1,1528-5374-ND
1,1528-1667-ND
2,1528-6049-ND
1,CP1-3523N-ND
1,1528-1346-ND
1,1528-1177-ND
1,1528-1838-ND
1,1528-5580-ND
1,1528-261-ND
1,1528-1862-ND
5,1528-4399-ND
2,1528-4210-ND
1,1528-4209-ND
2,1528-2692-ND
```

---

## 5. Variant 4: Warehouse / Logistics & Multi-AMR Fleet Coordinator Visor (`$223.03` Live DigiKey Total)

### How It Showcases Human + Robot Teamwork
- **Sub-10 cm UWB Fleet Awareness:** `Qorvo DWM3000EVB` (`2312-DWM3000EVB-ND`) ranges peer-to-peer against warehouse AMRs (`TurtleBot 4`, `Clearpath Husky`) and forklifts so color-coded HUD vectors warn `AMR-04: 3.1 m LEFT` before a robot rounds a blind aisle corner (`0 PL/SIL` visual awareness alongside hardware lidar safety scanners).
- **Hands-Free Vision Pick + `8x8` 3D ToF Depth:** `XIAO ESP32-S3 Sense` (`1597-113991115-ND`) reads bin QR codes and Graft Robotics cell tokens hands-free while SparkFun `VL53L5CX` (`1568-18642-ND`, 64-zone 3D depth) measures tote fill level and obstacle clearance.
- **Spoken Pick Confirmations & All-Shift Battery:** `MAX98357A` (`1528-1696-ND`) + mini speaker speaks short confirmations locally while the rear headband `1200 mAh` LiPo (`1528-1838-ND`) runs an entire shift.

### DigiKey Fast Add CSV (`workplace-warehouse-fleet-uwb`)
```csv
1,1597-113991115-ND
1,1528-1198-ND
1,1528-4754-ND
1,1528-5626-ND
1,1528-4886-ND
1,1568-18642-ND
1,2312-DWM3000EVB-ND
2,1528-6049-ND
1,1528-1696-ND
1,1528-4227-ND
1,1528-1782-ND
1,1528-1346-ND
1,1528-1177-ND
1,1528-1838-ND
1,1528-5580-ND
1,1528-261-ND
1,1528-1862-ND
5,1528-4399-ND
2,1528-4210-ND
1,1528-4209-ND
2,1528-2692-ND
```
*(Note: `1597-113991115-ND` XIAO Sense and `1528-4227-ND` speaker showed DigiKey backorders on 2026-12-10; swap Line 1 to `1597-113991114-ND` if you pair a phone camera for QR scanning, and swap Line 10 to any in-stock `4-8 Ohm 1-3W` mini speaker such as Adafruit MPN `3923`.)*

---

## 6. Variant 5: Off-Grid Field, Agriculture & Rover/Drone Commander Helmet (`~$228.24`)

### How It Showcases Human + Robot Teamwork
- **Zero-Cell Multi-Kilometer Robot Telemetry:** Walk a remote orchard, solar farm, forestry block, or utility corridor. `PA1010D` GNSS (`1528-4415-ND`, or upgrade to `SAM-M10Q` `1568-21834-ND` for `+$21.55`) displays exact geofence distance and bearing to autonomous tractors (`ag-isobus-tractor`), orchard rovers (`ag-orchard-rover`), or inspection drones over `915 MHz` LoRa (`RFM95W`, `1528-1667-ND`).
- **Look-and-Laser Waypoint Tagging:** Spot a broken irrigation dripper, downed fence, or weed patch -> look at it and press your glove switch. `PA1010D` lat/lon + `BNO085` compass heading + `VL53L1X` `4 m` laser range (`1528-3967-ND`) drops an exact GPS target for the field rover to inspect.
- **Daylight Auto-Contrast & Spray-Drift Weather:** `VEML7700` (`1528-2891-ND`, `0 to 120,000 lux`) cranks OLED contrast under midday sun while `BME688` (`1528-5046-ND`) displays live temperature, relative humidity, and barometric trend.

### DigiKey Fast Add CSV (`workplace-field-ag-lora-gnss`)
```csv
1,1597-113991114-ND
1,1528-1198-ND
1,1528-4754-ND
1,1528-5626-ND
1,1528-4886-ND
1,1528-4415-ND
1,1528-1667-ND
1,1528-3967-ND
1,1528-5046-ND
1,1528-2891-ND
2,1528-6049-ND
1,CP1-3523N-ND
1,1528-1346-ND
1,1528-1177-ND
1,1528-1838-ND
1,1528-5580-ND
1,1528-261-ND
1,1528-1862-ND
5,1528-4399-ND
2,1528-4210-ND
1,1528-4209-ND
2,1528-2692-ND
```
*(Swap Line 6 to `1,1568-21834-ND` for the `u-blox SAM-M10Q` quad-constellation GNSS upgrade, and optionally add `1,1528-4407-ND` `MLX90640` thermal camera for solar-panel hotspot or livestock inspection.)*

---

## 7. Combined Workplace Sensor Expansion Pack (`$425.00` Live DigiKey Total, 13 Lines)

Saved DigiKey List: https://www.digikey.com/en/mylists/list/6IO3BOA8PP . Build ONE shared helmet/visor core (`$137.29`) and order this single 13-sensor cartridge pack to swap across all 5 workplace demonstrations:

```csv
1,1528-4407-ND
1,1528-2409-ND
1,1528-3967-ND
1,1568-18642-ND
1,1528-5374-ND
1,1528-5190-ND
1,1528-5046-ND
1,1528-6455-ND
1,1528-2891-ND
1,1528-1667-ND
1,1528-4415-ND
1,1568-21834-ND
1,2312-DWM3000EVB-ND
```

