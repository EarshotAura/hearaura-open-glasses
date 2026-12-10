# HearAura Neuro Pro: High-End 16-Channel R&D DigiKey BOM & Architecture

A standalone, wireless **OpenGlasses Neuro** R&D biosignal platform built around **two synchronized 8-channel TI `ADS1299IPAG` AFEs (16 channels, 24-bit, `500 to 1,000 SPS`)**, dedicated **Seeed XIAO `nRF52840`** BLE acquisition, bilateral **around-ear optical PPG (`2x MAXM86161`)**, **`CEVA BNO086`** 9-axis motion tracking, **`AD5940`** skin impedance / EDA, **experimental dual-wavelength fNIRS (`ADPD4100` + `765 nm` / `850 nm` emitters + `4x SFH 2704`)**, and **binocular `OV9281` global-shutter IR eye tracking** on a Raspberry Pi host.

Keeping **HearAura Neuro** as an independent wireless module lets it pair not only with OpenGlasses frames (`XIAO ESP32-S3`), but also with commercial XR glasses, hearing-assistance devices, and bounded assistive robotics interfaces.

- **Live Saved DigiKey List (`18` lines: `13 CORE` + `5 EVAL-KIT`):** https://www.digikey.com/en/mylists/list/R08CWGIT2X
- **Recipe:** [`recipes/hearaura-neuro-pro/recipe.json`](../recipes/hearaura-neuro-pro/recipe.json)
- **System Interconnect Pinout:** [`docs/PINOUTS.md`](PINOUTS.md#9-hearaura-neuro-pro-standalone-16-ch-ads1299-wireless-pcb-architecture)

---

## 1. Live-Verified 18-Line DigiKey BOM (Checked 2026-12-10)

- **Displayed DigiKey List Subtotal (excl. MOQ-10 Line 6):** `$1,480.51`
  - **Lines 1-13 (`CORE` Sensor/IC/fNIRS/Support):** **`$343.49`** *(or `$448.65` pro-rata if `2x OV9281` are sourced individually outside DigiKey Marketplace; `$869.29` if buying DigiKey's MOQ-10 bulk pack)*
  - **Lines 14-18 (`EVAL-KIT` Bench Dev Boards, Optional):** **`$1,137.02`**

| # | Tag | DigiKey P/N | MPN | Subsystem & Role | Qty | MOQ | Unit | Extended | Live Stock (2026-12-10) |
|---:|---|---|---|---|---:|---:|---:|---:|---|
| 1 | `CORE` | `296-35009-ND` | `ADS1299IPAG` | 2x TI 8-Ch 24-Bit Biopotential AFE (16 ch, 64-TQFP) | 2 | 1 | `$100.35` | `$200.70` | **Backorder** (`0`; ETA `29-Apr-2027`; check Cut Tape `296-34818-1-ND`) |
| 2 | `CORE` | `175-MAXM86161AEFD+TCT-ND` | `MAXM86161AEFD+T` | 2x ADI Around-Ear Optical PPG Sensor (OLGA SMD) | 2 | 1 | `$12.99` | `$25.98` | **In Stock** (`9,902`) |
| 3 | `CORE` | `1888-BNO086CT-ND` | `BNO086` | CEVA 9-Axis IMU IC w/ Embedded Fusion | 1 | 1 | `$15.79` | `$15.79` | **In Stock** (`5,759`) |
| 4 | `CORE` | `505-AD5940BCBZ-RL7CT-ND` | `AD5940BCBZ-RL7` | ADI 16-Bit Bioimpedance / EDA AFE (56-WLCSP) | 1 | 1 | `$15.21` | `$15.21` | **Backorder** (`0`; ETA `21-Jan-2027`) |
| 5 | `CORE` | `505-ADPD4100BCBZR7CT-ND` | `ADPD4100BCBZR7` | ADI Multimodal Optical AFE for fNIRS (WLCSP) | 1 | 1 | `$20.08` | `$20.08` | **In Stock** (`2,032`) |
| 6 | `CORE` | `6223-CM_USB2_08-ND` | `CM_USB2_08` | Camemake OV9281 IR Global-Shutter USB-UVC Camera (Marketplace, NCNR) | 2 | **10** | `$52.58` | `$0.00` in list *(MOQ 10 = `$525.80`)* | **MOQ 10 Not Met** (`1,131` in stock; source Qty 2 individually elsewhere) |
| 7 | `CORE` | `1597-102010448-ND` | `102010448` | Seeed XIAO nRF52840 Dedicated BLE MCU | 1 | 1 | `$10.38` | `$10.38` | **In Stock** (`1,352`) |
| 8 | `CORE` | `1125-1226-ND` | `MTE2077N1-R` | Marktech `765 nm` fNIRS IR Emitter | 2 | 1 | `$3.48` | `$6.96` | **In Stock** (`8,049`) |
| 9 | `CORE` | `1125-MTE8600C2-ND` | `MTE8600C2` | Marktech `850 nm` fNIRS IR Emitter | 2 | 1 | `$6.61` | `$13.22` | **In Stock** (`44`) |
| 10 | `CORE` | `475-SFH2704CT-ND` | `SFH 2704` | ams OSRAM `900 nm` Silicon Photodiode (2SMD) | 4 | 1 | `$0.98` | `$3.92` | **In Stock** (`14,515`) |
| 11 | `CORE` | `1568-12969-ND` | `SEN-12969` | SparkFun Ag/AgCl Biomedical Sensor Pads (10-pk x3 = 30 pads) | 3 | 1 | `$9.95` | `$29.85` | **In Stock** (`1,086`) |
| 12 | `CORE` | `296-TPS7A2050PDBVRCT-ND` | `TPS7A2050PDBVR` | TI `5.0V` 300 mA Ultra-Low-Noise LDO (SOT-23-5) | 2 | 1 | `$0.35` | `$0.70` | **Backorder** (`0`; ETA `27-May-2027`) |
| 13 | `CORE` | `296-TPS7A2033PDBVRCT-ND` | `TPS7A2033PDBVR` | TI `3.3V` 300 mA Ultra-Low-Noise LDO (SOT-23-5) | 2 | 1 | `$0.35` | `$0.70` | **Backorder** (`0`; ETA `13-May-2027`; in-stock alt `LP5907MFX-3.3/NOPB`) |
| 14 | `EVAL-KIT` | `296-34948-ND` | `ADS1299EEGFE-PDK` | TI ADS1299 EEG Front-End Eval Kit *(bench/phantom only)* | 1 | 1 | `$264.01` | `$264.01` | **In Stock** (`211`) |
| 15 | `EVAL-KIT` | `MAXM86161EVSYS#-ND` | `MAXM86161EVSYS#` | ADI MAXM86161 Optical PPG Eval System | 1 | 1 | `$264.66` | `$264.66` | **In Stock** (`65`) |
| 16 | `EVAL-KIT` | `505-EVAL-ADPD4100-ARDZ-ND` | `EVAL-ADPD4100-ARDZ` | ADI ADPD4100 Multimodal Optical AFE Eval Board | 1 | 1 | `$70.54` | `$70.54` | **Backorder** (`0`; short 4-day ETA `14-Dec-2026`) |
| 17 | `EVAL-KIT` | `505-EVAL-AD5940BIOZ-ND` | `EVAL-AD5940BIOZ` | ADI AD5940 Bio-Electric / EDA Eval Shield | 1 | 1 | `$499.46` | `$499.46` | **In Stock** (`75`) |
| 18 | `EVAL-KIT` | `1568-22857-ND` | `22857` | SparkFun Qwiic VR IMU Breakout (`BNO086`) | 1 | 1 | `$38.35` | `$38.35` | **In Stock** (`978`) |

### Specialty Off-DigiKey Components (Order Separately)
- **Flexible around-ear EEG arrays:** OpenBCI `Open-cEEGrid` (`~$100 to $200`)
- **Flat Ag/AgCl electrodes:** OpenBCI
- **Compliant dry electrodes:** BIOPAC
- **Immediate battery-powered wearable reference while custom PCB is in design:** `PiEEG IronBCI` (`8-ch ADS1299 BLE`, `$420`)
- **Binocular OV9281 IR USB cameras (Qty 2):** Source individually (`~$35 to $55/ea`) from Arducam/Camemake direct rather than paying DigiKey Marketplace's MOQ 10 (`$525.80` NCNR).

---

## 2. 16-Channel Biopotential Allocation (`500 to 1,000 SPS`)

| Device & Channels | Assigned Signal | Notes |
|---|---|---|
| `ADS1299 #1` `CH1-CH2` | Left frontal EEG | Reference and bias (`BIASOUT`) electrodes are additional |
| `ADS1299 #1` `CH3-CH4` | Right frontal EEG | Synchronized via shared `CLK` and `START` pin |
| `ADS1299 #1` `CH5-CH6` | Left around-ear EEG | Matches `Open-cEEGrid` left array |
| `ADS1299 #1` `CH7-CH8` | Right around-ear EEG | Matches `Open-cEEGrid` right array |
| `ADS1299 #2` `CH1-CH2` | Horizontal & vertical EOG | Deliberate eye-glance and blink calibration |
| `ADS1299 #2` `CH3-CH4` | Left & right facial EMG | `500 to 1,000 SPS` preserves EMG bandwidth alongside EEG |
| `ADS1299 #2` `CH5-CH6` | Optional occipital EEG | Visual attention / SSVEP experiments |
| `ADS1299 #2` `CH7-CH8` | Experimental / spare differential | Reserved for mastoid reference or neck EMG |

---

## 3. Staged Development Roadmap

1. **Neuro Core:** `2x ADS1299` (EEG, EOG, EMG), `BNO086` IMU, and `XIAO nRF52840` BLE. Everyday non-invasive assistive interface.
2. **Neuro Pro:** Adds binocular `OV9281` IR eye tracking (separate USB/host transport), bilateral `MAXM86161` PPG, and `AD5940` EDA. Multimodal intent estimation.
3. **Neuro Research:** Adds `ADPD4100` + `765 nm`/`850 nm` + `SFH 2704` forehead fNIRS extension and optional occipital EEG channels.

---

## 4. Mandatory Engineering, Power-Tree & Safety Constraints

1. **Sensor-Selection BOM (Not Yet Manufacturing-Ready PCB BOM):** `MAXM86161` (OLGA), `AD5940` (56-WLCSP), and `ADPD4100` (WLCSP) require a custom 4-layer PCB with separate low-noise analog and digital ground planes and stencil reflow/PCBA assembly. Schematic design still needs input ESD/current-limiting resistors (`10 kOhm` to `50 kOhm` patient-protection series resistors), decoupling, bias network, connectors, and battery protection.
2. **Single-Cell LiPo Cannot Feed the `5.0V` `TPS7A2050` LDO Directly:** `ADS1299` requires `AVDD - AVSS >= 4.75V` (`5.0V` unipolar or `+/-2.5V` bipolar). A `3.0V to 4.2V` 1S LiPo requires an upstream low-noise boost stage (`3.7V -> 5.5V`, e.g., `TPS61099`/`TPS61299` + LC filter -> `TPS7A2050`), or a bipolar `+/-2.5V` split analog supply (`TPS7A2025` + inverting charge pump + low-noise negative LDO).
3. **Electrical Safety & Bench vs. Wearable Boundary:** Body-connected acquisition electronics must undergo electrical safety review before any human testing and MUST run **strictly on isolated battery power** (never connected to USB, laptop, or mains power while electrodes touch skin). **`ADS1299EEGFE-PDK` (`296-34948-ND`) is strictly for bench testing against signal generators and phantoms, never as a human-wearable EEG device.**
4. **EDA / EEG Interference:** `AD5940` skin-impedance excitation current must be isolated or strictly time-multiplexed so excitation signals never inject common-mode or differential artifacts into microvolt `ADS1299` EEG channels.
5. **Near-Eye & Forehead Optical Safety (`IEC 62471`):** Near-eye IR illuminators for binocular `OV9281` eye tracking and `765 nm` / `850 nm` experimental fNIRS emitters require photobiological irradiance validation (including `IEC 62471`) before human use.
6. **Non-Medical & `0 PL/SIL`:** Experimental open assistive research hardware only. Any robotics integration stays at **`0 PL/SIL`** behind deterministic gating and a hardwired **ISO 13850 E-stop**.

---

## 5. Copy-Paste DigiKey Fast Add CSVs

### Core 13 Lines (`$343.49` excl. MOQ-10 camera Line 6)
```csv
2,296-35009-ND
2,175-MAXM86161AEFD+TCT-ND
1,1888-BNO086CT-ND
1,505-AD5940BCBZ-RL7CT-ND
1,505-ADPD4100BCBZR7CT-ND
2,6223-CM_USB2_08-ND
1,1597-102010448-ND
2,1125-1226-ND
2,1125-MTE8600C2-ND
4,475-SFH2704CT-ND
3,1568-12969-ND
2,296-TPS7A2050PDBVRCT-ND
2,296-TPS7A2033PDBVRCT-ND
```

### Optional 5 Bench Evaluation Kits (`$1,137.02`)
```csv
1,296-34948-ND
1,MAXM86161EVSYS#-ND
1,505-EVAL-ADPD4100-ARDZ-ND
1,505-EVAL-AD5940BIOZ-ND
1,1568-22857-ND
```
