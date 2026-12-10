# PyroNet — Full project documentation

**Predict. Detect. Alert. Guide.** A solar early-warning and response system for wildfires at the
forest edge, designed for Jebel Bargou (Siliana, Tunisia). TSYP14 NEXUS Technical Challenge.

This document describes the whole project: architecture, hardware, firmware, communication, the AI
models (computer vision, local risk prediction, regional danger, fusion and spread), how to deploy
them, how they were validated, and what is still missing. Companion documents:

| Document | Content |
|---|---|
| `BUILD_GUIDE.md` | build and demo procedure, step by step with checkpoints |
| `PINOUT.md` | pin-by-pin wiring of every component, matching the code |
| `PREDICTION_MODEL_GUIDE.md` | how to build the local risk model and the regional danger model |
| `TRAINING_GUIDE.md` | how to train the three models on Kaggle, step by step (gas, danger, camera) |
| `TEST_SCENARIOS.md` | fire and false-alarm scenarios, results table |
| `WATCHTOWER_SPEC_OFFLINE.md` / `_CONNECTED.md` | specifications of the operator application |
| `docs/DATASETS.md`, `docs/dataset_report.md`, `docs/HANDOFF.md` (classifier repository) | provenance and training history of the fire classifier |

---

## 1. Summary

| | |
|---|---|
| **Problem** | Mediterranean forest fires start small (smouldering litter, a spark in dry grass) and are usually reported late; in Bargou (August 2026) the fire also restarted twice after being declared under control. |
| **Idea** | Detect the **chemical signature of a fire start** (pyrolysis gases, CO, heat) and **confirm it visually**, at the forest edge, with low-cost solar nodes that need **no internet**, and warn people within minutes. |
| **Prototype** | 1 field node (4 MQ gas sensors, BME280, DHT11, IR flame sensor, ESP32-CAM, LoRa) + 1 central node (LoRa, SIM800L SMS, buzzer, local Wi-Fi "Watchtower" page). |
| **AI** | on the camera: fire classifier (MobileNetV2 int8) + plume-growth check · on the field node: local risk model (rules → gradient-boosted trees) · on the central node: event score, regional danger (FWI), spread prediction. |
| **Principle** | *Wi-Fi is for seeing, LoRa is for warning*: every alert travels over LoRa and SMS; images are an optional layer. |

---

## 2. Architecture

```
                     FIELD NODE (forest edge)                                   CENTRAL NODE (station)
┌──────────────────────────────────────────────────────┐            ┌──────────────────────────────────────────────┐
│ MQ-2 MQ-4 MQ-5 (VOC, pyrolysis gases, smoke)          │            │ SX1278 LoRa ◄─ACK─► ESP32 #2                   │
│ MQ-7 (CO)   BME280 + DHT11 (T, RH, P → VPD, heat)    │   LoRa     │  • event score S, regional danger (FWI)        │
│        │                                             │  433 MHz   │  • spread ellipse +30/+60 min, intensity       │
│        ▼                                             │  28-byte   │  • SMS (SIM800L) + buzzer                      │
│ ESP32 #1: baselines, CUSUM, 10 features,             │  frames    │  • Wi-Fi "PyroNet-NET" → Watchtower page       │
│           local risk S_node, level, LoRa + ACK       │ ─────────► │                                                │
│        │ UART (PING / SNAP / IMG)                    │ 10/5/3 s   └──────────┬─────────────────────────────────────┘
│        ▼                                             │                       │ Wi-Fi (local, no internet)
│ ESP32-CAM #1: fire CNN + plume growth → verdict      │── Wi-Fi ──────────────┼─► phone / laptop
│               live view on demand                    │                       │   (status, spread, settings, cameras)
└──────────────────────────────────────────────────────┘
```

**Data paths**
- **Alert (always):** sensors → field ESP32 → LoRa → central ESP32 → ACK → score, spread → page + SMS + buzzer.
- **Images (on demand):** ESP32-CAM → Wi-Fi PyroNet-NET → browser (live view stops after 5 min).
- **Debug / data collection:** field ESP32 → USB → PC (`pc_viewer.py`, `collect_serial.py`).

**Escalation levels (field node)**

| Level | Condition | LoRa period | Camera |
|---|---|---|---|
| 0 SENTINEL | no cue | 10 s | every 30 s |
| 1 WATCH | one cue | 10 s | every 30 s |
| 2 SUSPECTED | strong gas, or 2 gas sensors | 5 s | every 8 s |
| 3 CONFIRMED (FIRE) | **two different cues** among GAS, CO, HEAT, CAM (DRIFT counts as GAS), in 3 of the last 5 cycles | 3 s | every 8 s |

---

## 3. Hardware

| Node | Parts | Power |
|---|---|---|
| Field | ESP32 DevKit, SX1278 (433 MHz), MQ-2, MQ-4, MQ-5, MQ-7 (each through a 10 k/10 k divider), BME280 (I2C), DHT11, IR flame sensor (DO → GPIO13), ESP32-CAM | power bank 5 V (MQ heaters ≈ 650 mA, CAM ≈ 250 mA) + ESP32 3V3 for LoRa / BME280 / DHT11 / flame sensor |
| Central | ESP32 DevKit, SX1278, SIM800L V2.2 (5 V), buzzer, ESP32-CAM | power bank 5 V on a 2 A port (SIM800L peaks at 2 A) + 1000 µF |

Full wiring: `PINOUT.md`. Production design (report): solar panel + 18650 cells, PMS7003 particle
sensor, BME680, electrochemical CO cell, thermal array, enclosure with radiation shield.

---

## 4. Firmware

| Folder | Board | Role |
|---|---|---|
| `field_node/` | ESP32 #1 | sensors, baselines, cues, CUSUM, features, local risk, level, camera requests, LoRa with ACK and 3 retries, USB logs (`[SENS]`, `FEAT`, `IMG`) |
| `central_node/` | ESP32 #2 | LoRa reception + ACK (up to 8 nodes), event score, danger, spread, SMS, buzzer, Wi-Fi AP + Watchtower page, SMS page (alert numbers in flash, test SMS, SIM status), camera online/offline (the camera announces itself every 30 s) |
| `cam_side/` | ESP32-CAM | UART protocol with its node, plume-growth analysis, Wi-Fi live view (`/`, `/jpg`, `/capture`, `:81/stream`) |
| `firmware_cnn/pyronet_cnn.h` | ESP32-CAM | pre/post-processing of the fire classifier (section 6.4) |
| `tests/` | — | single-sensor test sketches |

### 4.1 LoRa frame (28 bytes, `pyronet_frame.h`)

| Field | Type | Meaning |
|---|---|---|
| magic, nodeId | uint8 ×2 | 0xA5, node number |
| seq | uint16 | frame counter (gaps = lost frames, repeats = duplicates) |
| level, flags, cues | uint8 ×3 | level 0–3; flags (calibrating, T/RH ok, camera ok, BME280 ok); cue bits (GAS, CO, HEAT, CAM, DRIFT, FLAME) |
| sNode | uint8 | local risk score 0–100 |
| temp_x10, rh, vpd_x10 | int16, uint8, uint8 | climate |
| mqDev_x10[4] | int16 ×4 | MQ-2/4/5/7 deviation from baseline, % × 10 |
| imgBytes, camProb, camBearing | uint16, uint8, int8 | last image size, camera probability %, smoke direction ° |
| press_x10 | uint16 | pressure hPa × 10 |
| crc | uint16 | CRC-16/CCITT |

Radio: 433 MHz, SF9, BW 125 kHz, CR 4/7, 10 dBm (bench). The central node replies with a 4-byte ACK
`{0xAC, nodeId, seq}`; the field node retries up to 3 times with random back-off.

### 4.2 Camera UART protocol
`PING` → `CAM,PONG,<id>,<ip>` · `SNAP` → `CAM,SNAP,<id>,<bytes>,<w>x<h>,<verdict>,<prob>,<bearing>` ·
`IMG` → `CAM,IMG,<id>,<len>` + JPEG bytes. Verdicts: `NONE`, `SMOKE` (plume growth), `FIRE` (CNN, once integrated), `LEARNING`.

---

## 5. The AI models at a glance

| # | Model | Runs on | Inputs | Output | Status |
|---|---|---|---|---|---|
| 1 | **Fire classifier** (MobileNetV2 α 0.35, int8) | ESP32-CAM | 96×96 RGB image | P(fire) | trained and exported (`ml/fire_classifier/deployed/`); on-device integration: §6.4 |
| 2 | **Plume-growth check** | ESP32-CAM | 3 frames, 80×60 grayscale | SMOKE / NONE + bearing | running |
| 3 | **Local risk** (gradient-boosted trees + CUSUM, rules as fallback) | field ESP32 | 12 sensor-agnostic gas / CO / heat features | `S_node` 0–100, cues, level | trained on public fire data (ROC-AUC 0.971, 88 % fires detected); adaptation on our recordings pending |
| 4 | **Regional danger** (logistic regression on FFMC, ISI, FWI) | central ESP32 | FWI codes of the day | P(fire day), danger class, danger term of the event score | trained on 1,215 Algerian days (ROC-AUC 0.963, 5-fold), `danger_model.h` deployed |
| 5 | **Event score** | central ESP32 | S_node, FWI, corroboration | S 0–100 | running |
| 6 | **Spread + intensity** (Canadian FBP form, Byram) | central ESP32 | wind, FFMC, fuel | ellipse +30/+60 min, means needed | running (flat terrain) |
| 7 | Priority + routes (Dijkstra) | central | several fires, track graph | ordered assignments | design |

Design rule: **training is done once on a PC; devices only run small, fixed models; only verdicts and
numbers travel over LoRa.**

---

## 6. Computer vision: the fire classifier (ESP32-CAM)

### 6.1 Purpose
Give the node an **independent visual cue**: a camera that sees flames turns a gas anomaly into a
confirmed fire (two different cues), and lets the operator check a thumbnail before resident-wide SMS.

### 6.2 Model
| | |
|---|---|
| Architecture | Keras **MobileNetV2, width α = 0.35**, ImageNet weights, input **96×96×3** in [−1, 1], global average pooling, dropout 0.2, **Dense(2, sigmoid)** → [fire, smoke] |
| Size | 412,770 parameters; **full-int8 TFLite 630,760 bytes** (fits the ESP32-CAM 4 MB flash; activations in PSRAM) |
| Ops | CONV_2D, DEPTHWISE_CONV_2D, ADD, MEAN, FULLY_CONNECTED, LOGISTIC |
| Training | masked binary cross-entropy (unknown labels −1 are masked), head first then fine-tuning, lr 1e-4, frozen BatchNorm, camera-robust augmentation (blur, noise, JPEG artefacts, white balance), source-balanced sampling, int8 post-training quantisation, thresholds chosen on validation |
| Deployed run | `20261207-025604-v4-smokeneg-s2` — **fire-only** model (smoke output not trained, must be ignored), chosen on validation (source-balanced fire AUC 0.9757) |
| Why this architecture | the report compared candidates: EfficientNet-Lite0 is too large for the ESP32-CAM, YOLO-class detectors need a stronger board; MobileNetV2-0.35 int8 fits 4 MB PSRAM |

### 6.3 Data (pyronet_v4, 85,953 images)
| Source | Images | Labels used | Licence |
|---|---|---|---|
| D-Fire | 21,527 | fire, smoke | CC0 1.0 |
| FASDD_UAV (drone) | 24,910 | fire, smoke | CC BY-SA 4.0 |
| FASDD_CV (ground) | 24,247 (capped) | fire, smoke | CC BY-SA 4.0 |
| Pyro-SDIS (French watch towers) | 12,219 | smoke | Apache-2.0 |
| HPWREN FIgLib (mountain cameras) | 2,824 | smoke | CC BY-NC 4.0 |
| BoWFire (incl. fire-like hard negatives) | 226 | fire | Creative Commons (Flickr) |

Split 70/15/15 **by leakage group** (camera site, near-duplicate cluster), 0 groups across splits;
every image's provenance is in `docs/DATASETS.md`.

**Results of the deployed model (test set, int8):** fire AUC 0.976 overall; per source FASDD_CV 0.974,
BoWFire 0.946, FASDD_UAV 0.987, D-Fire 0.958. Fire thresholds from validation: **0.22 (best F1)**,
0.41 (recall 90 %).

**Known limits (from the training history):** never yet tested on ESP32-CAM images; a live phone
test showed a camera domain gap and indoor false alarms; tower smoke on unseen sites is weak
(AUC 0.6–0.7), which is why the smoke output is not used and the **plume-growth check** handles smoke.

### 6.4 Deploying the classifier on the ESP32-CAM

**Files to use:** `ml/fire_classifier/deployed/pyronet_model.h` (the model as a 16-byte aligned C
array `g_pyronet_model`), `deployed.json` (quantisation, thresholds) and `firmware_cnn/pyronet_cnn.h`
(pre/post-processing written for this model, host-tested).

**Route A — ESP-IDF + `esp-tflite-micro` (recommended, Espressif's maintained TFLite Micro with ESP-NN optimised kernels)**
1. Install ESP-IDF (v5.1–v6.0 are supported by the component).
2. Start from Espressif's camera example: `idf.py create-project-from-example "espressif/esp-tflite-micro:person_detection"`
   (it already wires `esp32-camera` + TFLite Micro). Set the target `esp32`, enable **PSRAM** in `menuconfig`.
3. Replace the person model by `pyronet_model.h` and the image provider by the code below.
4. Measure `interpreter.arena_used_bytes()` once, then shrink the arena to that value + 10 %.

```cpp
#include "tensorflow/lite/micro/micro_interpreter.h"
#include "tensorflow/lite/micro/micro_mutable_op_resolver.h"
#include "tensorflow/lite/schema/schema_generated.h"
#include "esp_camera.h"
#include "img_converters.h"
#include "esp_heap_caps.h"
#include "pyronet_model.h"     // g_pyronet_model
#include "pyronet_cnn.h"       // pyronet::prepareInput, dequantize, FireAlarm

constexpr size_t kArena = 400 * 1024;              // start here, then use arena_used_bytes()
static tflite::MicroInterpreter* interp;
static uint8_t *rgb, *mid, *small96;
static pyronet::FireAlarm alarm3;                   // 3 consecutive frames

void cnn_setup() {
  const tflite::Model* model = tflite::GetModel(g_pyronet_model);
  static tflite::MicroMutableOpResolver<6> ops;
  ops.AddConv2D(); ops.AddDepthwiseConv2D(); ops.AddAdd();
  ops.AddMean(); ops.AddFullyConnected(); ops.AddLogistic();
  uint8_t* arena = (uint8_t*)heap_caps_malloc(kArena, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
  static tflite::MicroInterpreter i(model, ops, arena, kArena);
  interp = &i;
  interp->AllocateTensors();
  rgb     = (uint8_t*)heap_caps_malloc(320 * 240 * 3, MALLOC_CAP_SPIRAM);
  mid     = (uint8_t*)heap_caps_malloc(128 * 128 * 3, MALLOC_CAP_SPIRAM);
  small96 = (uint8_t*)heap_caps_malloc(96 * 96 * 3, MALLOC_CAP_SPIRAM);
}

// returns P(fire); sets *confirmed after 3 consecutive frames above the threshold
float cnn_fire(camera_fb_t* fb, bool* confirmed) {
  fmt2rgb888(fb->buf, fb->len, fb->format, rgb);               // JPEG 320x240 -> 24-bit pixels
  pyronet::prepareInput(rgb, fb->width, fb->height, mid, small96,
                        interp->input(0)->data.int8, /*bgr=*/true);  // check channel order once
  interp->Invoke();
  float p = pyronet::dequantize(interp->output(0)->data.int8[0]);   // [0] = fire; ignore [1]
  *confirmed = alarm3.update(p, pyronet::kFireBestF1);
  return p;
}
```

**Route B — stay in Arduino (simplest to merge into `cam_side.ino`)**
- Use an Arduino TFLite Micro library for ESP32 with the same code as above, **or** upload
  `pyronet_int8.tflite` to Edge Impulse ("bring your own model"), deploy it as an Arduino library and call its
  classifier with the 96×96 input prepared by `pyronet_cnn.h`. Arduino ports of TFLite Micro have had
  build problems with the ESP32-CAM and recent cores: if the build fails, use route A.

**Integration into the PyroNet protocol:** in `cam_side.ino`, on `SNAP`, run `cnn_fire()` on the
captured frames in addition to `analysePlume()`. Answer `FIRE` with the CNN probability when the 3-frame
alarm is confirmed, otherwise `SMOKE` (plume) or `NONE`. The field node already turns `FIRE` or `SMOKE`
(p ≥ 0.5) into the **CAM cue**.

**Mandatory checks on the device (from the training history):**
1. **Channel order:** show a red object; if the model only reacts with `bgr=false`/`true`, keep that setting.
2. **PC vs device parity:** save a few `/capture` JPEGs, score them on the PC with the training
   preprocessing (`ml/fire_classifier/live_web.py`) and on the device; differences should stay within a
   few hundredths (area resizing vs TensorFlow's antialiased resize).
3. **Time and memory:** print `arena_used_bytes()` and the time of `Invoke()`; the report targets ≤ 2 s per frame.
4. **Threshold on our own frames:** run `live_web.py --esp32 http://<camera-ip>` (the camera serves
   `/capture`), label frames with keys 1/2/3 (clear / smoke / fire) at the demo distance and light, include
   decoys (phone light, orange cloth, lamps), then set the threshold from those frames and fine-tune.
5. **Never alarm on one frame:** keep the 3-consecutive-frame rule.

### 6.5 Plume-growth check (running today, no training)
3 frames 0.8 s apart, decoded to 80×60 grayscale, compared with a slowly updated background;
`SMOKE` if the changed area is ≥ 2 % of the image, grows ≥ 15 % over the 3 frames and is not a global
brightness change (sunset, cloud shadow); bearing = horizontal position of the plume × 66° field of view.
It rejects what does not grow (dust, a passing light change) and complements the CNN, which is weak on smoke.

---

## 7. Local risk prediction (field node)

What it predicts: whether the air around the node carries the **signature of a fire start**
(pyrolysis VOCs, CO, heat, drying air), minutes before visible flame (report §3.5.2).

| | |
|---|---|
| Features (12, every 2 s) | sensor-agnostic: largest / 2nd / mean gas deviation ÷ own threshold, number of MQ above threshold, largest and mean 30-s change, CUSUM, MQ-7 (CO) deviation and 30-s change, temperature rise, ΔT and ΔRH over 30 s |
| Rules (fallback) | adaptive baseline + 3σ / minimum threshold per sensor, cues, CUSUM, two-cue FIRE rule, `S_node` = weighted sum (used when `risk_model.h` is absent) |
| Model | **Gradient-boosted trees** (LightGBM, 250 trees, depth ≤ 4, monotone in gas, CO and heat), exported to plain C (`risk_model.h`, 34 kB), `S_node = 100 × P(fire)`, P ≥ 0.85 → *Suspected* |
| Training data | Vorwerk EN54 test room + Industrial Hall (wood, cable, candle, smouldering fires; ethanol, deodorant, hairspray, exhaust, welding nuisances; MOX H₂, VOC, CO) and Blattmann SGP30 clean air; the firmware loop is replayed on them (Kaggle notebook `notebooks/1_gas_risk_model.ipynb`) |
| Validation | 5 folds grouped by experiment (28 fire experiments): ROC-AUC **0.971**, **88 %** of fire episodes detected, **≈ 0.9 false alarms per node per 24 h**, 48 % of nuisances alarmed (stay at *Suspected*), median 10.8 min after the start of the slow EN54 test fires; sample accuracy 92.8 % (balanced 76 %) |
| Still missing | adaptation on our own MQ recordings, outdoor vegetation data, field threshold (see `PREDICTION_MODEL_GUIDE.md` §5b) |

Full method, datasets and commands: **`PREDICTION_MODEL_GUIDE.md`**.

Bench evidence so far: MQ-7 detected smouldering cotton in **3 s, +133 mV (+54 %)** above baseline,
back to clean in ~15 s; butane alone raises MQ-2/MQ-5 without CO or heat, so it stays below FIRE.

---

## 8. Central node models

| Model | Formula / method | Notes |
|---|---|---|
| **Regional danger** | FWI class of the day (forecast) + VPD × wind from the nodes | calibration on Algerian fire data: `ml/danger_model/train_danger.py` |
| **Event score** | `S = 0.6 S_node + 25 min(FWI/38, 1) + 15 [corroboration]`, max 100 | corroboration = camera, heat cue, or a neighbouring node reacting |
| **Spread** | ISI = 0.208 f(U) f(FFMC); R_head = a(1 − e^(−b·ISI))^c per fuel (grass 250/0.035/1.7, Aleppo pine 45/0.0305/2.0, maquis 110/0.033/1.85); L/B = 1 + 8.729(1 − e^(−0.030U))^2.155; ellipse at +30/+60 min toward downwind | flat terrain in the prototype; slope and real wind in production |
| **Intensity → means** | Byram I ≈ 300 · w · R (kW/m) → hand crews < 500, engines < 2,000, heavy machinery < 4,000, aerial above | fuel load per type is a prototype assumption |
| **Alerting** | SMS on a new FIRE event (5-min cooldown), buzzer while FIRE lasts | two-person approval for resident-wide SMS is in the Watchtower spec |

---

## 8b. PC inference mode (current demo set-up)

For the demo the three models run on a computer (`pc/pyronet_pc`, see the README):

| Input | Link | Processing on the PC |
|---|---|---|
| field node raw sensor values (`RAW` line every 2 s: 4 MQ voltages, BME280, DHT11, flame fraction) | USB serial | exact Python port of the firmware feature code (tested: difference 0), gas risk model read from `risk_model.h` |
| ESP32-CAM frames (`/capture`) | Wi-Fi PyroNet-NET | fire classifier `pyronet_int8.tflite` with the training preprocessing |
| FFMC, FWI, wind of the day | dashboard form | danger model read from `danger_model.h` |

The PC applies the same fusion as the boards (two different cues for FIRE, 3 of the last 5 cycles, event score)
and shows a dashboard at http://127.0.0.1:8080. The LoRa / SMS alert path of the boards is unchanged and keeps
working without the PC. Running the models on the boards (TinyML) uses the same files and is the next step.

---

## 9. Validation

- **Bench scenarios** (`TEST_SCENARIOS.md`): S0 clean, S1 heated litter, S2 smouldering, S3 flame,
  S4 re-ignition; F1–F6 disturbances (gas, alcohol, hot air, steam, draught, exhaust).
- **Indicators** (report KPIs): fire-event recall ≥ 90 %, 0 FIRE alarms on F1–F5, time from first cue
  to FIRE and to SMS (target ≤ 3 min), frames lost, LoRa RSSI vs distance.
- **Classifier:** grouped test sets per source (section 6.3), then ESP32-CAM frames at the site.
- **Honest known false-alarm source:** exhaust fumes (CO + hydrocarbons) can produce GAS + CO;
  mitigations: camera confirmation, operator check, node placement away from roads.

---

## 10. Status and limits

| Area | Done | Missing |
|---|---|---|
| Sensing | 4 MQ + BME280 + DHT11 + IR flame sensor, adaptive thresholds, CUSUM | PMS7003 particles, electrochemical CO, MQ-7 heater cycle |
| Local model | 12-feature vector, LightGBM trained on Kaggle (ROC-AUC 0.971), `risk_model.h` deployed, rules as fallback | adaptation on our MQ recordings, outdoor data, field threshold |
| Vision | fire CNN trained and exported; plume growth on device | CNN running on the ESP32-CAM, thresholds from our camera frames |
| Communication | LoRa + ACK, SMS, local Wi-Fi Watchtower, live view | thumbnail over LoRa, AES-128 payload encryption |
| Central | event score, danger class, spread, intensity | Tunisian danger calibration, slope, priority + routes |
| Energy | power banks | solar panel, charge controller, deep sleep |

---

## 11. Roadmap
1. Record labelled bench sessions with the real node → adapt the gas model on Kaggle (section 11) and compare it with the rules (`PREDICTION_MODEL_GUIDE.md` §5b).
2. Run the CNN on the ESP32-CAM (route A), set thresholds from our own frames, merge into `cam_side`.
3. Thumbnail over LoRa (SF7, ~15 chunks) for the "no Wi-Fi" image path.
4. Tunisian danger dataset (FIRMS × ERA5 → FWI) and calibration of the event score.
5. Solar power, enclosure, field test in Bargou with the municipality.

---

## 12. Repository layout (target)

```
PyroNet/
├── firmware/      field_node/ (+ risk_model.h), central_node/, cam_side/, cnn/pyronet_cnn.h, tests/
├── ml/
│   ├── fire_classifier/   train.py, export_model.py, live_web.py, deployed/ (pyronet_int8.tflite, pyronet_model.h, deployed.json)
│   ├── data_tools/        dataset download / build / self-test
│   ├── risk_model/        pyronet-gas-risk-model.ipynb (Kaggle), collect_serial.py, risk_model_meta.json
│   └── danger_model/      train_danger.py
├── tools/         pc_viewer.py
├── data/          raw/, processed/, risk_raw/, danger/   (not in git)
└── docs/          this file, BUILD_GUIDE, PINOUT, PREDICTION_MODEL_GUIDE, TEST_SCENARIOS, AI_PIPELINE,
                   WATCHTOWER specs, DATASETS, dataset_report, HANDOFF
```

---

## 13. Data sources and credits
- Fire classifier data: D-Fire (de Venâncio et al., 2022), FASDD (Wang et al., 2024, doi 10.57760/sciencedb.j00104.00103),
  Pyro-SDIS (Pyronear), HPWREN FIgLib (UC San Diego, CC BY-NC 4.0), BoWFire (Chino et al., SIBGRAPI 2015). Details: `docs/DATASETS.md`.
- Gas / multi-sensor fire data: Mendeley doi 10.17632/48j7mm8k56.1 (BME688, Mediterranean vegetation);
  doi 10.17632/npk2zcm85h.2, 10.17632/yghykzm4km.1, 10.17632/m85f9h6g9j.1 (multi-sensor fire and nuisance);
  Zenodo 5643075 (Solórzano et al., smouldering fires); Kaggle Smoke Detection Dataset (Blattmann).
- Fire weather: Algerian Forest Fires (Abid, UCI 547, doi 10.24432/C5KW4N) and extended version (doi 10.17632/8rkd9cdgs5.1); NASA FIRMS.
- Methods: Canadian FWI and FBP systems, Byram's fireline intensity, Rothermel's spread model (report §3.5–3.7).
- Tools: TensorFlow / TFLite Micro (esp-tflite-micro, ESP-NN), scikit-learn, RadioLib, Adafruit libraries, esp32-camera.
