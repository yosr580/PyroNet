# PyroNet prototype — Complete Build & Demo Guide

**Predict. Detect. Alert.** A proof of concept of the PyroNet system described in the report:
field nodes read the **air signature of a fire start** (pyrolysis gases, CO, heat), alert a central node
over **LoRa**, the central node scores the event with the **regional danger**, predicts the **spread**,
sends **SMS**, and serves a local **Watchtower** page over its own **Wi-Fi** with live camera views.
No internet is used anywhere.

Companion files: `PINOUT.md` (pin-by-pin reference of every component, matching the code),
`AI_PIPELINE.md` (how every model runs), `TEST_SCENARIOS.md` (tests + results table),
`WATCHTOWER_SPEC_OFFLINE.md` / `WATCHTOWER_SPEC_CONNECTED.md` (full app specifications).

---

## 1. What the demo proves

| # | Proof | What the jury sees |
|---|---|---|
| 1 | Real sensors read the air signature of a fire start | smouldering cotton → `cues: GAS CO` → **FIRE DETECTED** |
| 2 | The camera confirms on its own | plume-growth verdict `SMOKE p=0.8` → **CAM cue** |
| 3 | Alert travels over **LoRa**, no internet | Watchtower page turns **red** within seconds |
| 4 | The central node scores and predicts | **event score S**, danger class, **spread ellipse** +30/+60 min |
| 5 | People are warned | **SMS** with direction and distance + buzzer |
| 6 | Images on demand over **local Wi-Fi** | phone opens the field camera's **live view** |
| 7 | Alerts do not depend on Wi-Fi | camera unplugged → alert + SMS still arrive |
| 8 | False alarms are rejected | lighter gas alone → WATCH/SUSPECTED, **no FIRE** |

Key sentence: **"Wi-Fi is for seeing, LoRa is for warning."**

---

## 2. Architecture

```
            FIELD NODE (forest edge)                                       CENTRAL NODE (station)
┌───────────────────────────────────────────────┐            ┌────────────────────────────────────────────────────┐
│ MQ-2 MQ-4 MQ-5  (VOC / pyrolysis / smoke)     │            │ SX1278 ◄─ACK─► ESP32 #2                             │
│ MQ-7            (CO, smouldering)             │   LoRa     │   • event score S = 0.6 S_node                      │
│ BME280 + DHT11  (T, RH, P → VPD, heat)        │  433 MHz   │       + 25 min(FWI/38,1) + 15 [corroboration]       │
│ IR flame sensor (DO, flame flicker)           │  28-byte   │   • regional danger (FWI of the day, VPD)            │
│      ▼                                        │  frames    │   • spread: FBP rate, ellipse +30/+60 min, intensity │
│ ESP32 #1: baselines, cues, CUSUM, S_node,     │ ─────────► │   • SIM800L SMS + buzzer on FIRE                    │
│           level (FIRE = 2 different cues)     │ 10/5/3 s   │   • Wi-Fi "PyroNet-NET" → Watchtower 192.168.4.1     │
│      │ UART                     │ USB → PC    │            └──────────────┬─────────────────────────────────────┘
│      ▼                          (pc_viewer)   │                           │ Wi-Fi (local only)
│ ESP32-CAM #1: plume growth → SMOKE verdict    │──── Wi-Fi ────────────────┼──► phone / laptop: status, spread,
│               live view on demand             │                           │    settings, camera live views
└───────────────────────────────────────────────┘                                 ─┘
```

**Three data paths**
- **Alert path (always):** sensors → field ESP32 → **LoRa** → central ESP32 → ACK → score, spread → page + **SMS** + buzzer.
- **Image path (on demand):** ESP32-CAM → **Wi-Fi PyroNet-NET** → phone (live view, stops after 5 min).
- **Debug path:** field ESP32 → USB → PC (`pc_viewer.py` shows and saves the photos).

**Where each model runs** (details in `AI_PIPELINE.md`)

| Model | Device | Prototype |
|---|---|---|
| Local risk from air composition (cues, CUSUM, **S_node**) | field ESP32 | running (rules; boosted-tree model from the Kaggle notebook) |
| Plume growth on 3 frames + bearing | ESP32-CAM | running |
| Event score S, regional danger | central ESP32 | running (FWI of the day entered on the page) |
| Spread ellipse + intensity → means | central ESP32 | running (wind / FFMC / fuel entered on the page) |
| CNN smoke classifier, priority + routes | CAM / central | planned |

**Field node levels**
- Cues: **GAS** (MQ-2/4/5) · **CO** (MQ-7) · **HEAT** (BME280 or DHT11 ≥ +3 °C) · **CAM** (plume growth) · **DRIFT** (CUSUM) · **FLAME** (IR flame sensor active ≥ 20 % of a 2 s cycle)
- Climate: **BME280** = main T / RH / pressure → VPD; **DHT11** = backup and second heat point
- **WATCH** = 1 cue · **SUSPECTED** = strong gas or 2 gas sensors · **FIRE (CONFIRMED)** = **2 different cues**, held 3 of the last 5 cycles (~6 s)
- LoRa frames every **10 s**, **5 s** at SUSPECTED, **3 s** at FIRE, and immediately on any level change.

---

## 3. Hardware list

| Qty | Part | Node |
|---|---|---|
| 2 | ESP32 DevKit (WROOM-32) | field + central |
| 2 | SX1278 LoRa (Ra-02, 433 MHz) + antenna | field + central |
| 1 | ESP32-CAM (AI Thinker) + 1 ESP32-CAM-MB programmer | field |
| 1 each | MQ-2, MQ-4, MQ-5, MQ-7 modules | field |
| 1 | BME280 module (I2C; not a BMP280) | field |
| 1 | DHT11 module | field |
| 1 | IR flame sensor module, 3 pins (VCC, GND, DO) | field |
| 8 | 10 kΩ resistors (4 dividers) | field |
| 1 | SIM800L V2.2 (5 V version) + antenna + 2G SIM with credit, **PIN disabled** | central |
| 1 | Buzzer module (optional) | central |
| 2 | Power banks (2.1–2.4 A port) + 2 cut USB cables (red +5 V, black GND) | both |
| 2 | Capacitors 470–1000 µF (CAM, SIM800L) | both |
| — | Breadboards, jumpers, multimeter, 2 USB cables for the ESP32s | — |

---

## 4. Power (both nodes)

```
Power bank USB ── red (+5 V) ─► 5 V rail ─► MQ ×4 VCC (field) | SIM800L 5V + 1000 µF (central) | ESP32-CAM 5V + 470 µF
               └─ black (GND) ─► GND rail ─► every module GND  +  ESP32 GND      ← MANDATORY common ground
ESP32 3V3 pin ─► LoRa 3V3, BME280 VIN, DHT11 +, flame sensor VCC, SIM800L VDD      (never 5 V on these)
ESP32 board   ─► PC USB during tests | power bank 5 V → VIN for the standalone demo (then unplug the PC)
```
1. Measure the cut cable first: **5.0–5.2 V**, and identify + / −.
2. **Common GND** power bank ↔ ESP32 on each node (missing GND = MQ saturated, raw 4095).
3. Central node on the **2.1–2.4 A** port (SIM800L peaks at 2 A).
4. Never +5 V into a 3V3 pin; never 5 V on LoRa or DHT11.

---

## 5. Field node wiring (ESP32 #1)

| Part | Pin | → ESP32 / supply |
|---|---|---|
| **LoRa SX1278** | SCK / MISO / MOSI | GPIO18 / GPIO19 / GPIO23 |
| | NSS / RST / DIO0 | GPIO5 / GPIO14 / GPIO26 |
| | 3V3 / GND | **3V3** / GND (antenna fitted before power) |
| **MQ-2** | AO via divider | **GPIO34** |
| **MQ-4** | AO via divider | **GPIO35** |
| **MQ-5** | AO via divider | **GPIO32** |
| **MQ-7** | AO via divider | **GPIO33** |
| | VCC / GND (×4), DO unused | power bank 5 V / common GND |
| **BME280** | SDA / SCL / VIN / GND | **GPIO21** / **GPIO22** / 3V3 / GND |
| **DHT11** | S (DATA) / + / − | **GPIO27** / 3V3 / GND |
| **Flame sensor** | DO / VCC / GND | **GPIO13** / 3V3 / GND |
| **ESP32-CAM #1** | U0R / U0T | **GPIO4** (TX) / **GPIO39 = VN** (RX) |
| | 5V / GND | power bank 5 V (+470 µF) / common GND |

```
MQ AO ──[10 kΩ]──┬──► ESP32 pin   (max 2.5 V on the pin)
                 └──[10 kΩ]──► COMMON GND
```

---

## 6. Central node wiring (ESP32 #2)

| Part | Pin | → ESP32 / supply |
|---|---|---|
| **LoRa SX1278** | SCK / MISO / MOSI / NSS / RST / DIO0 | 18 / 19 / 23 / 5 / 14 / 26 |
| | 3V3 / GND | **3V3** / GND |
| **SIM800L V2.2** | TXD / RXD | **GPIO16** / **GPIO17** (direct) |
| | VDD | **3V3** (3.3 V logic) |
| | 5V / GND | power bank 5 V + 1000 µF / common GND |
| **Buzzer** (optional) | signal / VCC / GND | **GPIO25** / 3V3–5V / GND |

---

## 7. Software setup (once)

1. Arduino IDE 2.x → Boards Manager → **esp32 by Espressif** (3.x).
2. Library Manager → **RadioLib** (Jan Gromes), **DHT sensor library** (Adafruit) and **Adafruit BME280 Library**
   (accept the dependencies Adafruit Unified Sensor and Adafruit BusIO).
3. PC viewer (optional): Python 3, `pip install pyserial pillow`.
4. Boards: ESP32 nodes → **ESP32 Dev Module**; cameras → **AI Thinker ESP32-CAM** via the MB board
   (hold IO0 + press RST if the upload does not start).

---

## 8. Files (`PyroNet_demo.zip`)

```
pyronet_demo/
├── field_node/      field_node.ino + pyronet_frame.h      → ESP32 #1
├── central_node/    central_node.ino + pyronet_frame.h    → ESP32 #2  (same pyronet_frame.h!)
├── cam_side/        cam_side.ino                          → the field ESP32-CAM
├── pc_viewer.py                                           → PC, photos from the field node
├── tests/           lecture_capteurs, mq2_test, mq7_sensitive, mq45_test, bme280_test
├── firmware_cnn/    pyronet_cnn.h: on-device pre/post-processing of the fire classifier
├── ml/risk_model/   pyronet-gas-risk-model.ipynb (Kaggle, LightGBM -> risk_model.h), collect_serial.py
├── ml/danger_model/ train_danger.py (regional danger, Algerian fire-weather data)
├── PYRONET_DOCUMENTATION.md   full project documentation (architecture, AI models, deployment)
├── PREDICTION_MODEL_GUIDE.md  how to build the prediction models
├── BUILD_GUIDE.md   this guide
├── PINOUT.md        pin-by-pin reference of every component
├── AI_PIPELINE.md   how the models run
└── TEST_SCENARIOS.md
```

**Edit before flashing**

| File | What | Value |
|---|---|---|
| `central_node.ino` | `ALERT_NUMBERS[]` (optional) | default number(s), e.g. `"+21612345678"`; easier: set them on **http://192.168.4.1/sms** (saved in flash) and press *Send a test SMS* |
| `field_node.ino` (optional) | `WARMUP_MIN_MS` / `WARMUP_MAX_MS` | 90 s / 5 min: the warm-up ends between the two as soon as the MQ readings are stable |
| `field_node.ino` (optional) | `MQ_MIN_DELTA[]` | {30, 30, 30, 12} mV (MQ2, MQ4, MQ5, MQ7) |

**Settings on the Watchtower page** (http://192.168.4.1 → "Weather context")
FWI of the day, FFMC, wind speed, wind direction (degrees it comes **from**), fuel (dry grass / Aleppo pine / maquis).
Defaults: FWI 30, FFMC 90, 20 km/h from 225° (south-west), Aleppo pine.

---

## 9. The build, step by step

Do not go to the next step until its checkpoint passes.

### Step 1 — Flash (30 min)
1. Field camera: `cam_side.ino` as is (`FIELD`, http://192.168.4.200). Unplug U0R/U0T while uploading.
2. ESP32 #2 `central_node.ino` (with your phone number).
3. ESP32 #1 `field_node.ino`.

### Step 2 — Central node (20 min), built in stages
The central node creates its Wi-Fi **first** and keeps running even if LoRa or the SIM800L are not wired yet.
- **2a — ESP32 alone:** ✅ `[NET] Wi-Fi "PyroNet-NET" created. Phone: join it, open http://192.168.4.1/`
  (`[LORA] not available` and `[SIM] no answer` are normal at this stage); phone on PyroNet-NET opens the page.
- **2b — camera:** flash and power the field CAM near the central node → within ~30 s
  ✅ `[NET] camera FIELD online at http://192.168.4.200/` → the page shows it **online**, the link opens the live view.
- **2c — LoRa + SIM800L wired, reset:**
- ✅ `[LORA] listening...`
- ✅ `[SIM] card ready, registered on <operator>, signal xx (good)` · SIM800L LED blinks every **3 s**
  (`NOT registered` right after power-up is normal; the status is refreshed every 60 s)
- ✅ http://192.168.4.1/sms → enter your number(s), **Save**, **Send a test SMS** → `[SMS] test +216... -> SENT` and the SMS arrives
- ✅ Phone on **PyroNet-NET** (pyronet123) → http://192.168.4.1 shows "waiting for the first LoRa frame", the danger line and a spread drawing.

### Step 3 — Field sensors (40 min with warm-up)
MQ ×4 with dividers, BME280 (I2C 21/22), DHT11, power bank with common GND.
- Optional: `tests/lecture_capteurs` → 4 values, **no `SATURE`**, DHT11 OK.
- Optional: `tests/bme280_test` → I2C scan shows **0x76** or **0x77**, BME280 and DHT11 values side by side (±2 °C apart is normal).
- Optional: `tests/flame_test` → lighter at 20–50 cm = FLAME, window / lamp = no flame (adjust the potentiometer).
- Optional: `tests/field_sensors_all` → every sensor of the final wiring at once.
- `field_node.ino` at boot: ✅ `[BME280] found`
- `field_node.ino` → after 5 min + 60 s:
  - ✅ `[CAL] START` at boot, then `[CAL] BASELINE` (MQ stable, 1.5–5 min), then `[CAL] DONE` with baseline / noise / threshold per MQ, BME280, DHT11 and the flame sensor check
  - ✅ no `EXCLUDED` MQ and `FLAME sensor quiet -> OK`; a `[CAL] RETRY` means gas was around during the baseline (it retries up to 3 times)
  - Type `c` + Enter in the Serial Monitor to recalibrate at any time (in clean air)
  - ✅ `[SENS] ... | cues: | S_node=5..15 | level=SENTINEL` in clean air (S_node = mostly the dryness term)

### Step 4 — LoRa (10 min)
- ✅ Field: `[LORA] frame #N (SENTINEL, S_node 8) sent, ACK OK on try 1`
- ✅ Central: `[RX] node 1 #N | SENTINEL | S_node 8 -> event score S 24 | cues none`
- ✅ Page: node 1 row with level, **S**, T/RH/VPD, the 4 gas values, RSSI

### Step 5 — Cameras (20 min)
Camera wired to the field node (UART + 5 V).
- ✅ Field: `[CAM] online. Live view: http://192.168.4.200/`, central: `[NET] camera FIELD online`
- ✅ First `[CAM] verdict LEARNING` (background), then `[CAM] verdict NONE p=0.00 ...`, `[CAM] image xxxx bytes OK`
- ✅ Central: `[NET] camera FIELD found ...`, `camera CENTRAL found ...` → links open the live views
- ✅ PC: `python tools/pc_viewer.py COM5` shows the photos (close the Serial Monitor first)

### Step 6 — Fire test (20 min) — follow the safety rules of `TEST_SCENARIOS.md`
Smouldering cotton under a box next to the field sensors, camera pointed at the box from ~50 cm.
- ✅ Field: `cues: GAS CO` (+ `CAM` if the smoke is visible and growing, `FLAME` if a flame faces the flame sensor) → `FIRE DETECTED`
- ✅ Central: `FIRE DETECTED at node 1`, S ≥ 70, `[SMS] ... -> SENT`
- ✅ Page red, spread ellipse and "Head spreads toward NE ...", SMS received with direction and distance, buzzer on
- ✅ After clearing: `[FIRE] cleared` / `[ALERT] fire cleared`, buzzer off

### Step 7 — Disturbances, robustness, range (30 min)
- **F1** lighter gas alone → `cues: GAS` → WATCH/SUSPECTED, **no SMS**
- **F3** hair dryer on the DHT11 → `cues: HEAT` → WATCH only
- **Flame alone** (lighter in front of the flame sensor, away from the MQs) → `cues: FLAME` → SUSPECTED, camera every 8 s, **no SMS** until a second cue (CAM, HEAT, GAS, CO)
- Change the wind on the page (e.g. 40 km/h from 270°) → the ellipse rotates and lengthens; S changes with FWI
- **Wi-Fi independence:** unplug CAM #1 → repeat the fire test → alert + SMS still arrive
- **Range:** walk the field node away; note where the camera page drops and where LoRa still receives (RSSI)

### Step 8 — Evidence (30 min)
- Screenshots: `[CAL] DONE`, Serial Plotter during the fire test, red page with spread, SMS, camera view, range table.
- Fill the table in `TEST_SCENARIOS.md`, photograph both nodes, record the demo (section 11).

---

## 10. Troubleshooting

| Symptom | Cause | Fix |
|---|---|---|
| MQ `raw 4095` / `SATURE` | no common GND / divider wrong | power bank GND → ESP32 GND; pin = AO ÷ 2 |
| MQ never moves | wire on DO | move to AO |
| MQ-7 hardly reacts | constant 5 V = CO trend only | smoulder under a box; threshold 12 mV already tuned |
| `DHT --` on the [SENS] line | DATA / loose wire | S → GPIO27, + → 3V3 |
| `[BME280] not found` | SDA/SCL swapped, no 3V3, wrong address, or BMP280 | `tests/bme280_test` I2C scan; SDA → 21, SCL → 22; a BMP280 has no humidity (DHT11 used instead) |
| BME280 temperature too high | mounted next to the MQ heaters / in the sun | move it a few cm away, shaded |
| `[LORA] init failed -2` (field) / `[LORA] not available` (central) | SPI wiring | SCK/MISO/MOSI/NSS, 3V3, GND |
| `no ACK` | central off / DIO0 / antenna | central Serial Monitor, DIO0 → 26, antennas |
| a few `no ACK` right after FIRE | central sending the SMS (~10 s) | normal |
| `[RX] unknown packet (22 bytes)` | one node still runs old firmware | re-flash both with the same `pyronet_frame.h` |
| `[CAM] no verdict` / `no image` | TX/RX swapped, GND, CAM power | GPIO4 → U0R, VN → U0T, 5 V ≥ 500 mA |
| Verdict always `NONE` | scene too far / smoke too thin | camera 30–60 cm from the box, plain background, steady camera |
| Verdict `SMOKE` without smoke | camera moved / people walking | fix the camera; first verdict after a move is `LEARNING` |
| CAM reboots | weak 5 V with Wi-Fi | capacitor on CAM 5V, better port |
| Camera "searching..." | CAM not yet on PyroNet-NET | wait 20 s; it retries in the background |
| Camera link does not open | ESP32 AP not relaying between devices | travel router named PyroNet-NET (no code change) |
| `[SIM] no answer` | TXD/RXD swapped, VDD | TXD → 16, RXD → 17, VDD → 3V3 |
| SIM800L reboots | current | 2 A port + 1000 µF at the module |
| `+CSQ: 99` / `CREG 0,2` | no network / SIM | antenna, PIN off, 2G SIM with credit |

---

## 11. Demo script (2 minutes)

| Time | Action | Proof |
|---|---|---|
| 0:00 | Phone on 192.168.4.1: SENTINEL, danger VERY HIGH, live values | LoRa data, no internet |
| 0:15 | Smouldering cotton next to the field node, camera watching | real air signature |
| 0:35 | Field: `cues: GAS CO CAM` → page **red, FIRE DETECTED**, S ≈ 80 | detection + LoRa + event score |
| 0:55 | Spread ellipse: "toward NE, ~120 m in 30 min, engines" | prediction |
| 1:05 | **SMS** arrives, buzzer | people warned |
| 1:15 | Tap **Camera FIELD** → live view of the smoke | local Wi-Fi images |
| 1:30 | Unplug the camera → repeat → alert + SMS still arrive | alerts independent of Wi-Fi |
| 1:50 | "Wi-Fi is for seeing, LoRa is for warning." | design choice |

---

## 12. GitHub repository

```
PyroNet/
├── README.md        summary, photo, demo video link, how to run
├── firmware/        field_node/, central_node/, cam_side/, tests/
├── tools/           pc_viewer.py
├── docs/            BUILD_GUIDE.md, AI_PIPELINE.md, TEST_SCENARIOS.md (with results),
│                    WATCHTOWER_SPEC_OFFLINE.md, WATCHTOWER_SPEC_CONNECTED.md, wiring diagrams/photos
└── results/         screenshots, plots, range table, SMS capture
```

---

## 13. Short answers for the jury

- **Why LoRa if you have Wi-Fi?** LoRa reaches kilometres through forest on a small solar budget with no repeaters; ESP32 Wi-Fi covers ~100 m and drains the battery. Alerts on LoRa, images on Wi-Fi when available.
- **What does the node actually detect?** The air signature of pyrolysis (report §3.5.2): VOCs and smoke (MQ-2/4/5), CO (MQ-7), heat and drying air (BME280 + DHT11, VPD), before visible flame.
- **Why two climate sensors?** BME280 is the accurate one (± 1 °C, ± 3 % RH, plus pressure); the DHT11 is a cheap backup and a second heat point, so one failed sensor never blinds the node.
- **Why several cues?** One gas alone is ambiguous (gas bottle, alcohol). FIRE needs two different cues; the lighter test shows it.
- **How is the event scored?** S = 0.6 S_node + 25 min(FWI/38, 1) + 15 [corroboration] (report §3.7): the same anomaly matters more on a dangerous day; corroboration (camera, heat, neighbour) defends against a drifting sensor.
- **How is the spread predicted?** Canadian FBP form: ISI from wind and FFMC, head rate per fuel, ellipse shape from wind (report §3.6.1); Byram intensity gives the means needed.
- **MQ-7 limits?** At constant 5 V it gives a CO trend; with an adaptive noise threshold it detected smouldering in 3 s (+54 %). Production: electrochemical CO cell.
- **No internet / no GSM?** Detection, LoRa, the local page and the buzzer still work; SMS needs GSM.
- **Privacy?** Live view on demand, stops after 5 min, nothing recorded, cameras face the forest.
- **Not done yet?** gas model adapted with our test data, CNN on the camera, thumbnail over LoRa, solar charging, drone, priority + routes. All in the report's roadmap.
