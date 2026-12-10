# PyroNet — Bench Test Scenarios (field node)

Goal: show, with measured numbers, that the field node detects the **stages of a wildfire**
(pre-ignition → smouldering → flaming → re-ignition) and **does not** raise a fire alarm for
everyday disturbances. This follows the report's "Tier B" plan: supervised tests of the real
sensor stack with forest fuels and with disturbances.

---

## Why each sensor matters for a forest fire

| Sensor | Gas it targets | What it sees in a forest fire |
|---|---|---|
| **MQ-2** | smoke, LPG, H₂ | smoke and pyrolysis gases |
| **MQ-4** | methane (CH₄) | **methane released by wood pyrolysis and smouldering** |
| **MQ-5** | LPG, natural gas, H₂ | **hydrocarbons and hydrogen from heated vegetation** |
| **MQ-7** | carbon monoxide (CO) | **CO from smouldering** (incomplete combustion) |
| **BME280 + DHT11** | temperature, humidity (+ pressure) | heat of the flame front, drying air (VPD) |
| **IR flame sensor** | infrared flicker of an open flame (760–1100 nm) | flames in its field of view (~60°, ~1 m for a lighter) |
| **ESP32-CAM** | image | visible smoke / flame |

Heated vegetation releases CO, CH₄, H₂ and VOCs **before** it bursts into flame. This is the
signature PyroNet looks for, so MQ-4 and MQ-5 are not "kitchen gas" sensors here: they pick up the
**pyrolysis gases** of pine needles and dry grass.

**Cues used by the firmware**
- **GAS** = MQ-2, MQ-4 or MQ-5 above its adaptive threshold
- **CO** = MQ-7 above its threshold
- **HEAT** = BME280 or DHT11 ≥ +3 °C above its baseline
- **CAM** = camera plume-growth verdict SMOKE (p ≥ 0.5)
- **FLAME** = IR flame sensor active in ≥ 20 % of a 2 s cycle (flame alone = SUSPECTED, never FIRE)
- **DRIFT** = CUSUM: slow persistent gas rise
- **WATCH** = 1 cue · **SUSPECTED** = strong gas or 2 gas sensors · **FIRE (CONFIRMED)** = 2 different cues
- Record also **S_node** (field node) and the **event score S** (central node) for each test.

---

## Safety rules (every test)
- Outdoors or next to a wide-open window; never alone; a glass of water and a metal lid ready.
- Burn **very small amounts** (a pinch of needles, a marble of cotton) on a **metal tray**.
- Flame **≥ 15 cm** from the modules; never point a flame or hot air at the sensors.
- Never release gas near a flame.
- Air the room between tests and wait until all sensors are back to "clean".

---

## Fire scenarios (the system MUST react)

### S0 — Sentinel (clean air, reference)
- **Do:** leave the node 10 min in clean air after calibration.
- **Expected:** no cue, level SENTINEL, noise per sensor recorded.
- **Proves:** stability, false-alarm rate in calm conditions.

### S1 — Pre-ignition: heated forest litter, no flame
- **Fuel:** a pinch of dry **pine needles** or dry leaves in a metal lid (or tin can).
- **Do:** heat the lid **from below** with the lighter or a candle for 30–60 s, so the needles
  darken and emit vapour **without catching fire**. Sensors 10–15 cm above.
- **Expected:** MQ-4 / MQ-5 / MQ-2 rise (pyrolysis gases), MQ-7 small rise → **WATCH**, possibly **SUSPECTED**.
- **Proves:** PyroNet's main promise — warning **before** the flame.

### S2 — Smouldering litter (most realistic start of a forest fire)
- **Fuel:** pine needles, dry grass, cork or cotton. Light, then **blow out** so it smoulders.
- **Do:** put the smouldering fuel and the sensor head under an upside-down box/jar for 30–90 s.
- **Expected:** MQ-7 strong (CO), MQ-2 + MQ-4 + MQ-5 rise → cues **GAS + CO** → **FIRE DETECTED** in seconds.
- **Bench reference:** MQ-7 alone reached **+133 mV (+54 %)**, detected in **3 s**, back to clean in ~15 s.

### S3 — Flaming dry grass
- **Fuel:** a small tuft of dry grass in the metal tray, lit, **15 cm** from the node.
- **Expected:** **FLAME** at once if the flame faces the flame sensor, DHT11 +3 °C or more within 10–30 s (**HEAT**) + smoke on MQ-2/MQ-5 (**GAS**) → **FIRE DETECTED**; camera photo every 8 s.
- **Proves:** detection of an open flame with two independent cues.

### S4 — Re-ignition (as in the August 2026 Bargou fire)
- **Do:** after S2, extinguish and wait until the node goes back to SENTINEL; then re-light the
  same fuel to smoulder again.
- **Expected:** de-escalation step by step, then a **new FIRE DETECTED**; the central node logs two separate events.
- **Proves:** the node keeps watching after "fire controlled" — the failure that happened at Bargou.

---

## Disturbance scenarios (the system must NOT say FIRE)

### F1 — Gas leak (butane lighter or gas bottle, unlit)
- **Do:** 2–3 s puff of unlit lighter gas at 5 cm.
- **Expected:** MQ-5 and MQ-2 **strong**, MQ-4 moderate, **no CO, no heat** → WATCH / SUSPECTED, **not FIRE**.
- **Proves:** the two-cue rule rejects a single gas source (farm gas bottle, refuelling).

### F2 — Alcohol / perfume / hand sanitizer
- **Do:** cloth with sanitizer 5 cm from the sensors for 10 s.
- **Expected:** MQ-2 / MQ-5 react, no CO, no heat → **not FIRE**.

### F3 — Hot air only (hair dryer on warm, 30 cm, pointed at the DHT11 only)
- **Expected:** **HEAT** cue only → WATCH, **not FIRE**.
- **Proves:** a hot day or sun on the box does not trigger an alarm alone.

### F4 — Humidity jump (kettle steam or breath, 30 cm)
- **Expected:** RH rises, MQ values may dip slightly → **no cue**.

### F5 — Draught / fan
- **Expected:** MQ values **drop** (heater cooled) → negative rise, **no cue**.

### F7 — Sunlight or a hot lamp on the flame sensor
- **Do:** point the flame sensor at a sunny window or a halogen / incandescent lamp for 30 s.
- **Expected:** at most **FLAME** alone → SUSPECTED (camera checks every 8 s), **not FIRE**. If it is on all the
  time during calibration: `[CAL] FLAME sensor ... MUTED`. Fix: turn the potentiometer down, shade the sensor from the sky.

### F8 — Lighter flame in front of the flame sensor only (no smoke reaching the MQs)
- **Expected:** **FLAME** → SUSPECTED, then FIRE only if the camera sees growing smoke (FLAME + CAM) or heat / gas follow.

### F6 — Exhaust smoke (scooter / car, outdoors, 2 m) — known limit
- **Expected:** CO + hydrocarbons → **GAS + CO → may say FIRE**.
- **Mitigation (report):** camera verification (no plume growth) and the operator check before
  resident-wide SMS; nodes placed away from roads. **Report this honestly as a known false-alarm source.**

---

## Results sheet (fill during tests)

| ID | Date / time | Fuel or source | Distance / cover | MQ-2 peak (mV) | MQ-4 peak | MQ-5 peak | MQ-7 peak | ΔT (°C) | Cues | Max level | Max S_node / S | Time to FIRE (s) | Back to clean (s) | Expected? |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| S0 | | clean air | — | | | | | | | | | — | — | |
| S1 | | pine needles heated | 10 cm | | | | | | | | | | | |
| S2 | | smouldering cotton | under box | | | | +133 | | CO | | | 3 (MQ-7 alone) | ~15 | ✅ |
| S3 | | dry grass flame | 15 cm | | | | | | | | | | | |
| S4 | | re-smoulder | under box | | | | | | | | | | | |
| F1 | | lighter gas | 5 cm | | | | | | | | | — | | |
| F2 | | sanitizer | 5 cm | | | | | | | | | — | | |
| F3 | | hair dryer | 30 cm | | | | | | | | | — | | |
| F4 | | steam | 30 cm | | | | | | | | | — | | |
| F5 | | fan | 50 cm | | | | | | | | | — | | |
| F6 | | exhaust | 2 m | | | | | | | | | | | |
| F7 | | sun / lamp on flame sensor | — | | | | | | | | | — | | |
| F8 | | lighter flame, flame sensor only | 30 cm | | | | | | | | | — | | |

**Indicators to report to the jury** (from the report's KPI table)
- Event recall on fire scenarios S1–S4 (target ≥ 90 %).
- Time from first cue to FIRE DETECTED, and to the LoRa frame at the central node (target ≤ 3 min to SMS).
- Number of FIRE alarms on disturbance scenarios F1–F5, F7 (target 0).
- Screenshots: Serial Plotter curves + central node output for S2 and F1 side by side.
