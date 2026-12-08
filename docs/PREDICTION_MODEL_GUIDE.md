# PyroNet — How to build the prediction model

This guide explains, step by step, how to build the model that tells PyroNet that **a fire is about
to start or has just started**, from the air measured by the field node, and the model that tells it
that **today is a dangerous day**, from the weather. It answers four questions: what exactly is
predicted, from which data, with which model, and how it gets onto the ESP32.

Code: `notebooks/1_gas_risk_model.ipynb` (local risk, runs on Kaggle), `tools/collect_serial.py` (bench recordings) and `ml/danger_model/` (regional danger).
Firmware hook: `field_node/field_node.ino` (feature vector, `FEAT` log lines, automatic use of `risk_model.h`).

---

## 1. What "prediction" means in PyroNet: two horizons, two models

| | **Regional danger** | **Local risk (the node's model)** |
|---|---|---|
| Question | "Is today a day on which a fire would start and spread easily?" | "Is something starting to burn **here**, right now, before visible flames?" |
| Horizon | hours to days ahead | minutes ahead of visible fire |
| Inputs | weather: temperature, humidity, wind, rain → FWI codes (+ the nodes' T/RH/VPD) | the **air composition** around the node: VOC / pyrolysis gases, CO, heat, humidity drop |
| Where it runs | central node | **field node ESP32** |
| Model | FWI equations (+ optional small classifier calibrated on North-African data) | **Gradient-boosted trees** (LightGBM, 250 trees of depth ≤ 4, monotone) + CUSUM safety net |
| Output | danger class, `FWI` term of the event score | `S_node` 0–100 (probability of the fire class) |

So the short answer to "the sensors detect some air components and the model on the ESP tells us a
potential fire will happen?" is **yes, with one precision**: the air model sees the **chemical
signature of pyrolysis** — heated vegetation releases VOCs, CO and fine aerosols **minutes before**
it bursts into flame (report §3.5.2). It does not forecast a fire days ahead; that is the job of the
regional danger model. Together they give: *danger is high today* (weather) **and** *the air at node 3
looks like smouldering litter* (sensors) → strong, early alert.

---

## 2. Which data

### 2.1 There is no public dataset with our exact sensors in a forest
The local model reads **MQ-2/4/5/7 voltages + BME280/DHT11**. Metal-oxide sensors respond very
differently from one model to another, so a model trained on another sensor's **raw values** does
not transfer. The solution used here is to train on **sensor-agnostic features**: every gas value is
expressed in multiples of that channel's own alarm threshold (3 σ of its clean-air noise) and the
channels are summarised by order statistics (largest, second largest, mean, count above threshold).
These numbers mean the same thing for an MQ-2 in millivolts, an SGP30 in raw ticks or an
electrochemical CO cell in ppm, so the model can be **pre-trained on public laboratory fire data and
then adapted with a small amount of our own recordings**.

### 2.2 Public datasets (closest to our case first)

| Dataset | What it contains | Why it is useful for us | Licence / link |
|---|---|---|---|
| **Dataset Smoke Detection — BME688/BME690, Mediterranean vegetation** (Univ. Cagliari, 2026) | 131,370 annotated samples (~51.6 h), 5 outdoor nodes ~100 m from controlled burns of **olive and pine trees, Mediterranean scrub and pine needles**, 17 heater profiles | The closest public data to Jebel Bargou fuels and to an outdoor metal-oxide node: shows how much MOX signal remains at distance, under wind | CC BY 4.0 — Mendeley Data, doi 10.17632/48j7mm8k56.1 |
| **Indoor Fire Dataset with Distributed Multi-Sensor Nodes** (EN54 test room; industrial hall; small chamber) | Wood, candle, cable, cotton fires **and nuisances**: fog machine, deodorant, ethanol, CO release, exhaust gas, green waste, welding, cutting; CO, H₂, VOC, PM, T, RH | The best public source of **nuisance** scenarios: design features that separate fire from exhaust / ethanol | Mendeley Data: doi 10.17632/npk2zcm85h.2 (EN54 room), 10.17632/yghykzm4km.1 (industrial hall), 10.17632/m85f9h6g9j.1 (small chamber) |
| **Smoldering fires, gas-sensor array** (Solórzano et al., Minimax / UB / UPC) | EN-54 smouldering fires, plastic and cable fires, nuisances (cleaners, air fresheners), standard fire room + reduced-scale chamber | Reference work on **smouldering detection with gas sensors** (our main scenario) | Zenodo record 5643075; paper: *Sensors & Actuators B* 352 (2022) 130961 |
| **Smoke Detection Dataset** (S. Blattmann, Kaggle) | ~62k rows at 1 Hz: T, RH, TVOC, eCO₂, raw H₂, raw ethanol, pressure, PM; includes **wood-burning** and outdoor sessions; fire-alarm label | Same kind of variables as BME280 + MOX; good for a first feature/model prototype on a PC | Kaggle "Smoke Detection Dataset" |
| **Algerian Forest Fires** (Abid, UCI 547) | 244 days (June–Sept. 2012), Bejaia + Sidi Bel-Abbes: noon T, RH, wind, rain, **FWI codes**, fire / not fire | **Regional danger** model, same Mediterranean North-African climate as northern Tunisia | CC BY 4.0, doi 10.24432/C5KW4N |
| **Extended Algerian Forest Fires** (Abid, 2026) | 1,215 days, 9 Algerian regions, 2012 / 2017 / 2021 | More regions and years for the danger model | Mendeley Data, doi 10.17632/8rkd9cdgs5.1 |
| **NASA FIRMS** (MODIS / VIIRS active fires) + historical weather (ERA5 / Open-Meteo) | Satellite fire detections worldwide since 2000 (VIIRS 375 m since 2012) | Build a **Tunisian** danger dataset: fire days per area (FIRMS) × daily weather → FWI | NASA open data policy (acknowledge FIRMS) |

### 2.3 Which datasets the notebook uses

| Role | Dataset | Why |
|---|---|---|
| **Main training data** (fires and nuisances) | Vorwerk EN54 test room (+ optional Industrial Hall) | real wood, cable, candle and smouldering fires, and ethanol / deodorant / hairspray (hall: exhaust, green waste, welding...) nuisances, measured by MOX H₂, VOC and CO sensors at 9 node positions |
| **Clean-air data** | Blattmann (Kaggle) | SGP30 metal-oxide signals in normal indoor / outdoor air. Its `Fire Alarm` label is session-level and not aligned with the gas response (checked in the notebook), so it is used only as background |
| **Adaptation** (optional, recommended) | our bench recordings | teaches the MQ-specific response with 60 extra trees on top of the pre-trained model |

The Vorwerk CSV files are on Mendeley Data (CC BY 4.0); the notebook downloads them itself when
Kaggle internet access is on. The Cagliari BME688 dataset (Mediterranean vegetation) would be the
best match for our fuels, but its heater-profile format needs its own loader; it is the next source
to add.

### 2.4 Our own recordings (adaptation and final check)
Recorded with the real field node, following `TEST_SCENARIOS.md`, with `collect_serial.py`.

| Class | Scenarios | Minimum target |
|---|---|---|
| **fire** | S1 heated pine needles / dry leaves (no flame), S2 smouldering litter / cotton, S3 small flame on dry grass, S4 re-ignition | ≥ 5 sessions |
| **nuisance** | F1 lighter / butane gas, F2 alcohol / sanitizer, F3 hair dryer, F4 steam, F5 draught, F6 exhaust | ≥ 5 sessions |
| **clean** | background between scenarios, plus long recordings | ≥ 1 h in total |

Rules that make the data trustworthy:
- **Warm the MQ sensors ≥ 15 min** (ideally 24–48 h burn-in once) and wait for the end of calibration (`calibrating = 0`) before labelling.
- **One session = one scenario**, started with `s <scenario>`. Sessions are the unit of validation: the script never puts the same session in training and test.
- **Label the stimulus, not the sensor reaction:** press `f` when heating / ignition starts, `c` when the source is removed *and* readings are back near baseline; use `x` for the messy minutes in between.
- Vary **distance** (5, 15, 30 cm), **airflow** (still, gentle breeze) and **fuel quantity**, so the model does not learn one exact setting.
- Use **pine needles, dry grass, olive / scrub leaves** (Bargou fuels) as well as cotton; cotton alone teaches the wrong chemistry.
- Safety: outdoors or window open, metal tray, water ready, small quantities (see `TEST_SCENARIOS.md`).

---

## 3. Features (computed on the ESP32 and replayed in the notebook)

The firmware computes **12 features** every 2 s, feeds them to the model and prints them as a
`FEAT,...` line. The notebook contains a step-by-step replay of the same firmware loop (smoothing
0.4, 60 s baseline, 3 σ threshold, CUSUM, slow baseline tracking, 30 s history), applied to the
public datasets. A host test compared the C code extracted from `field_node.ino` with the notebook
function on the same signal: identical to 2e-4.

| # | Name | Meaning |
|---|---|---|
| 0 | `gas_max` | largest gas deviation ÷ threshold (1 = at the alarm threshold) |
| 1 | `gas_2nd` | second largest deviation ÷ threshold: several gases together = combustion |
| 2 | `gas_mean` | mean deviation ÷ threshold |
| 3 | `gas_n_over` | number of MQ channels above their threshold |
| 4 | `rise_max` | largest 30 s change ÷ threshold (fast rise) |
| 5 | `rise_mean` | mean 30 s change ÷ threshold |
| 6 | `cusum_max` | largest CUSUM ÷ (10 × threshold): slow, persistent rise (smouldering) |
| 7 | `t_rise` | °C above the baseline (largest of BME280 / DHT11, ≥ 0) |
| 8 | `dt30` | temperature change in 30 s |
| 9 | `drh30` | RH change in 30 s |
| 10 | `co_dev` | MQ-7 (CO) deviation ÷ threshold: CO is the main marker of smouldering |
| 11 | `co_rise` | MQ-7 30 s change ÷ threshold |

Removed from the model on purpose: absolute RH, absolute temperature and VPD (they describe the
place and the climate, and laboratory values are far from a Tunisian forest; they stay in the FWI /
danger part) and the camera probability (fused separately by the cue logic, and absent from the
public data).

---

## 4. Model choice: gradient-boosted trees (LightGBM) instead of the Random Forest

| Criterion | Random Forest (first prototype) | Gradient-boosted trees (now) |
|---|---|---|
| Accuracy per kB of flash | many deep, independent trees | 250 shallow trees that correct each other: better boundary, ~25 kB |
| Transfer laboratory → MQ | can learn any shape, including sensor-specific quirks | **monotone constraints**: P(fire) can only increase with gas and heat, a physical prior that survives the sensor change |
| Output | vote fraction (coarse) | logistic probability → `S_node = 100 × P(fire)` |
| Further training | retrain from scratch | **add trees** fitted on our recordings, keeping the pre-trained ones |

A neural network (1D-CNN, LSTM) was not chosen: the public data contain a few dozen independent
experiments sampled thousands of times, which is enough for regularised trees on engineered features
but would let a network memorise the experiments. The report's Table 3.3 (Random Forest best on
Tunisian *fire-occurrence* data) concerns the regional danger problem, not the gas signature.

Final parameters (no search in the notebook): 250 rounds, learning rate 0.05, 12 leaves, depth 4,
`min_data_in_leaf` 400, feature / bagging fraction 0.8 / 0.7, L2 2.0, no class weights,
monotone + on the gas, CO and heat features. Validation: 5 folds grouped by experiment
(the same fire seen by 9 nodes is never split), threshold = lowest value giving ≤ 1 false alarm per
node per 24 h of clean air, then the
node's "3 of 5 cycles" filter to count detected fires, latency, nuisance alarms and false alarms per
hour.

**Results of the deployed model** (Kaggle run of 8 Dec 2026, EN54 test room + Industrial Hall +
Blattmann clean air: 4,562 episodes, 2.25 M samples of 2 s, 28 independent fire experiments,
5 folds grouped by experiment, every score computed on experiments unseen in training):

| Metric | Value | How to read it |
|---|---|---|
| ROC-AUC (out-of-fold) | **0.971** | ranks a fire sample above a non-fire sample 97 % of the time |
| PR-AUC | 0.872 | quality of the fire alarms across all thresholds |
| Selected threshold | **0.85** | lowest value with ≤ 1 false alarm per node per 24 h of clean air |
| Fire episodes detected | **222 / 252 = 88 %** | one episode = one fire seen from one node position |
| Median detection time | 10.8 min | from the start of the EN54 test fire (slow heating-coil ignition), not from visible smoke |
| False alarms in clean air | 37 in 974 h ≈ **0.9 per node per 24 h** | after the node's 3-of-5 persistence filter |
| Nuisance episodes raising the model alarm | 48 % | stay at *Suspected*: FIRE needs a second, different cue |
| Sample accuracy | 92.8 % | **misleading alone**: "always no fire" already scores 86.3 % |
| Balanced accuracy / precision / recall / F1 (per sample) | 76.0 % / 90.8 % / 52.8 % / 0.67 | recall counts every 2 s from ignition, including minutes before the sensors react |
| Size on the ESP32 / C-vs-Python difference | 34 kB flash, 250 trees / 2e-7 | checked by compiling the header with gcc |

Trade-off (from the notebook's threshold table): 0.70 → 92 % of fires, 8.1 min, 3.1 false alarms /
24 h; 0.90 → 80 %, 12.4 min, 0.6 false alarms / 24 h. Most missed fires and most nuisance alarms are
in the Industrial Hall (large volume, diluted smoke, exhaust and welding nuisances).

**CUSUM and the two-cue rule stay** in the firmware whatever the model says: the model can raise the
level to *Suspected* on its own, *FIRE* still needs two different cues.

---

## 5. Step by step

### Step 1: run the notebook on Kaggle
1. Kaggle → *New Notebook* → *File → Import Notebook* → `notebooks/1_gas_risk_model.ipynb`.
2. Right panel → *Settings* → **Internet on** (needs a phone-verified Kaggle account). The notebook
   then downloads the Vorwerk files from Mendeley (checksum verified) and the Blattmann file with
   `kagglehub`. Without internet, attach them with *Add Input* instead.
3. *Run All* (CPU is enough; about 2–5 min). Outputs in `/kaggle/working`: `risk_model.h`,
   `risk_model_lgbm.txt`, `risk_model_meta.json`. The notebook compiles the header with `gcc` and
   checks it against LightGBM (difference ≈ 1e-7).

Expected section-2 output: `checksum ok` for both Mendeley files (or the same files attached as an
input), then in section 4.1 `2606 episodes, 108 with fire, 36 with nuisance` (EN54) and
`1953 episodes, 144 with fire, 99 with nuisance` (Industrial Hall). If no fire episode is found the
notebook stops before training, so an empty model is never exported.

### Step 2: deploy
Copy `risk_model.h` into `field_node/` and re-flash. At boot:
`[MODEL] local risk: gradient-boosted trees (risk_model.h)`. `S_node = 100 × P(fire)`, and
`P(fire) ≥ RISK_MODEL_THRESHOLD` raises the level to *Suspected*. A `static_assert` refuses a header
trained on another feature set. Delete the file to go back to the rule-based score.

### Step 3: adapt to our MQ sensors
```bash
python tools/collect_serial.py COM5     # s <scenario>, then c / n / f / x labels
```
Upload the CSV files of `data/risk_raw/` as a Kaggle dataset, attach it, re-run: section 10 adds 60
trees fitted on our recordings and rewrites `risk_model.h`.

### Step 4: check on the device
Replay scenarios not used for adaptation and keep the `TEST_SCENARIOS.md` table: rules vs model.

---

## 5b. What is still missing in model training

Ordered by impact on the demo and on the real deployment.

| # | Missing | Why it matters | How to do it | Effort |
|---|---|---|---|---|
| 1 | **Adaptation on our own MQ recordings** | the model has never seen an MQ sensor: the features are normalised, but MQ cross-sensitivity, warm-up and humidity response differ from the lab sensors | ≥ 5 fire sessions (smouldering pine needles, dry litter, cotton), ≥ 5 nuisance sessions (lighter gas, alcohol, hair dryer, steam), ≥ 1 h of clean air with `collect_serial.py`; upload `data/risk_raw/` to Kaggle, re-run: section 11 adds 60 trees | 1 day of bench tests |
| 2 | **Validation on the node, rules vs model** | the jury will ask whether the model is better than the rules on *our* hardware | replay scenarios not used for adaptation; fill the `TEST_SCENARIOS.md` table with both scores, detection time and false alarms | ½ day |
| 3 | **Outdoor, Mediterranean-vegetation data** | all fire data is indoor (EN54 room, hall); outdoors smoke is diluted by wind and the node is metres to tens of metres away | add the Cagliari BME688 dataset (olive, pine, maquis burns at ~100 m, doi 10.17632/48j7mm8k56.1): needs a loader for its heater-profile format, then the same feature replay | 1–2 days |
| 4 | **Threshold set for the field** | 0.85 is chosen on lab background; outdoor air has daily temperature/humidity cycles, dust, traffic | log a few days of clean outdoor air with the node, check the false-alarm rate, adjust `RISK_MODEL_THRESHOLD` | needs a few days of logging |
| 5 | **Sensor-specific nuisance rejection** | 48 % of nuisance episodes raise the model alarm; gas alone cannot separate ethanol / exhaust from smouldering | adding particles (PMS7003, as in the report) is the strongest lever; meanwhile the two-cue FIRE rule and the camera handle it | hardware change |
| 6 | **Fire classifier on ESP32-CAM frames** (camera model) | trained on public images, never tested on ESP32-CAM images; domain gap seen in the phone test | collect 300–500 frames with the ESP32-CAM (`live_web.py --esp32`), set the threshold on them, fine-tune the last layers, check PC vs device parity | 1–2 days |
| 7 | **Regional danger model for Tunisia** | calibrated on Algerian data only | FIRMS fire days × ERA5 weather → FWI for Zaghouan / Siliana / Béja; same leave-one-region-out script | 2–3 days |
| 8 | **Long-term drift** | MOX baselines drift over weeks; the node re-learns its baseline only at boot and slowly when quiet | monthly re-baseline, or log drift during a pilot and retrain | pilot phase |

For the demo on 10 December, items 1 and 2 are the useful ones: one afternoon of bench recordings
with the real node, one Kaggle re-run, and a results table comparing rules and model.

---

## 6. The regional danger model (central node)

**Today:** the operator enters the FWI of the day (e.g. from the EFFIS forecast) on the Watchtower page; the
central node turns it into a danger class and the FWI term of the event score.

**Calibrate it on North-African data:**
```bash
# download Algerian_forest_fires_dataset_UPDATE.csv from UCI into data/danger/  (or: pip install ucimlrepo)
python ml/danger_model/train_danger.py
```
It compares, with **leave-one-region-out** validation (train on Bejaia, test on Sidi Bel-Abbes and
vice versa — the honest test for a new region like Bargou):
FWI threshold alone · logistic regression · small Random Forest (danger model), and prints the FWI value that
catches 90 % of fire days. The report's caution applies: in Tunisia about 41 % of maquis fires start
when FWI < 40, which is exactly why the node's air model is needed on top of the index.

**Build a Tunisian version (next step):**
1. FIRMS archive (VIIRS 375 m, 2012–today), filtered to the forest areas of Zaghouan / Siliana / Béja
   → one label per day and area: fire detected or not.
2. Daily noon weather for the same areas (ERA5 / Open-Meteo history) → compute the FWI codes
   (e.g. with the `xclim` or `pyfwi` Python packages) and VPD.
3. Same script, same validation by region / by year. Note: satellite detections include agricultural
   burns; mask cropland or check with Civil Protection records when available.

---

## 7. Pitfalls to avoid

| Pitfall | Effect | How the scripts handle it |
|---|---|---|
| Same session in train and test | inflated scores | grouped validation by session |
| Labelling the sensor reaction instead of the stimulus | model learns late detection | label rule in §2.3; transition rows dropped |
| Only cotton or only lighter gas | model learns one smell | vary fuels and nuisances |
| Uncalibrated sensors | baseline wrong, ratios meaningless | rows with `calibrating = 1` dropped |
| Different feature code on PC and ESP32 | silent errors | notebook replays the firmware loop (host-tested); `static_assert` on the feature count |
| Lab data ≠ forest | over-confident model | sensor-agnostic features, monotone constraints, adaptation on our recordings |
| Deploying because "AUC is high" | more false alarms than the rules | deploy only if it beats the rule baseline |

---

## 8. One-paragraph answer for the jury
> "The field node reads the air signature of pyrolysis (VOCs and smoke on MQ-2/4/5, CO on MQ-7,
> heat and drying air on BME280/DHT11) and turns it into 12 sensor-independent features every 2 s.
> Because no public dataset uses our sensors, the features express every gas in multiples of its own
> noise level, which lets us pre-train gradient-boosted trees on public laboratory fire data
> (wood, cable and smouldering fires against ethanol, deodorant and exhaust nuisances), with monotone
> constraints so that more gas or heat can never lower the risk. The model is exported to plain C
> (25 kB, microseconds per prediction on the ESP32), checked bit-for-bit against the training library,
> and adapted with our own bench recordings. The central node adds the weather danger (FWI) to decide
> how urgent the alert is."
