# PyroNet: training every model on Kaggle

PyroNet has five "intelligent" parts. Three are trained models, and all three are trained on Kaggle with
one notebook each. The other two are physics or fixed rules, with nothing to train.

| # | Model | Runs on | Notebook | Output file (goes next to) | Status |
|---|---|---|---|---|---|
| 1 | **Gas risk model** (LightGBM, 12 features) | field node ESP32 | `notebooks/1_gas_risk_model.ipynb` | `risk_model.h` (`field_node/`) | trained (ROC-AUC 0.971); **adaptation on our MQ recordings missing** |
| 2 | **Regional danger model** (logistic regression on FFMC, ISI, FWI) | central node ESP32 | `notebooks/2_danger_model.ipynb` | `danger_model.h` (`central_node/`) | trained on Algerian data (ROC-AUC 0.963, 1,215 days) |
| 3 | **Fire classifier** (MobileNetV2 0.35, int8) | ESP32-CAM | `notebooks/3_fire_camera_adaptation.ipynb` | `pyronet_model.h` (camera firmware) + thresholds in `pyronet_cnn.h` | deployed model exists (teammate); **adaptation on ESP32-CAM frames missing** |
| – | Plume-growth check | ESP32-CAM | none (image processing) | – | running |
| – | Spread ellipse, Byram intensity, event score | central node | none (FBP / Byram physics, readable formula) | – | running |

The firmware picks each header up automatically: if the file is present it is used; if it is
absent the node falls back to its rule-based behaviour.

---

## 0. Kaggle set-up (once)

1. Create a Kaggle account and **verify your phone number** (profile → Settings → Phone verification).
   Without it, notebooks cannot use the internet or the GPU.
2. For each notebook: **Create → New Notebook → File → Import Notebook** → choose the `.ipynb`.
3. Right panel → **Session options**:
   - **Internet: On** (every notebook downloads public data);
   - **Accelerator:** *None* for notebooks 1 and 2, **GPU T4 x2** (or P100) for notebook 3.
4. Run with **Run All**. Outputs appear in the **Output** panel (`/kaggle/working`); download them
   from there.
5. To keep a result: **Save Version → Save & Run All (Commit)**. The run is stored with its outputs
   and can be shown to the jury.

If a download from Mendeley or UCI is refused (HTTP 403), download the file in a browser and attach
it with **Add Input → Upload → New Dataset** (private). Each notebook finds its files from their
content, so file and folder names do not matter.

---

## 1. Gas risk model (field node)

**What it learns:** from the 12 features the node computes every 2 s (gas deviations in multiples of
each sensor's own threshold, CO channel, temperature and humidity changes), the probability that the
air signature comes from a fire.

**Data:** Vorwerk EN54 test room + Industrial Hall (Mendeley, downloaded automatically or attached),
Blattmann SGP30 clean air (Kaggle, via `kagglehub`), and optionally our recordings.

**Already done:** trained and validated (ROC-AUC 0.971, 88 % of fires detected, about 0.9 false
alarms per node per 24 h), `risk_model.h` deployed.

**What remains: adaptation on our MQ sensors**

1. Power the field node, wait for the end of calibration (`[BASE] baseline learned`).
2. On the PC (Serial Monitor closed):
   ```
   pip install pyserial
   python tools/collect_serial.py COM5
   ```
3. For each test, type `s <scenario name>` to open a session, then label while you watch:
   `c` clean air, `f` fire stimulus started, `n` nuisance started, `x` messy period to ignore.
   Target: ≥ 5 fire sessions (smouldering pine needles, dry grass, cotton), ≥ 5 nuisance sessions
   (lighter gas, alcohol, hair dryer, steam, perfume), ≥ 1 h of clean air in total. Follow the safety
   rules of `TEST_SCENARIOS.md`.
4. Kaggle → open the gas notebook (`notebooks/1_gas_risk_model.ipynb`) → **Add Input → Upload → New Dataset** → drag the CSV files of
   `data/risk_raw/` → Create. Run All.
5. Section 11 prints `PyroNet ROC-AUC before ... after ...` and rewrites `risk_model.h` with 60 extra
   trees fitted on our sensors. Download it and replace `models/gas/risk_model.h` and `firmware/field_node/risk_model.h`.
6. Keep 2–3 sessions out of the upload, replay them on the node, and fill the rules-vs-model table of
   `TEST_SCENARIOS.md`.

---

## 2. Regional danger model (central node)

**What it learns:** P(fire day) from the three Fire Weather Index codes (FFMC, ISI, FWI). It replaces
the fixed term `25 × min(FWI/38, 1)` of the event score by `25 × P(fire day)`, and sets the danger
class shown on the Watchtower page.

**Data:** Algerian Forest Fires (UCI 547: 243 days, Bejaia and Sidi Bel-Abbes, 2012) and the extended
Algerian dataset (Mendeley 8rkd9cdgs5: 1,215 days, more regions and years). Both are downloaded by
the notebook; otherwise attach `Algerian_forest_fires_dataset_UPDATE.csv` and/or
`The extended Algerian forest fires dataset.xlsx`.

**Steps**

1. Import `pyronet-danger-model.ipynb`, Internet on, accelerator None, Run All (under 1 minute).
2. Check section 3: number of days and fire days per region (the extended workbook should add regions
   and years 2017–2021).
3. Section 4 compares the FWI threshold, the logistic regression and boosted trees, testing each
   region after training on the others.
4. Download `danger_model.h` → replace `models/danger/danger_model.h` and `firmware/central_node/danger_model.h` → flash.
   The Watchtower page then shows `P(fire day) xx %` next to the danger class.

**Results of the Kaggle run (8 Dec 2026)**: the extended workbook loaded (1,215 days, 633 fire days; the
UCI link returned 404, its 244 days are included in the extended set). The workbook has no usable region
column, so validation used 5 random folds: logistic regression ROC-AUC 0.963 (FWI threshold alone 0.953,
boosted trees 0.964), recall 0.90, precision 0.88; all three weights positive; threshold P ≥ 0.486.
This header is in `models/danger/` and `firmware/central_node/`. Caution for the report: the labels are
Algerian; a Tunisian set (NASA FIRMS fire detections × ERA5 weather for Siliana, Zaghouan, Béja) is the
next step and fits the same notebook.

---

## 3. Fire classifier (ESP32-CAM)

**What it learns:** P(fire) from one 96 × 96 camera frame. Same architecture, preprocessing and int8
format as the deployed model, so `pyronet_cnn.h` and the camera firmware stay unchanged.

**Why retrain it:** the deployed model has never seen an ESP32-CAM frame (OV2640 colour, noise,
JPEG, field of view). The notebook adds our frames with a 5× weight and chooses the thresholds on
them.

**Steps**

1. **Collect ESP32-CAM frames** (the most important part, 1–2 hours): run the PC pipeline with the camera
   (`python -m pyronet_pc --serial COM5 --camera http://<camera-ip>` from `pc/`) and press **1** (clear),
   **2** (smoke) or **3** (fire) on the dashboard for each frame. Frames go to
   `data/raw/live_captures/<camera>/<date>/` with a JSON label file. Target: 300–500 frames on at
   least 3 different days, at the demo distance and light: small flames, smouldering, clear scenes,
   and decoys (phone torch, orange cloth, lamps, sunset through a window, people moving).
2. **Upload them:** Kaggle → **Add Input → Upload → New Dataset** → drag the whole `live_captures`
   folder → Create.
3. **Add public images:** Add Input → search and add at least one wildfire classification dataset
   with `fire` / `nofire` folders (for example *Fire Dataset* by phylake1337 and *The Wildfire Dataset*).
4. **Optional, recommended:** ask the teammate who trained the deployed model for its float file
   (`model.keras` of run `20261207-025604-v4-smokeneg-s2`) and `pyronet_int8.tflite`, upload them as
   a dataset. The notebook then fine-tunes the existing model instead of starting from ImageNet, and
   compares old and new on our frames.
5. Accelerator **GPU**, Internet on, Run All (15–40 min depending on the image count).
6. Check:
   - section 5: `matches pyronet_cnn.h: True` and `operators outside the firmware resolver: none`;
   - section 6: ROC-AUC on the **ESP32-CAM test frames** (most recent capture day, never trained on)
     and, if the deployed model was attached, `deployed ... | new ...`.
7. **Deploy only if the new model is better on ESP32-CAM frames.** Then copy `pyronet_model.h` into
   the camera firmware and set `kFireBestF1` / `kFireRecall90` in `pyronet_cnn.h` to the two
   thresholds printed in section 6 (also in `deployed.json`).

The notebook was tested end to end here on small synthetic image folders (export format, operators,
thresholds, comparison path); its accuracy can only be measured on Kaggle with real images.

---

## 4. What is still missing, in order

| Priority | Task | Notebook | Time |
|---|---|---|---|
| 1 | MQ bench recordings → adapt the gas model, rules vs model table | 1 | ½–1 day |
| 2 | ESP32-CAM labelled frames → adapt the fire classifier and its thresholds | 3 | ½ day + GPU run |
| 3 | Extended Algerian data (automatic) → re-run the danger model | 2 | 5 min |
| 4 | Outdoor vegetation gas data (Cagliari BME688) → new loader in notebook 1 | 1 | 1–2 days |
| 5 | Tunisian danger data (FIRMS × ERA5) | 2 | 2–3 days |
| 6 | Field thresholds from a few days of outdoor clean air | 1 | logging time |

For the demo on 10 December, priorities 1 and 2 are realistic; 3 takes five minutes.
