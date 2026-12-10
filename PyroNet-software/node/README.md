# PyroNet central node: PC reference version

This is the central node's software, running on a PC. It serves the Watchtower dashboard and follows the contract in [`watchtower/README.md`](../watchtower/README.md). The screens talk to a real backend over a WebSocket, as they will with the ESP32. Use it for field tests before the firmware exists, and as the reference to port: same rules, same messages, same error codes.

It uses only the Python standard library (3.8 or later), so there's nothing to install. HTTPS needs the certificate that `tools/serve_https.py` makes.

## Run it

From `C:\sight`:

```
python node/node.py --sim                  http://<pc>:8000/ on the local network, simulated sensors
python node/node.py --sim --tls            https://<pc>:8443/ (system notifications on phones)
python node/node.py --sim --host 127.0.0.1 this PC only
python node/node.py                        real PyroNet hardware over MQTT (127.0.0.1:1883), field node 1 = sensor N07
python node/node.py --mqtt 192.168.4.23:1883 --map 1=N07,2=N06 --all-nodes
```

Without `--sim`, `pyronet_link.py` connects to the MQTT broker of the ESP32 hardware (needs `pip install paho-mqtt`; `--mqtt off` to disable). It keeps `state.field` up to date (central node, field nodes, field camera, fire AI), turns field frames into the node's radio packets (heartbeat with the real temperature, humidity and flame, an event at SUSPECTED or FIRE with the cues `voc`, `co`, `flame`, `hot`, `cnn`), sends the technicians' commands to the central node, and logs every frame with `sensor_log.py` (24 h in memory, daily CSV files in `data/field/`). Only the linked sensors are kept unless `--all-nodes` is given; they are mains-powered (`battery: null`). See `PyroNet-main/docs/SYSTEM_INTEGRATION.md`.

Open the address with no `?demo`: the page connects to `/ws`, and its connection dot turns green. Sign in with the demo accounts from the dashboard README.

The demo panel doesn't appear in live mode. To play the scenarios, use `sim.py` from a second terminal:

```
python node/sim.py n07        smoke at N03, high confidence: drone, 90 s countdown, then fire A
python node/sim.py weak       weak smoke at N07, waits for a person
python node/sim.py burn       smoke at N04 during an accepted burn: labelled "planned burn"
python node/sim.py three      fires A, C and B at once
python node/sim.py sat        satellite detections
python node/sim.py silent     N05 stops calling in
python node/sim.py reset      back to the start, including the demo accounts and their passwords
python node/sim.py "{\"t\":\"event\",\"node\":\"N02\",\"score\":70,\"plume\":60,\"pm\":true}"
```

`reset` and the scenario steps only work when the node was started with `--sim`. Without it, the node only takes real packets. Sensors then count as silent 15 minutes after their last packet.

## What it keeps, and where

The node keeps its files in `node/data/`, which stands in for the ESP32's flash:

| File | What | Private? |
|---|---|---|
| `accounts.json` | Accounts, PBKDF2 password hashes (salt per account), landowners' numbers and contacts, parcel owners | Yes: phone numbers, and hashes can be attacked offline |
| `sessions.json` | Open sessions, stored as the SHA-256 of each token, never the token itself | Yes |
| `state.json` | Alerts, fires, burns, reports, SMS, tests. Written at most every 2 s, read back at start, so a restart loses nothing | |
| `audit.jsonl` | Every action, one line each, never trimmed (the screen gets the last 500) | |
| `cam/<id>/rec/<day>/<ms>.jpg` | The lookout camera: one frame every `every_s` seconds, deleted after `keep_h` hours | Yes: pictures of people's land |
| `cam/<id>/clips/<clip>/<ms>.jpg` | One frame a second around each alert or fire, from a minute before it; deleted after `clip_days` days | Yes |

To start over without changing the accounts, use `--fresh`. To put the demo accounts back, use `sim.py reset`. Change the demo passwords before any real use: they're in the dashboard README.

## How it maps to the firmware

| PC file | Does | On the ESP32 |
|---|---|---|
| `wsnet.py` | HTTP for the web files, WebSocket on `/ws`. Refuses a socket opened from another site's page (`Origin`), and messages over 64 KB | `esp_http_server` + `httpd_ws`, files in LittleFS |
| `accounts.py` | PBKDF2-SHA256 hashes, 128-bit tokens, 12 h sessions, 5 tries then 30 s lock per username, same answer and delay (0.4 s) for an unknown name and a wrong password | mbedTLS `mbedtls_pkcs5_pbkdf2_hmac_ext`, `esp_fill_random`, NVS |
| `core.py` | State, alert rules, fusion score, fires, SMS queue and texts, landowner rules, per-role views | Main task |
| `node.py` | Sessions, actions with `reply`, `denied` and `auth_required`, per-session updates, 1 s clock, saving, camera image routes | Main task |
| `camera.py` | Holds the one connection the ESP32-CAM allows, relays its live picture to every screen, stores frames and clips, deletes old ones | `esp_http_client` for the stream, SD card, `esp_http_server` chunked replies |
| `site.json` | Map size, sectors, hamlets, roads, sensors, parcels, and the ML engine's stand-in fires | A file in flash |

Updates follow the contract. After the `snapshot`, each session gets `upsert` and `remove` for lists whose items have an `id`, and `set` for anything else. The node computes this per session, from that role's view. When an administrator changes an account, its screens get a new `session` (changed rights) or `auth_required` (disabled or reset) at once.

## Radio packets

The radio is the one interface not in the dashboard contract, and it should be agreed with the electronics team. The PC version takes one JSON object per line on TCP `127.0.0.1:8766`, as if from the LoRa receiver. The node answers `{"ok": true}`, or `{"ok": false, "error": "unknown_node"}`.

```json
{ "t": "hb",    "node": "N03", "battery": 81, "rssi": -84, "pm": 14, "co": 0.4, "temp": 26.1, "rh": 33, "ir": 2, "therm": 41 }
{ "t": "event", "node": "N03", "score": 82, "plume": 82, "heat": 70, "pm": true, "neighbour": "N02" }
```

- Any packet updates the sensor's last contact; `battery`, `rssi` and `fw` are copied when present.
- Readings, when present, are kept as the sensor's latest values: `pm` (PM2.5, µg/m³; `pm25` also accepted), `co` (ppm), `temp` (°C), `rh` (%), `ir` (flame IR, 0–100 %) and `therm` (thermal camera hottest pixel, °C). In an `event`, a boolean `pm` stays a cue and is not taken as a reading.
- Every 30 s the node stores one sample per sensor and keeps the last 240 (2 h) for the technician's charts. A sensor that has not called in for a minute gets an empty sample, so the chart shows a gap instead of an invented value. With `--sim` the samples are simulated and the screen says so.
- An event goes through the rules. Its cues are built on the node:
  - `cue_plume` when `plume` is set
  - `cue_pm` when `pm` is true
  - `cue_neighbour` when a neighbour sensor confirms
  - `cue_danger` when the weather danger is 2 or more
- The alert is corroborated with 2 cues or more, not counting danger, which adds 15 to the score.
- At a score of 80 or more, the 90 s countdown starts and the drone takes off.
- During an accepted burn at that sensor, the alert becomes `planned_burn` and nobody is woken.
- On LoRa this will be a compact binary frame. These field names are the decoded form the rules expect.

## Lookout camera

An ESP32-CAM on the Djebel Bargou mast (`cameras` in `site.json`: position, the direction it faces, its lens angle and range, and its stream address). It must be on the node's Wi-Fi with a fixed address, serving its standard MJPEG stream (`http://<ip>:81/stream`).

- The ESP32-CAM accepts only one viewer. So the node keeps that one connection, and every screen watches through the node (`/cam/<id>/live`). The screens never learn the camera's address, and the camera is never reachable from a phone.
- It stores a frame every 5 s for 24 h. That is about 17,000 frames a day, about 0.5 GB at VGA quality: plan an SD card of at least 4 GB.
- For every alert, and every fire that started without one, a clip runs from a minute before it (kept in memory, 1 frame/s) until the alert is decided or the fire is out. A clip lasts at least 5 minutes and at most 2 hours, and is kept 30 days. The clip says whether the spot was in the camera's field of view.
- `/cam/<id>/frame?at=<ms>&token=<session>` answers with the stored frame nearest to that time, or 404 when nothing was recorded then.
- Who may watch: the response team and the technician; a landowner when the camera covers their land. A landowner can look back over the last day, and further only inside the clips of what happened near their parcels. Nobody else, and nothing without a session.
- If the camera drops, the node tries again every 5 s. The technician's page shows a red lamp with the time of the last picture.

## Simulated on the PC

These parts are simulated and still need the real hardware:

- **SMS modem.** It prints each message and marks it sent after 1.5 s and delivered after 2.5 s. The first owner SMS for a confirmed fire fails once, to show the retry.
- **Radio ping in the chain test.** A sensor answers if it called in during the last 15 minutes and wasn't silenced.
- **Camera and thermal thumbnails.** These are drawn placeholders (`sim:cam:82`).
- **Lookout camera.** With `--sim`, or without a `url` in `site.json`, there is no recording: the screen draws simulated footage from the clips and labels it. Without `--sim`, the node connects to the `url` and records for real.
- **Spread forecast and fire values.** They come from `site.json` (sensors N03, N06 and N02 give fires A, C and B), or a plain fire at the place reported. The ML engine replaces this.
- **Weather.** It's fixed (FWI 41, wind 28 km/h towards the south-east). A weather source still has to be chosen.

NASA FIRMS detections are real when `tools/firms.py` has written `watchtower/data/firms.json`. The node reads the file when it changes, and checks every 10 s.

Times come from the PC clock, and the screens count down against their own clock. Keep the phones on network time. On the ESP32, set the clock by NTP, or from the GSM modem when there's no internet.
