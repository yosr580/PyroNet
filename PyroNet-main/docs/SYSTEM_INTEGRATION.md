# PyroNet: running the whole prototype

The **Watchtower** web app is the single screen for watching and controlling the system. It shows:
- the map, alerts and fires;
- the live hardware: field nodes, central node, camera and fire AI;
- every technician control.

It talks to the ESP32 boards through an MQTT broker (Mosquitto) on the PC.

## 1. What talks to what

```
 FIELD NODE (ESP32)                      CENTRAL NODE (ESP32)                     PC
 sensors, flame, gas AI  --LoRa 433 MHz-->  event score, spread, SMS  --MQTT-->  Mosquitto :1883
        |                \--Wi-Fi UDP 4210->  (SIM800L), buzzer,                      |-- Watchtower :8000  (node.py, the app)
        | UART                              AP "PyroNet-NET" 192.168.4.1             |-- vision service    (fire CNN)
 ESP32-CAM 192.168.4.200 -- Wi-Fi, only while awake -- JPEG every 2 s over MQTT ---->|-- Node-RED :1880    (optional)
```

**Field node to central node.** `LINK_MODE` in `field_node.ino`:

| Mode | Behaviour |
|---|---|
| `LINK_AUTO` (default) | LoRa first. After 3 frames without a LoRa ACK it sends over Wi-Fi (UDP to 192.168.4.1:4210), and retries LoRa every 6th frame. |
| `LINK_LORA` | LoRa only. |
| `LINK_WIFI` | Local Wi-Fi only. |

Both links carry the same 28-byte frame and the same 5-byte ACK. Byte 5 of the ACK carries commands to the field node:
- `0x01`: wake the camera for 5 min;
- `0x02`: recalibrate the gas sensors.

**The camera works only when a fire is suspected.** The ESP32-CAM boots with its sensor powered down and its Wi-Fi off. The field node wakes it in two cases:
- the node reaches **SUSPECTED** or **FIRE**;
- someone presses **"Wake the camera 5 min"** in the Watchtower.

While awake, the camera sends a JPEG every 2 s. The PC's fire CNN scores each image. A "fire" verdict:
- counts as corroboration in the central node's event score;
- is added to the Watchtower alert as a cue;
- makes that image the alert's photo.

The camera sleeps again 60 s after the suspicion ends.

## 2. The Watchtower

Start it with `run_pyronet.ps1` (section 5), then open `http://<PC>:8000/`. Phones on the same Wi-Fi can open it too.

| Account | Role | What they get |
|---|---|---|
| `nour.a` / `nour2026` | Technician | **Field system** page with every control, sensor network and chain test, response view read-only |
| `sami.b` / `sami2026`, `leila.m`, `karim.h` | Response team | Map, alerts, fires, SMS log; **Field system** read-only, plus "Wake the camera" and "Silence the buzzer" |
| `hedi.t` | Landowner | Their parcels only (no hardware data, no camera) |
| `rania.k` | Accounts admin | Accounts only |

The demo passwords are in `PyroNet-software/watchtower/README.md`. Change them before any real use.

**The Field system page:**

- **Status row:** MQTT link, central node online, LoRa, SIM800L (registration and signal), camera awake or asleep, fire AI running.
- **One card per field node:**
  - level and calibration state;
  - event score S and node score, with the last minutes as a chart;
  - cues (smoke gases, CO, heat, flame, camera, drift);
  - temperature, humidity, VPD and pressure;
  - the four MQ gas deviations as bars;
  - link (LoRa with RSSI, or Wi-Fi), lost frames and frame number;
  - **Recalibrate** (technician; tap twice, in clean air) and **Test** (chain test).
- **Camera:** the live image while awake, the fire-AI verdict and **Wake the camera 5 min**. The image is only served to signed-in response and technician accounts.
- **Central node:**
  - SIM card and last alert SMS;
  - buzzer, with **Silence** while it sounds and **Test** for technicians;
  - Wi-Fi clients and uplink, a link to the central node's own page;
  - today's danger and the spread forecast;
  - technicians also set the **alert numbers** and send a **test SMS**.
- **Weather of the day** (technicians): FWI, FFMC, wind, wind direction and fuel, sent to the central node. They change the event score and the spread. The Watchtower's danger level follows.
- **Commands sent:** who sent what and when.

**Alerts on the map.** A field node at SUSPECTED creates an alert on its sensor; PyroNet node 1 is sensor **N07**.
- Later frames add their cues to the open alert and raise its score: smoke gases, CO, flame, heat, camera plume, fire AI.
- At a score of 80 or more, the Watchtower's 90 s operator timer and the drone start, as for any sensor.
- To change the mapping, start `node.py` with `--map 1=N07,2=N08`.
- With the hardware link on, the map shows only the linked sensors. Use `--all-nodes` to keep the 12 demo sensors.

## 3. MQTT topics

| Topic | From | Content |
|---|---|---|
| `pyronet/central/status` | central node | Retained, every 10 s: LoRa, SIM, numbers, buzzer, uplink, danger, spread, camera, pending commands. LWT `{"online":false}`. |
| `pyronet/node/<id>/frame` | central node | Each frame, decoded: level, S, S_node, cues, T/RH/VPD/P, MQ values, camera, link, RSSI. |
| `pyronet/node/<id>/alert` | central node | `{"level":"FIRE",...}` or `{"level":"cleared"}` |
| `pyronet/cam/FIELD/status` | ESP32-CAM | `{id, awake, ip, camera}`, retained, with LWT |
| `pyronet/cam/FIELD/jpg` | ESP32-CAM | JPEG bytes, every 2 s while awake |
| `pyronet/vision/FIELD` | vision service | `{"p":0.93,"fire":true,"threshold":..,"ts":..}`. Not retained: a verdict is only valid when it is made. |
| `pyronet/pc/vision` | vision service | Service online/offline |
| `pyronet/cmd/camwake` | Watchtower | Node id: wake that node's camera for 5 min |
| `pyronet/cmd/recal` | Watchtower | Node id: recalibrate its gas sensors |
| `pyronet/cmd/weather` | Watchtower | `{"fwi":30,"ffmc":90,"ws":20,"wd":225,"fuel":1}` |
| `pyronet/cmd/numbers` | Watchtower | `+216...,+216...`, saved in the central node's flash |
| `pyronet/cmd/smstest` | Watchtower | Sends a test SMS to every alert number |
| `pyronet/cmd/buzzer` | Watchtower | `off` (silence) or `test` (short beep) |

The camera-wake and recalibrate commands reach the field node in the ACK of its next frame.

## 4. Flash the boards (Arduino IDE 2, ESP32 core 3.x)

Libraries: RadioLib, PubSubClient, ArduinoJson 7, Adafruit BME280, DHT sensor library.

| Board | Sketch | Board setting |
|---|---|---|
| Field node | `firmware/field_node` | ESP32 Dev Module |
| Central node | `firmware/central_node` | ESP32 Dev Module |
| ESP32-CAM | `firmware/cam_side` | AI Thinker ESP32-CAM |

## 5. Network and start-up

The central node's Wi-Fi `PyroNet-NET` (password `pyronet123`) has no internet. The PC that runs the broker must be reachable from it.

**Mode A: the PC joins PyroNet-NET.**
- No setting needed: the central node finds the broker by itself, and phones on PyroNet-NET open `http://<PC IP>:8000/`.
- The PC has no internet while it is on PyroNet-NET.

**Mode B: the PC stays on its own Wi-Fi or hotspot.**
1. Open `http://192.168.4.1/net` from a phone on PyroNet-NET.
2. Enter that network and the PC's IP as the MQTT host, then save.
3. The central node joins it too, with NAT for the camera.
4. School or enterprise Wi-Fi often isolates devices from each other: use a phone hotspot.

Then on the PC:

```
powershell -ExecutionPolicy Bypass -File run_pyronet.ps1            (real boards)
powershell -ExecutionPolicy Bypass -File run_pyronet.ps1 -Sim       (no board: ESP32 simulator)
  options: -Fresh (forget old alerts and fires), -NodeRed (optional Node-RED dashboard)
```

It opens:
- the Watchtower: `python node/node.py --mqtt 127.0.0.1:1883 --map 1=N07`;
- the vision service: `python -m pyronet_pc.vision_mqtt`;
- with `-Sim`, the simulator: `python tools/central_sim.py`.

The Watchtower without hardware (`--sim`, simulated sensors) still works as before.

## 6. Check that everything is linked

| Check | Where to see it |
|---|---|
| Watchtower linked to MQTT | Field system: "Hardware link: Connected" |
| Central node publishing | "Central node: Online"; central USB log `[MQTT] connected to ...` |
| Frames arriving | One card per node, "seen 2 s ago"; the link line shows LoRa or Wi-Fi |
| Wi-Fi fallback | Unplug the field node's LoRa module: after 3 frames the card shows Wi-Fi |
| Camera gating | "Asleep" at Sentinel/Watch. A lighter near the flame sensor gives Fire suspected, the camera awake and live images. Asleep again about 60 s after it ends. |
| Commands | "Wake the camera", "Recalibrate", weather, numbers, test SMS and buzzer all appear in "Commands sent". The central node's USB log prints each one. |
| Alert | SUSPECTED creates an alert on N07 with its cues and the camera photo. The response team confirms or rejects it on the map. |

**Verified on the PC with the simulator:**
- Technician and response team receive the field state; landowners and admins don't.
- Every command reaches the central node. Recalibrate is refused for the response team, and every command is refused for landowners.
- Bad phone numbers are refused.
- The camera image is refused (403) without a staff session.
- **Fire scenario:**
  - The camera stays asleep through Sentinel and Watch, and wakes at Suspected.
  - One alert on N07 gains the CNN cue (p ≈ 0.9–1.0), then flame, plume and heat.
  - Its score rises to 94.7 and the escalation timer starts.
  - The alert's photo is the image the CNN flagged.
  - At FIRE the buzzer sounds; Silence from the app stops it.
- Page checked in English, French and Arabic (right to left), desktop and phone width.
