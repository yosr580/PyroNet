# PyroNet

**Predict. Detect. Alert. Guide.** An offline early-warning system for forest fires at the forest edge, built for
Djebel Bargou (Siliana, Tunisia).

Field nodes smell the start of a fire (pyrolysis gases, carbon monoxide, heat, an IR flame sensor) and confirm it
with a camera and a fire-detection CNN. They warn a central station over LoRa radio. The central station sends SMS
and sounds a buzzer, with no internet needed. A local server, the **Watchtower**, shows everything live to the
response team, technicians and landowners. It runs as a web app (PC, tablet, phone browser) and as an Android/iOS
app.

This repository holds the whole prototype: firmware, AI models, PC services, the Watchtower server, its web app
and its mobile app.

---

## 1. Architecture

```
 FIELD NODE (forest edge)                          CENTRAL NODE (station)                     PC on the local network
┌──────────────────────────────┐   LoRa 433 MHz   ┌───────────────────────────────┐
│ ESP32 #1                     │  28-byte frames  │ ESP32 #2                      │
│  MQ-2 MQ-4 MQ-5  gases/smoke │ ───────────────► │  SX1278 LoRa  (+ 5-byte ACK,  │
│  MQ-7            CO          │ ◄─────────────── │   commands in the ACK)        │
│  BME280 / DHT11  T, RH, P    │    ACK + cmds    │  event score, fire danger,    │
│  IR flame (DO)               │                  │   spread forecast +30/+60 min │
│  self-calibration, gas model │  Wi-Fi fallback  │  SIM800L ─► SMS to rangers    │
│  levels 0..3, cues           │ ───── UDP ─────► │  buzzer                       │
│        │ UART                │  192.168.4.1     │  Wi-Fi AP "PyroNet-NET"       │
│        ▼                     │                  │  MQTT client ───────────────────────┐
│ ESP32-CAM  (asleep; wakes    │ ── Wi-Fi ──────► │  (NAT to an uplink, optional) │     │
│  when a fire is suspected)   │   PyroNet-NET    └───────────────────────────────┘     │
│  JPEG frames over MQTT ──────────────────────────────────────────────────────────┐   │
└──────────────────────────────┘                                                   ▼   ▼
                                                              ┌─────────────────────────────────────────┐
                                                              │ Mosquitto MQTT broker  :1883            │
                                                              └───────┬─────────────────────┬───────────┘
                                                                      │                     │
                                              ┌───────────────────────▼──────┐   ┌──────────▼───────────────┐
                                              │ Fire CNN vision service       │   │ Watchtower node (Python) │
                                              │ PyroNet-main/pc (TensorFlow)  │   │ PyroNet-software/node    │
                                              │ camera JPEG ─► p(fire) ───────────► hardware link (MQTT),    │
                                              └───────────────────────────────┘   │ alerts, fires, roles,    │
                                                                                  │ sensor log, cameras, SMS │
                                                                                  │ HTTP + WebSocket :8000   │
                                                                                  └─────┬──────────────┬─────┘
                                                                                        │ /ws          │ /ws
                                                                          ┌─────────────▼───┐   ┌──────▼────────────┐
                                                                          │ Web app         │   │ Mobile app        │
                                                                          │ (browser, PWA)  │   │ (Flutter)         │
                                                                          │ watchtower/     │   │ mobile/           │
                                                                          └─────────────────┘   └───────────────────┘
```

**Design rule: LoRa is for warning, Wi-Fi is for seeing.** An alert always travels field node → LoRa → central
node → SMS and buzzer. That path needs no PC, no internet and no Wi-Fi. MQTT, the Watchtower, the camera and the
CNN add a picture, history and control on top, and the alert path keeps working without them.

### The parts

| Part | Hardware / runtime | What it does | Folder |
|---|---|---|---|
| Field node | ESP32 DevKit, SX1278, MQ-2/4/5/7, BME280, DHT11, IR flame sensor | Calibrates its gas sensors at start-up. Every 2 s: 12 features, gas risk model (LightGBM, on the chip), cues (gas, CO, heat, flame, camera), level 0 SENTINEL → 3 FIRE. Sends a frame over LoRa (Wi-Fi/UDP as fallback). Wakes the camera at SUSPECTED. | `PyroNet-main/firmware/field_node` |
| Field camera | ESP32-CAM (AI Thinker) | Asleep with Wi-Fi off until the field node (or a technician) wakes it. Then joins PyroNet-NET, streams, and sends JPEG frames over MQTT for the CNN. | `PyroNet-main/firmware/cam_side` |
| Central node | ESP32 DevKit, SX1278, SIM800L, buzzer | Receives and acknowledges frames, computes the event score with the fire danger of the day, forecasts the spread, sends SMS, sounds the buzzer. Runs the PyroNet-NET access point and publishes everything over MQTT. Takes commands (camera wake, recalibrate, weather, SMS numbers, tests). | `PyroNet-main/firmware/central_node` |
| Vision service | PC, Python + TensorFlow | Runs the fire CNN (MobileNetV2, int8) on the latest camera frame and publishes p(fire). | `PyroNet-main/pc/pyronet_pc/vision_mqtt.py` |
| Watchtower node | PC (or a Raspberry Pi), Python 3.10+, no framework | The server. Keeps the state (sensors, alerts, fires, burns, messages, users) and enforces the roles. Turns hardware frames into alerts (`pyronet_link.py`) and logs every sensor reading (`sensor_log.py`). Records the lookout camera (`camera.py`) and serves the apps over HTTP and a WebSocket. | `PyroNet-software/node` |
| Web app | Any browser, vanilla JS, installable (PWA) | Map, alerts, fires, routes, SMS log, landowner page, accounts. **Field system** page (live hardware and every command) and **Sensor data** page (one chart per sensor, table, CSV). Technician readings, lookout camera viewer. English, French, Arabic; dark and light themes. | `PyroNet-software/watchtower` |
| Mobile app | Flutter (Android, iOS) | The same Watchtower on a phone, over the same WebSocket: alerts, fires, map, camera, landowner, technician readings, accounts. | `PyroNet-software/mobile` |
| Simulators | Python | `central_sim.py` plays the central node, field node and camera over MQTT. `node.py --sim` simulates the whole sensor network. | `PyroNet-main/tools`, `PyroNet-software/node` |

### Networks and protocols

| Link | Transport | Content |
|---|---|---|
| Field node → central node | LoRa 433 MHz, SF9, BW 125 kHz; 28-byte frame with CRC-16; ACK + up to 3 retries | level, scores, cues, T/RH/VPD/P, gas deviations, camera state. The 5-byte ACK carries commands (camera wake, recalibrate). |
| Field node → central node (fallback) | UDP 192.168.4.1:4210 on PyroNet-NET | the same frame, when LoRa fails 3 times |
| Central node → people | SIM800L SMS, buzzer | French/Arabic SMS with level, zone, direction, spread |
| Central node, camera, CNN ↔ PC | MQTT (Mosquitto :1883) | `pyronet/node/<id>/frame`, `pyronet/node/<id>/alert`, `pyronet/central/status`, `pyronet/cam/FIELD/status`, `pyronet/cam/FIELD/jpg`, `pyronet/vision/FIELD`, `pyronet/cmd/{camwake,recal,weather,smstest,buzzer,numbers}` |
| Watchtower ↔ apps | HTTP + WebSocket `/ws` on :8000 (or HTTPS :8443) | a full snapshot, then per-role diffs. Actions are checked against the role on the server. Images and history over HTTP with a session token. |

### From smoke to an alert on every screen

1. The field node's gas and CO sensors rise above their calibrated noise. The gas model and the cues raise the
   level to **SUSPECTED**. The node sends frames every 5 s and wakes the camera.
2. The camera joins PyroNet-NET and sends frames. The vision service runs the CNN and publishes p(fire).
3. The central node scores the event (node score + danger of the day + corroboration), forecasts the spread, and at
   **FIRE** sends the SMS and sounds the buzzer.
4. The Watchtower opens an alert on the sensor's map position, with its cues (gas, CO, flame, heat, camera, CNN) and
   the camera photo. Its score grows as evidence arrives, and a high-confidence alert escalates by itself.
5. The response team confirms or rejects it on the map. A confirmed fire gets a route, a spread forecast and
   SMS updates. Technicians watch every sensor and command the hardware from the same app.

---

## 2. Repository layout

```
PyroNet-main/                     hardware, AI, PC services
  firmware/
    field_node/                   ESP32 field node (sensors, calibration, gas model, LoRa/UDP, camera control)
    central_node/                 ESP32 central node (LoRa, SMS, buzzer, Wi-Fi AP, MQTT, web page)
    cam_side/                     ESP32-CAM (sleep/wake, stream, JPEG over MQTT)
    cnn/                          on-device CNN pre/post-processing
    tests/                        one test sketch per part (sensors, LoRa link, SIM800L, buzzer, flame)
  models/                         gas risk model (LightGBM -> C header), danger model
  ml/                             fire CNN training, export, datasets tools
  notebooks/                      model notebooks
  pc/pyronet_pc/                  PC pipeline, dashboard, fire CNN, MQTT vision service
  tools/                          central_sim.py (ESP32 simulator), serial tools
  nodered/                        optional Node-RED dashboard (not needed)
  tests/                          pytest suite
  docs/                           SYSTEM_INTEGRATION.md, PINOUT, build guide, model guides
  run_pyronet.ps1                 starts the PC side (Watchtower, vision service, simulator)
PyroNet-software/                 the Watchtower
  node/                           server: core.py (state, rules), node.py (HTTP/WebSocket), pyronet_link.py
                                  (ESP32 hardware over MQTT), sensor_log.py (24 h + daily CSV), camera.py
                                  (lookout camera recorder), accounts.py, site.json (map, sensors, cameras)
  watchtower/                     web app (index.html, app.js, app.css, i18n.js, map, fonts)
  mobile/                         Flutter app (lib/, assets/ exported from watchtower/ by tools/export_assets.js)
  tools/                          map building, NASA FIRMS satellite feed, HTTPS certificates
```

---

## 3. Run it

### Without hardware (5 minutes)

Needs Python 3.10–3.12. For the hardware simulator, also [Mosquitto](https://mosquitto.org) and `pip install paho-mqtt`.

```powershell
# the Watchtower alone, with a simulated sensor network
cd PyroNet-software
python node/node.py --sim                  # http://localhost:8000/
python node/sim.py n07                     # play a scenario (weak, burn, three, sat, silent, reset)

# the full chain with a simulated ESP32 (central node + field node + camera over MQTT)
cd PyroNet-main
powershell -ExecutionPolicy Bypass -File run_pyronet.ps1 -Sim -Fresh
```

The web app can also run in the browser alone: open `PyroNet-software/watchtower/index.html?demo`.

### With the real prototype

1. Flash the three boards with Arduino IDE 2 (ESP32 core 3.x). Libraries: RadioLib, PubSubClient, ArduinoJson 7,
   Adafruit BME280, DHT sensor library.
   - `field_node`, `central_node`: board "ESP32 Dev Module".
   - `cam_side`: board "AI Thinker ESP32-CAM".
2. Power up the central node, then the field node (it calibrates for about 2.5 min), then the camera.
3. Put the PC on PyroNet-NET, or set the central node's uplink at `http://192.168.4.1/net`. Then run
   `powershell -ExecutionPolicy Bypass -File PyroNet-main/run_pyronet.ps1`.
4. Open `http://<PC IP>:8000/` and sign in as a technician. Use the **Field system** and **Sensor data** pages.

Full procedure, wiring, network modes and checks: [`PyroNet-main/docs/SYSTEM_INTEGRATION.md`](PyroNet-main/docs/SYSTEM_INTEGRATION.md)
and [`PyroNet-main/docs/PINOUT.md`](PyroNet-main/docs/PINOUT.md).

### The mobile app

```bash
cd PyroNet-software/mobile
node tools/export_assets.js      # strings and map from ../watchtower (again after changing them)
flutter pub get
flutter run                      # or: flutter build apk
```

On first start the app asks for the Watchtower's address on the local network (for example
`http://192.168.4.23:8000`).

---

## 4. Accounts and roles

The server enforces every rule; the apps only hide what a role can't do.

| Role | Demo account | Sees | Can |
|---|---|---|---|
| Response team (civil protection, ranger, municipality) | `sami.b` / `sami2026` | map, alerts, fires, burns, SMS, Field system (read) | confirm/reject alerts, manage fires and burns, wake the camera, silence the buzzer |
| Technician | `nour.a` / `nour2026` | Field system, Sensor data, sensor network, readings, chain tests, response view (read) | every hardware command: recalibrate, weather of the day, SMS numbers, SMS/buzzer tests |
| Landowner | `hedi.t` / `hedi2026` | their land, nearby alerts, their camera view | declare burns, report a fire, manage their contacts |
| Administrator | `rania.k` / `rania2026` | accounts | create, change, disable accounts, reset passwords |

The demo accounts, the PyroNet-NET Wi-Fi password (`pyronet123`) and the SMS numbers in `central_node.ino` are
**for the prototype only**. Change them before a real deployment. The server keeps salted password hashes,
sessions and state in `PyroNet-software/node/data/`, which is not in this repository.

---

## 5. AI models

| Model | Question | Method | Result | Runs on |
|---|---|---|---|---|
| Gas risk model | Does the air carry the signature of a fire start? | LightGBM, 12 sensor-independent features, monotone | ROC-AUC 0.971, 88 % of fire episodes, ≈ 0.9 false alarms / node / day | field node (C header) |
| Fire classifier | Does the camera frame show fire or smoke? | MobileNetV2 0.35, 96×96, int8 | fire ROC-AUC 0.976 | PC vision service (ESP32-CAM target) |
| Danger model | Is today a day on which fires start and spread? | logistic regression on FFMC, ISI, FWI | calibrated probability | central node (C header) |

Details, data and validation: [`PyroNet-main/README.md`](PyroNet-main/README.md) and `PyroNet-main/docs/`.

---

## 6. Documentation

| Document | Content |
|---|---|
| [`PyroNet-main/README.md`](PyroNet-main/README.md) | the detection method, models, PC pipeline |
| [`PyroNet-main/docs/SYSTEM_INTEGRATION.md`](PyroNet-main/docs/SYSTEM_INTEGRATION.md) | hardware ↔ MQTT ↔ Watchtower, flashing, network modes, checks |
| [`PyroNet-main/docs/PINOUT.md`](PyroNet-main/docs/PINOUT.md) | wiring of every board |
| [`PyroNet-software/watchtower/README.md`](PyroNet-software/watchtower/README.md) | the Watchtower: views, roles, message contract, hardware pages |
| [`PyroNet-software/node/README.md`](PyroNet-software/node/README.md) | the server: running it, radio packets, lookout camera, what it stores |
