# PyroNet

**Predict. Detect. Alert. Guide.** Early detection of forest fires at the forest edge, designed for Jebel Bargou
(Siliana, Tunisia). TSYP14 NEXUS Technical Challenge.

A field node smells the air (4 MQ gas sensors, BME280, DHT11) and watches the forest (ESP32-CAM). It sends its readings
to a central node over LoRa, which can warn people by SMS without internet. Three AI models decide whether a fire is
starting:

| Model | Question it answers | Trained on | Result (data never seen in training) |
|---|---|---|---|
| **Gas risk model** (gradient-boosted trees, 12 features) | does the air around the node carry the signature of a fire start? | Vorwerk EN54 + Industrial Hall fire and nuisance experiments (MOX H₂, VOC, CO), Blattmann clean air | ROC-AUC **0.971**; 88 % of fire episodes detected; ≈ 0.9 false alarms per node per 24 h |
| **Fire classifier** (MobileNetV2 0.35, int8) | does this camera frame show fire? | D-Fire, FASDD, Pyro-SDIS, HPWREN FIgLib, BoWFire (≈ 86 k images) | fire ROC-AUC **0.976** (int8, test set) |
| **Regional danger model** (logistic regression on FFMC, ISI, FWI) | is today a day on which a fire starts and spreads easily? | Algerian forest fires, 1,215 days, 2012–2021 | ROC-AUC **0.963** (5-fold); all weights physically positive |

They are combined with readable rules and physics: two **different** cues are needed for FIRE (gas + CO, heat or
camera), and an event score `S = 0.6·S_node + 25·P(fire day) + 15·[corroboration]` ranks the alert.

**In this version the models run on a PC.** The field node streams its raw sensor values over USB, the ESP32-CAM
serves frames over Wi-Fi, and the PC computes the features, runs the three models, fuses them and shows a live
dashboard. The same model files also compile into the boards (`risk_model.h`, `danger_model.h`), so moving inference
back on-device (TinyML) is a firmware step, not a retraining step.

```
 FIELD NODE (ESP32 #1)                    PC  (pc/pyronet_pc)                              CENTRAL NODE (ESP32 #2)
 MQ-2/4/5/7, BME280, DHT11  ──USB──►  features (exact port of the firmware)                LoRa receiver + ACK
   RAW,<ms>,<mV x4>,<T>,<RH>...        ├─ gas risk model      P(fire)                       event score, danger, spread
                                       ├─ danger model        P(fire day)  ◄── FFMC, FWI     SMS (SIM800L) + buzzer
 ESP32-CAM  ──Wi-Fi /capture──►        ├─ fire CNN            P(fire) per frame             Watchtower page (Wi-Fi AP)
                                       └─ fusion: cues, level (3 of 5 cycles), event score        ▲
                                          dashboard http://127.0.0.1:8080, logs                   │ LoRa 433 MHz
 FIELD NODE ───────────────────────────────────────────────────────────────────────────────────┘ (alerts, always on)
```

---

## Repository layout

```
firmware/
  field_node/      field_node.ino, pyronet_frame.h, risk_model.h       ESP32 #1 (sensors, LoRa, RAW + FEAT lines)
  central_node/    central_node.ino, pyronet_frame.h, danger_model.h   ESP32 #2 (LoRa, SMS, Watchtower page)
  cam_side/        cam_side.ino                                         ESP32-CAM (plume check, /capture, stream)
  cnn/             pyronet_cnn.h                                        on-device pre/post-processing of the CNN
  tests/           single-sensor test sketches
models/
  gas/             risk_model.h (the model), risk_model_lgbm.txt, risk_model_meta.json
  danger/          danger_model.h
ml/fire_classifier/  training, export and live-test code of the CNN; deployed/ = pyronet_int8.tflite, deployed.json, pyronet_model.h
ml/data_tools/       dataset download and build scripts of the CNN
notebooks/         1_gas_risk_model, 2_danger_model, 3_fire_camera_adaptation (Kaggle)
pc/pyronet_pc/     the PC pipeline (features, models, fusion, dashboard, serial / replay / simulator)
tests/             pytest suite (PC = firmware = C headers) + reference data
tools/             collect_serial.py (labelled gas recordings), pc_viewer.py (photos over USB)
docs/              full documentation, build guide, pinout, training guide, test scenarios, Watchtower specs
```

---

## 1. Quick start without hardware (5 minutes)

Python 3.10–3.12.

```bash
git clone <this repository> && cd PyroNet
python -m venv .venv
# Windows: .venv\Scripts\activate      Linux / macOS: source .venv/bin/activate
pip install -r requirements.txt
cd pc
python -m pyronet_pc --simulate smoulder
```

The browser opens the dashboard. A simulated field node warms up for 60 s (clean-air baseline), then a smouldering
fire starts: the gas model rises, CO and heat cues appear, the level goes WATCH → SUSPECTED → **FIRE**.

Other scenarios: `--simulate flame`, `--simulate lighter` and `--simulate alcohol` (nuisances: they must stop at
SUSPECTED, never FIRE), `--simulate clean`. `--speed 10` (default) runs ten times faster than real time.

With the camera model as well (needs TensorFlow):

```bash
pip install -r requirements-cnn.txt
python -m pyronet_pc --simulate smoulder --camera-folder path/to/images
```

---

## 2. With the real prototype

### 2.1 Flash the boards (Arduino IDE 2.x)

1. Boards Manager: **esp32 by Espressif** (3.x). Library Manager: **RadioLib**, **DHT sensor library**,
   **Adafruit BME280 Library** (accept the dependencies).
2. Field node (ESP32 Dev Module): open `firmware/field_node/field_node.ino` and upload. At boot:
   `[MODEL] local risk: gradient-boosted trees (risk_model.h)`.
3. Central node: `firmware/central_node/central_node.ino` (set `ALERT_NUMBERS[]` first). The Watchtower page
   (Wi-Fi `PyroNet-NET`, http://192.168.4.1) shows `P(fire day)` next to the danger class.
4. ESP32-CAM (AI Thinker): `firmware/cam_side/cam_side.ino`.

Wiring, power and checkpoints: `docs/BUILD_GUIDE.md` and `docs/PINOUT.md`.

### 2.2 Run the PC pipeline

1. Connect the field node to the PC with USB. Close the Arduino Serial Monitor (only one program can use the port).
2. Connect the PC to the Wi-Fi **PyroNet-NET** (password `pyronet123`) to reach the camera. Its address is printed
   by the field node at boot (`[CAM] online. Live view: http://192.168.4.x/`) and listed on the Watchtower page.
3. Run:

```bash
cd pc
python -m pyronet_pc --serial COM5 --camera http://192.168.4.3 --ffmc 90 --fwi 30 --wind 20
```

`COM5` on Windows (Device Manager → Ports), `/dev/ttyUSB0` on Linux. FFMC, FWI and wind come from the daily forecast
and can be changed on the dashboard.

The PC waits for the node's warm-up (5 min after its power-up) and baseline (60 s), exactly like the node, then
decides every 2 s. Everything the node sends is saved to `logs/serial_<date>.txt`, every decision to
`logs/decisions_<date>.csv`. A recorded session can be replayed:

```bash
python -m pyronet_pc --replay ../logs/serial_20261209_101500.txt
```

If the node still runs a firmware without the `RAW` line, the PC uses the node's own feature lines (`FEAT`) instead.
When both are present, the dashboard shows the difference between the node's and the PC's features (it should be
close to 0).

### 2.3 What the dashboard shows

Level banner (green SENTINEL, yellow WATCH, orange SUSPECTED, red FIRE), event score, active cues, gas model and
camera probabilities with a 15-minute chart, regional danger (form to change FFMC / FWI / wind), the live camera
frame, raw sensor values and the 12 features, and the list of FIRE alerts.

The **1 / 2 / 3** buttons (or keys) label the current camera frame as clear / smoke / fire and save it to
`data/raw/live_captures/<camera>/<date>/`, the format used by notebook 3 to adapt the CNN to the ESP32-CAM.

---

## 3. Testing the models

```bash
pip install -r requirements-cnn.txt     # or requirements.txt to skip the CNN tests
python -m pytest -q
```

| Test | What it proves |
|---|---|
| `test_features.py` | the PC computes **exactly** the same 12 features as the field node firmware (reference produced by compiling the firmware code; difference 0) |
| `test_models.py` | the PC gas model and danger model give the same probabilities as the C headers flashed on the boards (difference < 1e-5 on 3,000 and 500 inputs); more gas or worse fire weather never lowers the risk; the headers compile with gcc |
| `test_fire_cnn.py` | the deployed int8 CNN loads, its quantisation equals the constants of `pyronet_cnn.h`, outputs are probabilities |
| `test_scenarios.py` | end to end: smouldering and flame reach FIRE, lighter gas and alcohol never do, clean air stays quiet |

Model quality on real data is measured in the notebooks (grouped cross-validation on experiments, regions or folds
never used for training); see the results table at the top and `docs/PREDICTION_MODEL_GUIDE.md`.

**Bench test with the prototype** (`docs/TEST_SCENARIOS.md`, safety rules included): run the PC pipeline, then
smouldering cotton or dry pine needles next to the node (expected FIRE with GAS + CO), lighter gas alone (expected
SUSPECTED, no FIRE), hair dryer on the sensors (WATCH, HEAT only). Fill the results table with the decisions log.

---

## 4. Training and retraining (Kaggle)

| Notebook | Data | Output | When to re-run |
|---|---|---|---|
| `notebooks/1_gas_risk_model.ipynb` | Vorwerk EN54 + Industrial Hall (Mendeley, CC BY 4.0), Blattmann (Kaggle); optional: our recordings | `risk_model.h` → `models/gas/` and `firmware/field_node/` | after recording bench sessions with `tools/collect_serial.py` (section 11 adapts the model to our MQ sensors) |
| `notebooks/2_danger_model.ipynb` | Algerian forest fires (UCI 547 + extended, Mendeley) | `danger_model.h` → `models/danger/` and `firmware/central_node/` | when Tunisian fire-weather data is added |
| `notebooks/3_fire_camera_adaptation.ipynb` | public fire / no-fire images + ESP32-CAM frames labelled on the dashboard | `pyronet_model.h`, `pyronet_int8.tflite`, thresholds | after collecting 300–500 labelled ESP32-CAM frames (GPU) |

Kaggle: Import Notebook, Internet **On**, Run All. Step-by-step instructions: `docs/TRAINING_GUIDE.md`.
The original training code of the CNN (86 k images) is in `ml/fire_classifier/` with its dataset documentation in
`docs/fire_classifier/`.

---

## 5. Status and next steps

| Done | Next |
|---|---|
| field and central firmware, LoRa with ACK, SMS, Watchtower page, plume check on the camera | CNN running on the ESP32-CAM itself (esp-tflite-micro, `firmware/cnn/pyronet_cnn.h` ready) |
| three trained and validated models, PC pipeline with dashboard, tests | adapt the gas model and the CNN with our own recordings (notebooks 1 and 3) |
| models compile into the boards (`risk_model.h`, `danger_model.h`) | outdoor vegetation gas data (BME688, Mediterranean fuels), Tunisian danger data (FIRMS × ERA5) |
| spread ellipse and fireline intensity on the central node | priority between fires and routes; solar power, enclosure, field test |

Limits to keep in mind: the gas model was trained on indoor laboratory fires with other metal-oxide sensors (the
features are sensor-independent, but the field response of MQ sensors must still be checked); the danger labels are
Algerian; the CNN has not yet been evaluated on ESP32-CAM frames.

---

## Credits and data

Team PyroNet, TSYP14 NEXUS Technical Challenge. Fire classifier training and data pipeline (`ml/fire_classifier/`,
`ml/data_tools/`, `docs/fire_classifier/`): Oussama Ben Henia.

Datasets: Vorwerk et al., *Indoor Fire Dataset with Distributed Multi-Sensor Nodes* (Mendeley, DOI 10.17632/npk2zcm85h,
10.17632/yghykzm4km, CC BY 4.0); Blattmann, *Smoke Detection Dataset* (Kaggle); Abid, *Algerian Forest Fires*
(UCI 547, DOI 10.24432/C5KW4N, CC BY 4.0) and *The extended Algerian forest fires dataset* (Mendeley,
DOI 10.17632/8rkd9cdgs5.1, CC BY 4.0); fire images: see `docs/fire_classifier/DATASETS.md`.
Methods: Canadian Fire Weather Index and Fire Behaviour Prediction systems, Byram's fireline intensity.
