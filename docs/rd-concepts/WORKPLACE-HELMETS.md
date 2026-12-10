# Workplace and helmet displays (R&D concepts)

> **R&D Concepts, not tested, not for building.** These are research
> sketches for the concept recipes listed in [`../RD-CONCEPTS.md`](../RD-CONCEPTS.md).
> Nobody has built any of them, and the published firmware does not drive
> these sensors or radios.
>
> - **Not protective equipment, not a detector, not a warning system.**
>   None of these sketches is a gas detector, fall detector, thermal imaging
>   camera, PASS device, proximity alarm or collision warning. Never rely on
>   one to keep anyone from harm.
> - **Never modify certified PPE.** Never drill, heat, glue or apply solvents
>   to a hard hat, safety eyewear or a helmet. Clip-on mounting only.
> - **The firefighter sketch is a classroom demo.** Never take it into fire,
>   smoke, hazardous air or an explosive atmosphere.
> - **Robot links are display only.** robot-gate is a software check with
>   no PL or SIL credit. It never replaces door interlocks, light curtains,
>   scanners on forklifts or mobile robots, or a hardwired emergency stop
>   within reach.

The five sketches share one core: `XIAO ESP32-S3`, `BNO085`, `PCA9548A`,
`AW9523`, a `1.27"` RGB OLED, `2x ICS-43434` microphones, `DRV2605L`
haptics and a `1200 mAh` protected LiPo. Prices are DigiKey list prices
copied on 2026-12-10 and may have changed.

---

## 1. The five sketches

| Sketch | Recipe ID | DigiKey list price & list | Robots it would show status for | Planned sensors |
|---|---|---|---|---|
| **1. Hard-hat clip-on display** | [`workplace-construction-hardhat`](../../recipes/workplace-construction-hardhat/recipe.json) | `$230.24` ([DigiKey List](https://www.digikey.com/en/mylists/list/RDEDDX5PBI)) | Site rovers, mobile robots | `VL53L1X` laser distance, `ADXL375` accelerometer, `SGP41` air sensor, `VEML7700` light, `RFM95W` 915 MHz LoRa |
| **2. Machine-shop clip-on display** | [`workplace-cnc-machinery-cobot`](../../recipes/workplace-cnc-machinery-cobot/recipe.json) | `$224.29` ([DigiKey List](https://www.digikey.com/en/mylists/list/K4GVNIOTC6)) | Robot arms tending a machine | `AMG8833` 8x8 thermal (or `MLX90640` 32x24), `BME688` air sensor, `VL53L1X` distance, 3.5 mm switch jack |
| **3. Thermal camera visor, classroom demo** | [`workplace-firefighter-thermal-visor`](../../recipes/workplace-firefighter-thermal-visor/recipe.json) | `$335.24` ([DigiKey List](https://www.digikey.com/en/mylists/list/6VY6EIXNKT)) | Legged or tracked robots in a lab demo | `MLX90640` 32x24 thermal, `SCD41` CO2, `BME688`, `ADXL375`, `RFM95W` LoRa |
| **4. Warehouse visor with UWB ranging** | [`workplace-warehouse-fleet-uwb`](../../recipes/workplace-warehouse-fleet-uwb/recipe.json) | `$223.03` ([DigiKey List](https://www.digikey.com/en/mylists/list/PM7HKJNK7O)) | Mobile robots on a warehouse floor | `VL53L5CX` 8x8 depth, `DWM3000EVB` UWB, XIAO Sense camera, `MAX98357A` speaker |
| **5. Field helmet with GPS and LoRa** | [`workplace-field-ag-lora-gnss`](../../recipes/workplace-field-ag-lora-gnss/recipe.json) | `$228.24` ([DigiKey List](https://www.digikey.com/en/mylists/list/21PE1MMMR0)) | Field rovers and tractors | `PA1010D` GPS (or `SAM-M10Q`), `RFM95W` LoRa, `VL53L1X` distance, `BME688`, `VEML7700` |
| **All thirteen sensors** | (none) | `$425.00` ([DigiKey List](https://www.digikey.com/en/mylists/list/6IO3BOA8PP)) | Any of the above | One of each sensor above, for bench experiments |

*(All five would share the same `$137.29` industrial helmet core: `XIAO ESP32-S3`, `1.27"` RGB OLED, `BNO085`, `PCA9548A`, `AW9523`, `2x ICS-43434`, `DRV2605L` + coin motor, `1200 mAh` protected LiPo, `MAX17048`, JST-PH pigtail + switch breakout, STEMMA QT cables, and silicone ribbon. Order your preferred optics kit separately; for bright outdoor sun on sketches 1 and 5, you can swap Line 2 `1528-1198-ND` `$29.95` to `1528-5297-ND` `1.12"` monochrome OLED `$17.50` + Lee `#124` green gel which may read better in daylight.)*

---

## 2. Hard-hat clip-on display (`~$230.24`)

### The idea
- Show a job-site robot's status (from its own gate) in a corner of view, as text.
- Look at a spot and press a glove switch to send its heading and laser distance as a map note to the robot planner. The robot planner decides what to do with it; the helmet never commands motion.
- The air, light and acceleration sensors are there to log raw readings for research. They are hobby parts and are not detectors.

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

## 3. Machine-shop clip-on display (`~$224.29`)

### The idea
- Show a robot cell's gate tier and whether a planned move was approved, as text, for someone walking up to the cell.
- Show a low-resolution thermal picture and an air-sensor number as raw readings for research, not as measurements to act on.
- A switch jack for a belt or foot switch, to answer a prompt without taking gloves off. Approval still happens in the gate; the switch only sends an answer.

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

## 4. Thermal camera visor, classroom demo ( `~$335.24`)

### The idea
- Draw a `32x24` thermal picture from an `MLX90640` on the color OLED, so hot things show bright and cold things stay black.
- Show readings sent over LoRa from a robot in a classroom or lab demo.
- For a classroom or lab only. Not for fire, smoke or hazardous air.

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

## 5. Warehouse visor with UWB ranging (`$223.03`)

### The idea
- Show the range and side of a nearby mobile robot from a UWB board, as text, for research into how people and robots share an aisle. It is not a collision warning and never replaces the scanners on the robots or forklifts.
- Read bin QR codes with the camera board, and speak short confirmations through a small speaker.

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

## 6. Field helmet with GPS and LoRa (`~$228.24`)

### The idea
- Show the distance and bearing from GPS to a field robot, sent over LoRa where there is no phone signal.
- Look at a spot and press a glove switch to send a GPS waypoint for a rover to visit. The rover's own planner and stop controls decide what happens.
- Show raw temperature, humidity and pressure, and adjust screen brightness to daylight.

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

## 7. All thirteen sensors in one list (`$425.00`, 13 lines)

Saved DigiKey List: https://www.digikey.com/en/mylists/list/6IO3BOA8PP . One of each sensor named in the five sketches, for bench experiments on one core (`$137.29`):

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

