# PyroNet

**Predict. Detect. Alert. Guide.**

PyroNet is a low-cost early-warning system for forest fires at the forest edge, designed for Jebel Bargou
(Siliana, Tunisia) in the TSYP14 NEXUS Technical Challenge. Field nodes detect the chemical signature of a fire
start (pyrolysis gases, carbon monoxide, heat) and confirm it with a camera. They warn a central station over
LoRa radio, which alerts people by SMS within minutes, without any internet connection. Three AI models decide
whether a fire is starting, how dangerous the day is, and whether the camera sees flames.

---

## 1. The problem

Mediterranean forest fires start small: smouldering litter under pine trees, a spark in dry grass. They are
usually reported late, when smoke is already visible from far away, and they can restart after being declared
under control. In Bargou (August 2026) the fire restarted twice.

Existing tools do not close this gap at the forest edge:

- **Fire-weather indices** (FWI) say that a day is dangerous, not where a fire starts. On Tunisian data about
  41 % of maquis fires start on days with FWI below 40.
- **Satellites and watch towers** see a fire once the smoke column is large.
- **Commercial sensor networks** need internet, mains power or expensive gas cells.

PyroNet adds a local, offline layer: small solar-ready nodes that smell and watch the vegetation around them, and
raise an alert minutes after ignition, before the fire becomes visible from far away.

---

## 2. How PyroNet works

```
            FIELD NODE (forest edge)                                     CENTRAL NODE (station)
 ┌───────────────────────────────────────────────┐            ┌──────────────────────────────────────────────┐
 │ MQ-2, MQ-4, MQ-5  pyrolysis gases, VOC, smoke  │            │ SX1278 LoRa  ◄── ACK ──►  ESP32 #2            │
 │ MQ-7              carbon monoxide (smoulder)   │   LoRa     │  • event score, regional danger (FWI)        │
 │ BME280 + DHT11    temperature, humidity, VPD   │  433 MHz   │  • spread ellipse +30/+60 min, intensity     │
 │        │                                       │  28-byte   │  • SMS (SIM800L) + buzzer                    │
 │        ▼                                       │  frames    │  • Wi-Fi "PyroNet-NET" → Watchtower page     │
 │ ESP32 #1: baseline, cues, features, level      │ ─────────► │                                              │
 │        │ UART                                  │ 10/5/3 s   └──────────────────────────────────────────────┘
 │        ▼                                       │
 │ ESP32-CAM: plume-growth check, frames on Wi-Fi │──── Wi-Fi ─────► phone / laptop (live view on demand)
 └───────────────────────────────────────────────┘
          │ USB (RAW sensor lines)        ESP32-CAM frames (Wi-Fi /capture)
          ▼                                         ▼
   ┌──────────────────────────────────────────────────────────────────────┐
   │ PC PIPELINE (pc/pyronet_pc): features → gas model, fire CNN,           │
   │ danger model → fusion, level, event score → dashboard, logs           │
   └──────────────────────────────────────────────────────────────────────┘
```

Design principle: **Wi-Fi is for seeing, LoRa is for warning.** Every alert travels over LoRa and SMS; images
and the PC dashboard are an extra layer, and the alert path keeps working without them.

### Escalation levels (field node and PC)

| Level | Condition | LoRa period | Camera |
|---|---|---|---|
| 0 SENTINEL | no cue | 10 s | every 30 s |
| 1 WATCH | one cue | 10 s | every 30 s |
| 2 SUSPECTED | gas model above its threshold, or two gas sensors above threshold | 5 s | every 8 s |
| 3 FIRE | **two different cues** among GAS, CO, HEAT, CAM, held in 3 of the last 5 cycles (~6 s) | 3 s | every 8 s |

---

## 3. Hardware

| Node | Parts | Role | Power |
|---|---|---|---|
| Field node | ESP32 DevKit, SX1278 (433 MHz), MQ-2, MQ-4, MQ-5, MQ-7 (each through a 10 kΩ / 10 kΩ divider), BME280 (I2C), DHT11, ESP32-CAM | sense, compute features and level, send LoRa frames, take pictures | power bank 5 V (MQ heaters ≈ 650 mA, camera ≈ 250 mA) |
| Central node | ESP32 DevKit, SX1278, SIM800L V2.2, buzzer, ESP32-CAM | receive and acknowledge frames, score events, predict spread, send SMS, serve the Watchtower page | power bank 5 V on a 2 A port (SIM800L peaks at 2 A) |
| PC (demo) | any laptop, USB cable to the field node, Wi-Fi to PyroNet-NET | run the three AI models and the dashboard | — |

LoRa: 433 MHz, SF9, BW 125 kHz, CR 4/7, 28-byte frames with CRC-16, acknowledgement and up to 3 retries.
Wiring pin by pin: [`docs/PINOUT.md`](docs/PINOUT.md). Build and demo procedure with checkpoints:
[`docs/BUILD_GUIDE.md`](docs/BUILD_GUIDE.md). Production design (report): solar panel and 18650 cells, PMS7003
particle sensor, electrochemical CO cell, thermal array, enclosure with radiation shield.

---

## 4. From the air to an alert, step by step

1. **Sensing (every 2 s).** The field node reads the four MQ voltages, the BME280 (main temperature, humidity,
   pressure) and the DHT11 (backup and second heat point).
2. **Baseline.** After a 5-minute heater warm-up, each MQ sensor learns its clean-air level and noise over 60 s.
   Its alarm threshold is `max(3 σ, minimum step)`. A slow tracking keeps the baseline right while the air is quiet,
   and a CUSUM accumulates small persistent rises (smouldering under litter).
3. **Twelve features.** Gas deviations in multiples of each sensor's own threshold (largest, second largest, mean,
   number of sensors above threshold), 30-second changes, CUSUM, MQ-7 (CO) deviation and change, temperature rise,
   30-second changes of temperature and humidity.
4. **Gas risk model.** Gradient-boosted trees turn the 12 features into P(fire); `S_node = 100 × P(fire)`.
5. **Cues.** GAS (MQ-2/4/5, CUSUM drift or the gas model), CO (MQ-7), HEAT (+3 °C), CAM (camera).
6. **Decision.** Two different cues give FIRE; a gas alarm alone stays at SUSPECTED, which is what rejects lighter
   gas, alcohol or perfume. A level must hold in 3 of the last 5 cycles.
7. **Event score.** `S = 0.6 × S_node + 25 × P(fire day) + 15 × [corroboration]` (max 100): the same anomaly
   matters more on a dangerous day, and a second sensor or the camera confirms it.
8. **Alert.** LoRa frame to the central node, acknowledgement, SMS with direction and distance, buzzer, red
   Watchtower page with the spread ellipse at +30 and +60 min and the means needed (Byram intensity).

---

## 5. The AI models

### Three models, three questions

PyroNet has three trained models. Each one answers a different question, at a different moment, on a different
device.

| | Model 1: gas risk | Model 2: regional danger | Model 3: fire classifier (CNN) |
|---|---|---|---|
| Question | is something starting to burn **here, right now**? | is **today** a dangerous day? | does this **camera image** show flames? |
| Looks at | the air around the field node | the weather of the day | one camera frame |
| Runs on | field node ESP32, every 2 s | central node | PC for now (ESP32-CAM later) |
| Output | `P_gas` 0 to 1, `S_node = 100 × P_gas` | `P(fire day)` 0 to 1 and a danger class | `P(fire)` 0 to 1 |
| Role | **detects** the fire start (the core of the project) | says **how urgent** an alert is | **confirms** with the eye |

**How they work together, on one example.** Litter starts smouldering near a node on a hot, windy afternoon:

1. **Gas model:** CO and smoke gases rise, `P_gas` climbs; the node now has a GAS cue and a CO cue, two different
   kinds of evidence, so it declares **FIRE** and sends it over LoRa.
2. **Camera:** if it sees a growing plume or flames, a CAM cue confirms the alert.
3. **Danger model:** at the central node, today's weather gives a high `P(fire day)`.
4. **Event score:** `S = 0.6 × S_node + 25 × P(fire day) + 15 × [second cue]`; a high score sends an urgent SMS.

### Model 1: the gas risk model, step by step

Every 2 seconds the field node:

1. **Reads the sensors:** MQ-2, MQ-4, MQ-5 (smoke and pyrolysis gases), MQ-7 (carbon monoxide), BME280 and DHT11
   (temperature, humidity).
2. **Compares each gas with its own "normal".** At start-up, after a 5-minute heater warm-up, each sensor records
   60 s of clean air: its normal level (baseline) and its normal noise. Its alarm threshold is
   `θ = max(3 × noise, minimum step)`.
3. **Computes 12 features.** Every gas value is expressed as *how many times its own threshold it is above normal*:
   strongest sensor, second strongest, mean, how many sensors are above threshold, rise over 30 s, a slow-leak
   detector (CUSUM, for smouldering), CO on its own, temperature rise and 30-second changes of temperature and
   humidity.
4. **Runs the model:** 250 small decision trees turn the 12 features into `P_gas`, the probability that this air
   comes from a fire start.

**Why measure each gas against its own noise?** No public fire dataset uses MQ sensors. The training data come from
laboratory sensors that report ppm or raw counts, while an MQ sensor reports millivolts. Once every gas is expressed
as "3 times above my normal", a laboratory CO cell and our MQ-7 mean the same thing to the model. This is what lets a
model trained on laboratory sensors run on our MQ sensors. (Mathematically, the features do not change if a sensor's
output is multiplied by a gain or shifted by an offset, as long as the threshold is set by the noise; see the paper.)

**The model alone never declares a fire.** `P_gas ≥ 0.85` only raises the level to **SUSPECTED**. **FIRE** needs two
*different* cues (gas + CO, gas + heat, gas + camera...) held in 3 of the last 5 cycles. A lighter, alcohol or perfume
makes the gas model react, but brings no CO, heat or flame, so it can never reach FIRE.

**The node smells only the air around itself:** the fire must be close enough for its gases to reach the sensors.
That distance depends on wind and fire size and has not been measured outdoors yet; the laboratory fires were a few
metres from the sensors.

### Training once, running on the device

The prototype **never trains**. Training is done once, on a PC or Kaggle; the device only *uses* the finished model.

| | Training (done once) | Running (every 2 s on the ESP32) |
|---|---|---|
| Where | PC / Kaggle (`notebooks/`) | field node ESP32 |
| Uses | the public datasets, millions of samples | only the current 12 features |
| What happens | the algorithm **builds** the 250 trees | the ESP32 **walks through** the 250 finished trees |
| Time | minutes | microseconds |
| Result | the file `risk_model.h` | one number, `P_gas` |

Think of a chef writing a recipe book (training) and someone following a recipe (running). Each tree is a tiny
flowchart of at most 4 yes/no questions ("is CO above 2.1 times its threshold?"), and its answer adds a small number
to a score. The whole model is about 1,000 comparisons and 250 additions: on a 240 MHz ESP32 this takes microseconds,
while the sensors are read only every 2 seconds.

```c
for (int t = 0; t < 250; t++) {          // for each tree
  int n = RM_ROOT[t];
  while (n >= 0)                          // walk down: at most 4 questions
    n = (x[RM_FEAT[n]] <= RM_THR[n]) ? RM_LEFT[n] : RM_RIGHT[n];
  s += RM_LEAF[~n];                       // add the leaf's value
}
p = 1 / (1 + exp(-s));                    // the sum becomes a probability
```

**Why the node decides on its own instead of sending its data to a PC:**

1. **There is no PC, no internet and maybe no Wi-Fi at the forest edge.** If the decision depended on a PC, the alert
   would stop when the PC, the Wi-Fi or the power failed: exactly the fragile situation PyroNet is built for.
2. **LoRa carries decisions, not raw data.** A 28-byte frame every few seconds is enough for "level FIRE, score 92",
   not for streaming every sensor value to be analysed elsewhere.
3. **No delay and no single point of failure:** even if the central node is down, the field node knows locally that
   there is a fire.
4. **It costs nothing:** 34 kB of flash, microseconds per decision.

The **PC pipeline** (`pc/pyronet_pc`) is for demonstration and data collection: dashboard, camera CNN, logs. It
reads the **same** `risk_model.h`, so the PC and the ESP32 give identical answers. In a real deployment no PC is
needed. Rule of the project: *training is done once on a PC; devices only run small, fixed models; only verdicts
and numbers travel over LoRa.*

**Which data trains model 1** (training only; the prototype never reads these files):

| Dataset | Used for |
|---|---|
| Vorwerk, Indoor Fire Dataset with Distributed Multi-Sensor Nodes (EN54 test room) | real laboratory fires and nuisances |
| Vorwerk, same dataset, Industrial Hall | the same in a large hall, where smoke is diluted (harder) |
| Blattmann, Smoke Detection Dataset (Kaggle) | **clean air only**: what normal air looks like (its fire labels are not aligned with the gas signal, so they are not used) |

### Model 2 and model 3 in short

- **Regional danger model.** A logistic regression with four numbers:
  `P(fire day) = σ(−19.587 + 0.199 × FFMC + 0.074 × ISI + 0.170 × FWI)`, where FFMC is how dry the fine fuel is,
  ISI how fast a fire would spread (from wind and dryness) and FWI the overall fire danger index. The drier and
  windier, the higher the probability. Trained on 1,215 Algerian days; it does not detect fires, it says how much
  any alert should worry us.
- **Fire classifier (CNN).** A small neural network (MobileNetV2) that learned what flames look like from about 86,000
  labelled photos, compressed to 8-bit integers (631 kB) so it can fit on a microcontroller. An alarm needs 3
  consecutive frames above the threshold. It is weak on smoke, so the camera also runs a separate plume-growth check
  that needs no training.

### Model details and results

| | Gas risk model | Fire classifier (CNN) | Regional danger model |
|---|---|---|---|
| Question | does the air around the node carry the signature of a fire start? | does this camera frame show fire? | is today a day on which a fire starts and spreads easily? |
| Model | LightGBM gradient-boosted trees, 250 trees of depth ≤ 4, monotone in gas, CO and heat | MobileNetV2 (width 0.35), 96 × 96, full int8 | logistic regression on FFMC, ISI, FWI |
| Inputs | 12 sensor-independent features (section 4) | one RGB frame, resized 128 → 96 | Fire Weather Index codes of the day |
| Training data | Vorwerk et al. EN54 test room + Industrial Hall (wood, cable, candle, smouldering fires; ethanol, deodorant, hairspray, exhaust, welding nuisances; MOX H₂, VOC, CO cells); Blattmann SGP30 clean air | pyronet_v4: 85,953 images from D-Fire, FASDD (UAV and ground), Pyro-SDIS, HPWREN FIgLib, BoWFire | Abid, Algerian forest fires: 1,215 days, 2012–2021 (original UCI set included) |
| Validation | 5 folds grouped by experiment (28 independent fire experiments; the same fire seen by 9 nodes is never split) | splits by leakage group (camera site, near-duplicate cluster), test set never used for training | 5 folds; held-out region test when regions are available |
| Results | ROC-AUC **0.971**; **88 %** of fire episodes detected (222 / 252); **≈ 0.9 false alarms per node per 24 h** of clean air; precision 91 % at threshold 0.85 | fire ROC-AUC **0.976** (int8, test set); thresholds 0.22 (best F1) and 0.41 (90 % recall) | ROC-AUC **0.963** (FWI threshold alone 0.953); recall 0.90, precision 0.88 at threshold 0.486; all weights positive |
| Size | 34 kB of flash | 630,760 bytes | 4 numbers |
| Runs on | PC (this version); compiles into the field node | PC (this version); ESP32-CAM target | PC (this version); compiles into the central node |
| File | `models/gas/risk_model.h` | `ml/fire_classifier/deployed/pyronet_int8.tflite`, `pyronet_model.h` | `models/danger/danger_model.h` |

### Rules and physics (no training)

| Part | Method | Why not a trained model |
|---|---|---|
| Plume-growth check (ESP32-CAM) | 3 frames, 80 × 60 grayscale, background difference; SMOKE if the changed area grows ≥ 15 % and is not a global light change; bearing from the plume position | works without training data, rejects dust and light changes, complements the CNN on smoke |
| Fusion | two different cues for FIRE, 3 of the last 5 cycles | readable and verifiable by the jury and the civil protection |
| Event score | `S = 0.6 S_node + 25 P(fire day) + 15 [corroboration]` | the report chose an additive, explainable score |
| Spread and intensity | Canadian Fire Behaviour Prediction form (ISI from wind and FFMC, head rate per fuel, length-to-breadth ratio), Byram's fireline intensity | established physics; no labelled spread data for Bargou |

### Why these choices

- **Gas model: boosted trees on sensor-independent features.** No public dataset uses MQ sensors. Expressing every
  gas in multiples of its own noise level makes laboratory MOX data usable for MQ sensors. Monotone constraints
  (more gas or heat can never lower the risk) keep the model physically sensible after this transfer. Boosting
  gives a better boundary than a random forest for the same flash size and a real probability for `S_node`; a
  neural network would memorise the few dozen independent fire experiments.
- **CNN: MobileNetV2 0.35 int8.** The largest proven architecture that fits the ESP32-CAM (4 MB flash, PSRAM);
  EfficientNet-Lite and YOLO detectors do not fit this board.
- **Danger model: logistic regression on FWI codes.** The relation between fire-weather codes and fire days is
  almost monotone; four numbers are enough, extrapolate safely and give a calibrated probability. Raw temperature
  and humidity are already inside the codes and gave physically wrong signs when added again.

---

## 6. Repository layout

```
firmware/
  field_node/      field_node.ino, pyronet_frame.h, risk_model.h       ESP32 #1 (sensors, LoRa, RAW + FEAT lines)
  central_node/    central_node.ino, pyronet_frame.h, danger_model.h   ESP32 #2 (LoRa, SMS, Watchtower page)
  cam_side/        cam_side.ino                                         ESP32-CAM (plume check, /capture, stream)
  cnn/             pyronet_cnn.h                                        on-device pre/post-processing of the CNN
  tests/           single-sensor test sketches
models/
  gas/             risk_model.h, risk_model_lgbm.txt, risk_model_meta.json
  danger/          danger_model.h
ml/fire_classifier/  CNN training, export and live-test code; deployed/ = pyronet_int8.tflite, deployed.json, pyronet_model.h
ml/data_tools/       dataset download and build scripts of the CNN
notebooks/         1_gas_risk_model, 2_danger_model, 3_fire_camera_adaptation (Kaggle)
pc/pyronet_pc/     PC pipeline: features, models, fusion, dashboard, serial / replay / simulator sources
tests/             pytest suite and reference data
tools/             collect_serial.py (labelled gas recordings), pc_viewer.py (photos over USB)
docs/              documentation, build guide, pinout, training guide, test scenarios, Watchtower specs
```

---

## 7. Quick start without hardware

Python 3.10–3.12.

```bash
git clone <this repository> && cd PyroNet
python -m venv .venv
# Windows: .venv\Scripts\activate      Linux / macOS: source .venv/bin/activate
pip install -r requirements.txt
cd pc
python -m pyronet_pc --simulate smoulder
```

The browser opens the dashboard. A simulated field node learns its 60-second baseline, then a smouldering fire
starts: the gas model rises, the CO and heat cues appear, and the level goes WATCH → SUSPECTED → **FIRE**.

| Scenario | Expected result |
|---|---|
| `--simulate smoulder` | FIRE (GAS + CO, then HEAT) |
| `--simulate flame` | FIRE within seconds |
| `--simulate lighter` | SUSPECTED, never FIRE (butane: MQ-2 and MQ-5 only) |
| `--simulate alcohol` | SUSPECTED, never FIRE (ethanol, no CO, no heat) |
| `--simulate clean` | SENTINEL |

`--speed 10` (default) runs ten times faster than real time. With the camera model (needs TensorFlow):

```bash
pip install -r requirements-cnn.txt
python -m pyronet_pc --simulate smoulder --camera-folder path/to/images
```

---

## 8. With the real prototype

### 8.1 Flash the boards (Arduino IDE 2.x)

1. Boards Manager: **esp32 by Espressif** (3.x). Library Manager: **RadioLib**, **DHT sensor library**,
   **Adafruit BME280 Library** (accept the dependencies).
2. Field node (ESP32 Dev Module): `firmware/field_node/field_node.ino`. Boot line:
   `[MODEL] local risk: gradient-boosted trees (risk_model.h)`.
3. Central node: `firmware/central_node/central_node.ino`, after setting `ALERT_NUMBERS[]`. The Watchtower page
   (Wi-Fi `PyroNet-NET`, password `pyronet123`, http://192.168.4.1) shows `P(fire day)` next to the danger class.
4. ESP32-CAM (AI Thinker): `firmware/cam_side/cam_side.ino`.

### 8.2 Run the PC pipeline

1. Connect the field node to the PC with USB and close the Arduino Serial Monitor.
2. Connect the PC to the Wi-Fi **PyroNet-NET**. The camera address is printed by the field node at boot
   (`[CAM] online. Live view: http://192.168.4.x/`) and listed on the Watchtower page.
3. Run:

```bash
cd pc
python -m pyronet_pc --serial COM5 --camera http://192.168.4.3 --ffmc 90 --fwi 30 --wind 20
```

`COM5` on Windows (Device Manager → Ports), `/dev/ttyUSB0` on Linux. FFMC, FWI and wind come from the daily
forecast and can be changed on the dashboard.

The PC waits for the node's warm-up (5 min after power-up) and baseline (60 s), like the node, then decides every
2 s. Every line from the node is saved to `logs/serial_<date>.txt`, every decision to `logs/decisions_<date>.csv`.
Replay a recorded session:

```bash
python -m pyronet_pc --replay ../logs/serial_20261209_101500.txt
```

With an older firmware that does not send `RAW` lines, the PC uses the node's own `FEAT` lines. When both are
present, the dashboard shows the difference between the node's and the PC's features (close to 0).

### 8.3 Dashboard (http://127.0.0.1:8080)

Level banner (green SENTINEL, yellow WATCH, orange SUSPECTED, red FIRE), event score, active cues, gas model and
camera probabilities with a 15-minute chart, regional danger with a form for FFMC / FWI / wind, live camera frame,
raw sensor values and the 12 features, list of FIRE alerts.

The **1 / 2 / 3** buttons (or keys) label the current camera frame as clear / smoke / fire and save it to
`data/raw/live_captures/<camera>/<date>/`, the format read by notebook 3 to adapt the CNN to the ESP32-CAM.

---

## 9. Testing

```bash
pip install -r requirements-cnn.txt     # or requirements.txt to skip the CNN tests
python -m pytest -q
```

| Test file | What it proves |
|---|---|
| `tests/test_features.py` | the PC computes exactly the same 12 features as the field node firmware (reference produced by compiling the firmware code; difference 0) |
| `tests/test_models.py` | the PC gas and danger models give the same probabilities as the C headers flashed on the boards (difference < 1e-5 on 3,000 and 500 inputs); more gas or worse fire weather never lowers the risk; the headers compile with gcc |
| `tests/test_fire_cnn.py` | the deployed int8 CNN loads, its quantisation equals the constants of `firmware/cnn/pyronet_cnn.h`, outputs are probabilities |
| `tests/test_scenarios.py` | end to end: smouldering and flame reach FIRE, lighter gas and alcohol never do, clean air stays quiet |

**Bench tests with the prototype** ([`docs/TEST_SCENARIOS.md`](docs/TEST_SCENARIOS.md), safety rules included):
smouldering cotton or dry pine needles next to the node (expected FIRE with GAS + CO), lighter gas alone (expected
SUSPECTED, no FIRE), hair dryer on the sensors (WATCH, HEAT only). The decisions log fills the results table.

---

## 10. Training and retraining (Kaggle)

| Notebook | Data | Output | Put it in |
|---|---|---|---|
| `notebooks/1_gas_risk_model.ipynb` | Vorwerk EN54 + Industrial Hall (Mendeley), Blattmann (Kaggle); optional: own recordings from `tools/collect_serial.py` | `risk_model.h`, `risk_model_lgbm.txt`, `risk_model_meta.json` | `models/gas/` and `firmware/field_node/` |
| `notebooks/2_danger_model.ipynb` | Algerian forest fires (UCI 547 + extended set, Mendeley) | `danger_model.h`, `danger_model_meta.json` | `models/danger/` and `firmware/central_node/` |
| `notebooks/3_fire_camera_adaptation.ipynb` | public fire / no-fire images + ESP32-CAM frames labelled on the dashboard | `pyronet_model.h`, `pyronet_int8.tflite`, thresholds | `ml/fire_classifier/deployed/` |

On Kaggle: File → Import Notebook, Internet **On** (GPU only for notebook 3), Run All. Step-by-step instructions:
[`docs/TRAINING_GUIDE.md`](docs/TRAINING_GUIDE.md). Method and datasets of the gas and danger models:
[`docs/PREDICTION_MODEL_GUIDE.md`](docs/PREDICTION_MODEL_GUIDE.md). The original CNN training code and dataset
provenance are in `ml/fire_classifier/` and [`docs/fire_classifier/`](docs/fire_classifier/).

---

## 11. Results and limits

| Model | Key result | Limit |
|---|---|---|
| Gas risk model | ROC-AUC 0.971, 88 % of fires detected, ≈ 0.9 false alarms / node / 24 h | trained on indoor laboratory fires with other metal-oxide sensors; median detection 10.8 min after the start of the slow EN54 test fires; 48 % of nuisance episodes raise the gas alarm (they stay at SUSPECTED without a second cue) |
| Fire classifier | fire ROC-AUC 0.976 (int8) | not yet evaluated on ESP32-CAM frames; smoke output not used (weak on unseen tower sites) |
| Danger model | ROC-AUC 0.963, recall 0.90 | Algerian labels; a Tunisian set is still to build |
| System | detection, LoRa, SMS and Watchtower work offline | in this version the models run on a PC; outdoor field tests still to do |

Bench evidence: the MQ-7 detected smouldering cotton in 3 s (+133 mV, +54 % above baseline); butane alone raises
MQ-2 and MQ-5 without CO or heat and stays below FIRE.

---

## 12. Status and roadmap

| Done | Next |
|---|---|
| field and central firmware, LoRa with acknowledgement, SMS, Watchtower page, plume check on the camera | run the CNN on the ESP32-CAM itself (esp-tflite-micro; `firmware/cnn/pyronet_cnn.h` ready) |
| three trained and validated models; PC pipeline with dashboard; test suite | adapt the gas model and the CNN with our own recordings (notebooks 1 and 3) |
| models compile into the boards (`risk_model.h`, `danger_model.h`) | outdoor vegetation gas data (BME688, Mediterranean fuels); Tunisian danger data (NASA FIRMS × ERA5) |
| spread ellipse and fireline intensity on the central node | priority between fires and routes; thumbnails over LoRa; solar power, enclosure, field test in Bargou |

---

## 13. Team and credits

Team PyroNet, TSYP14 NEXUS Technical Challenge. Fire classifier training and data pipeline (`ml/fire_classifier/`,
`ml/data_tools/`, `docs/fire_classifier/`): Oussama Ben Henia.

**Datasets**

| Dataset | Use | Source | Licence |
|---|---|---|---|
| Vorwerk et al., Indoor Fire Dataset with Distributed Multi-Sensor Nodes (EN54 test room; Industrial Hall) | gas risk model | Mendeley Data, DOI 10.17632/npk2zcm85h, 10.17632/yghykzm4km | CC BY 4.0 |
| Blattmann, Smoke Detection Dataset | gas risk model (clean air) | Kaggle | public |
| Abid, Algerian Forest Fires; The extended Algerian forest fires dataset | danger model | UCI 547, DOI 10.24432/C5KW4N; Mendeley, DOI 10.17632/8rkd9cdgs5.1 | CC BY 4.0 |
| D-Fire, FASDD, Pyro-SDIS, HPWREN FIgLib, BoWFire | fire classifier | see `docs/fire_classifier/DATASETS.md` | CC0, CC BY-SA 4.0, Apache-2.0, CC BY-NC 4.0, Creative Commons |

Methods: Canadian Fire Weather Index and Fire Behaviour Prediction systems, Byram's fireline intensity,
Rothermel's spread model.
