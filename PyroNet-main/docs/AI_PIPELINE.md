# PyroNet — How the models run (prediction, computer vision, image processing)

PyroNet uses three kinds of "intelligence", each running **where the data is**, so that no step
needs the internet and only small results travel over LoRa.

```
                 BEFORE a fire                  AT IGNITION                         AFTER detection
              (is today dangerous?)        (is something burning?)            (where will it go, who goes?)
            ┌───────────────────────┐   ┌──────────────────────────────┐   ┌─────────────────────────────┐
 CENTRAL    │ 1. Fire-danger model  │   │                              │   │ 4. Spread prediction         │
 NODE       │    FWI from weather   │──►│   fusion of node verdicts    │──►│    + ranking + routes        │
            └─────────┬─────────────┘   └──────────────▲───────────────┘   └─────────────────────────────┘
                      │ danger level (LoRa downlink)   │ 22-byte frame (LoRa)
            ┌─────────▼─────────────┐   ┌──────────────┴───────────────┐
 FIELD      │ sets how alert the    │   │ 2. Detection model           │
 NODE       │ node is (thresholds,  │──►│    gas + heat features       │
 ESP32      │ camera schedule)      │   │    boosted trees + CUSUM     │
            └───────────────────────┘   └──────────────▲───────────────┘
                                                       │ verdict "SMOKE 0.87" (UART)
            ┌──────────────────────────────────────────┴───────────────┐
 ESP32-CAM  │ 3a. Image processing (plume growth)  +  3b. CNN (smoke)   │
            └───────────────────────────────────────────────────────────┘
```

---

## 1. Regional danger (before a fire) — central node   *(report §3.5.1)*

**Question:** how dangerous are conditions **today**, zone by zone?

| | |
|---|---|
| **Model** | Canadian **Fire Weather Index (FWI)** codes (FFMC, DMC, DC → ISI, BUI → FWI) as the physical backbone, **plus VPD × wind** for fast-spreading (sirocco) days |
| **Inputs** | forecast temperature, humidity, wind, rain + the **T/RH/VPD measured by each field node** |
| **Where / when** | central ESP32, hourly, < 1 ms |
| **Output** | danger per zone; sent to the nodes as the "regional risk" feature, and used in the event score (§4) |
| **Why local sensing is still needed** | on Tunisian data about 41 % of maquis fires start when FWI < 40: the index alone misses them, the node's air measurements correct it |

---

## 2. Local risk on the node: the air-composition model   *(report §3.5.2)*

**Principle (report):** before any flame, heated vegetation **pyrolyses** and releases **volatile organic
compounds (VOCs), carbon monoxide and fine aerosols**, minutes ahead of visible fire. This **chemical
signature of the air** is what the node looks for.

### Features (computed every cycle on the field ESP32)
| Report feature | Sensor in the report | Sensor in our prototype |
|---|---|---|
| VOC / gas deviation from a 24 h baseline | BME680 gas resistance | **MQ-2, MQ-4, MQ-5** deviation from their adaptive baseline |
| CO trend | MQ-7 | **MQ-7** |
| Smoke trends (MQ trends) | MQ-2 | **MQ-2** |
| Fine aerosols: PM2.5/PM10 ratio, PM2.5 slope over 5 and 15 min | PMS7003 | not fitted (MQ-2 smoke response used instead) |
| Change in temperature and humidity | BME680 | **BME280** (+ DHT11 backup) |
| Local VPD | BME680 | **BME280** (DHT11 if the BME280 fails) |
| Regional risk | from central node (§1) | from central node (planned) |
| Hour of day | RTC | ESP32 clock |

### Model
- **Gradient-boosted trees (LightGBM)**, 250 trees of depth ≤ 4 with monotone constraints, exported to
  plain C (`risk_model.h`, 34 kB of flash, a few µs per prediction). Output: local risk score **S_node** (0–100).
- **Validation** (28 independent fire experiments, grouped folds): ROC-AUC 0.971, 88 % of fire episodes detected,
  ≈ 0.9 false alarms per node per 24 h in clean air.
- **Why boosted trees rather than the report's Random Forest:** no public dataset uses MQ sensors, so the
  model is pre-trained on public MOX fire data (Vorwerk EN54 fires and nuisances, Blattmann clean air) using
  12 sensor-agnostic features (deviations in multiples of each channel's own 3 σ threshold, plus the CO channel). Monotone
  constraints (more gas or heat never lowers the risk) make this transfer robust, the logistic output is a
  real probability, and new trees can be added on our recordings. Notebook: `notebooks/1_gas_risk_model.ipynb`.
- **CUSUM** safety net (< 1 kB): catches slow, persistent drifts (smouldering under litter).
- **Training:** Kaggle notebook on public datasets, then adaptation on labelled bench windows (`TEST_SCENARIOS.md`);
  the model ships only if it beats the rule baseline at the same false-alarm rate.

### In the prototype today
The node runs the **rule-based baseline** the forest must beat:
- adaptive baseline + noise threshold per MQ, and a **CUSUM** per MQ for slow drifts;
- cues **GAS** (MQ-2/4/5 = VOC / pyrolysis gases / smoke), **CO** (MQ-7), **HEAT** (BME280 or DHT11 +3 °C), **FLAME** (IR flame sensor active ≥ 20 % of a 2 s cycle),
  **CAM** (camera plume growth), **DRIFT** (CUSUM);
- **S_node** (0–100) = 35 gas + 30 CO + 20 heat + 10 dryness (VPD) + 5 drift, each scaled to its threshold, + 20 while FLAME is on;
- level: WATCH = 1 cue, SUSPECTED = strong gas, 2 gas sensors or flame alone, **FIRE = 2 different cues**, 3-of-5 persistence;
- before any of this, a **self-calibration** at power-on: MQ warm-up until stable (1.5–5 min), 60 s clean-air baseline checked
  for drift (up to 3 tries), faulty MQ excluded, blinded flame sensor muted (`[CAL]` lines; `c` over USB recalibrates).
Every test recorded with it becomes training data for the forest.

---

## 3. Camera intelligence — ESP32-CAM (edge AI)

The camera **never sends video over LoRa**. It analyses its own images and sends a **verdict**
(`SMOKE, 0.87, bearing 40°`) plus, once per event, a 2–3 kB **thumbnail**.

### When it runs
| Node level | Camera |
|---|---|
| SENTINEL | off (power saving) |
| WATCH | wakes up, 1 analysis every 5 min (every 30 s in the demo) |
| SUSPECTED / FIRE | analysis every few seconds |

### 3a. Image processing (classic, no training) — "plume growth"
Runs first, in a few milliseconds per image.

1. **Capture** 3 frames, 2–3 s apart, directly in **grayscale** (no JPEG to decode).
2. **Downscale** to 96×96 and apply the **privacy mask** (houses / roads set to black).
3. **Background model:** a running average of past images = what the scene normally looks like.
4. **Difference** between each new frame and the background → pixels that changed.
5. **Threshold + clean-up** (remove isolated pixels) → "change blobs".
6. **Plume test** on the largest blob over the 3 frames:
   - its **area grows** (smoke spreads),
   - it **moves or extends upwards**,
   - it is **grey / low contrast** (smoke), not a sharp moving object,
   - it is **not** a global brightness change (sun, cloud shadow → whole image changes).
7. **Bearing:** horizontal position of the blob × camera field of view → direction of the smoke.

Output: `plume = yes/no`, growth rate, bearing.

### 3b. Computer-vision model (CNN) — smoke / flame classifier
| | |
|---|---|
| **Model** | **MobileNetV2** (width 0.35), input **96×96 grayscale**, classes *smoke / flame / none* |
| **Training** | offline (Edge Impulse or TensorFlow): public wildfire-smoke images + our own photos taken **with this camera** (smoke, sky, clouds, fog, dust, sunset) |
| **Optimisation** | **int8 quantisation** (≈ 4× smaller, faster), exported as an Arduino library (TensorFlow Lite Micro + ESP-NN) |
| **On the ESP32-CAM** | model in flash (≈ 100–300 kB), working memory in PSRAM; **a few hundred ms per image** |
| **Output** | probability per class |

### 3c. Combining both
- `SMOKE` verdict = CNN smoke probability ≥ 0.6 **and** plume growth confirmed on 2 of 3 frames.
- The verdict goes to the field node over UART (`CAM,SNAP,...,SMOKE,0.87`) and becomes the
  **CAMERA cue**: GAS + CAMERA or CO + CAMERA → **FIRE**.
- The drone camera runs **the same model**, to confirm from the air.

### In the prototype today
The camera runs the **plume-growth check** (3a) on every `SNAP`: 3 frames decoded to 80×60 grayscale,
compared with a learned background, verdict `SMOKE` when the changed area is ≥ 2 % of the image, grows
≥ 15 % over the 3 frames and is not a global light change; bearing from the plume's horizontal position.
A `SMOKE` verdict with p ≥ 0.5 becomes the node's **CAM cue**. The CNN (3b) is the next step.

---

## 4. Central fusion: the event score   *(report §3.7)*

The central node combines **the air-composition risk of each node**, **the regional danger** and
**corroboration** into one readable score (the report chose an additive score over black-box fusion):

```
S = 0.6 × S_node  +  25 × min(FWI / 38, 1)  +  15 × [corroboration]        (capped at 100)
```

| Term | Comes from | Meaning |
|---|---|---|
| **S_node** (0–100) | field node: VOC/pyrolysis gases (MQ-2/4/5), CO (MQ-7), heat & humidity (DHT11), VPD | what the **air** around the node says |
| **FWI term** (0–25) | central node, weather + node T/RH | the same anomaly matters more on a very dangerous day |
| **Corroboration** (0 or 15) | a second cue: camera plume, heat, **flame sensor**, thermal hotspot, aerosol rise, or **a neighbouring node** | best defence against a single drifting sensor |

**False alarms are limited four ways** (report): agreement of several cues, persistence over several frames,
context filters (sun angle, wind, planned-burn registry), and a human check before resident-wide messages.
When two nodes see the same plume, the central node **intersects their camera bearings** to locate it.

### In the prototype
With one field node: S_node from the gas/CO/heat cues, FWI term from its T/RH (+ wind entered manually),
corroboration from the second cue on the same node (later the camera). The neighbour corroboration
needs a second field node.

---

## 5. After detection — central node

| Step | Method | Runs |
|---|---|---|
| **Spread prediction** | **Canadian Fire Behaviour Prediction** form: ISI from wind + FFMC, head rate of spread per fuel (grass / Aleppo pine / maquis), slope factor, length-to-breadth ratio from wind; direction = wind + slope vectors (Rothermel) → **ellipse at +30 and +60 min**, ±30 % wind band | central ESP32, on each new fire, < 10 ms |
| **Gravity** | **Byram's fireline intensity** → means needed (hand crews / engines / heavy machinery / aerial), exposure of homes, people, farms | central ESP32 |
| **Ranking of fires** | score = homes threatened first, then expected loss | central ESP32 |
| **Priority and routes** | loss-minimising order (people and homes first), **Dijkstra** on the zone's track graph, tracks inside the predicted perimeter removed, approach on the upwind flank; exhaustive for up to 8 fires | central node, < 1 s |
| **Display** | Watchtower response mode | phone / laptop |

In the prototype this part runs on **simulated data** in Watchtower (see `WATCHTOWER_SPEC_OFFLINE.md`, section 8).

---

## 6. Summary: what runs where (prototype status, firmware in `PyroNet_demo.zip`)

| Component | Device | Trained? | Time per run | Prototype |
|---|---|---|---|---|
| Regional danger (FWI + VPD×wind) | central ESP32 | no (equations) | < 1 ms | **FWI of the day entered on the page** (from the forecast); VPD from the nodes |
| Local risk from air composition: cues + **S_node** (rules → gradient-boosted trees) + **CUSUM** | field ESP32 | yes (Kaggle, public fire data; adaptation on our data pending) | µs, every 2 s | **running** |
| Plume growth on 3 frames (+ bearing) | ESP32-CAM | no | ~3 s per verdict (3 frames) | **running** (CAM cue) |
| CNN smoke classifier (MobileNetV2 int8) | ESP32-CAM | yes (offline) | few hundred ms | planned |
| Event score S = 0.6 S_node + 25 min(FWI/38,1) + 15 [corroboration] | central ESP32 | no (readable formula) | < 1 ms per frame | **running** |
| Spread (FBP form, ellipse +30/+60 min) + Byram intensity → means | central ESP32 | no (physics) | < 1 ms | **running** (wind, FFMC, fuel entered on the page; flat terrain) |
| Priority between several fires + Dijkstra routes | central ESP32 | no | < 1 s | design (needs track graph of the zone) |

**Design principle:** heavy work (training) is done once on a PC; the devices only run small,
fixed models. Only verdicts and numbers travel over LoRa, so the whole chain works with
**no internet**.
