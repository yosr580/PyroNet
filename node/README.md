# PyroNet central node: PC reference version

This is the central node's software, running on a PC. It serves the Watchtower dashboard and follows the contract in [`watchtower/README.md`](../watchtower/README.md). The screens talk to a real backend over a WebSocket, as they will with the ESP32. Use it for field tests before the firmware exists, and as the reference to port: same rules, same messages, same error codes.

It uses only the Python standard library (3.8 or later), so there's nothing to install. HTTPS needs the certificate that `tools/serve_https.py` makes.

## Run it

From `C:\sight`:

```
python node/node.py --sim                  http://<pc>:8000/ on the local network, simulated sensors
python node/node.py --sim --tls            https://<pc>:8443/ (system notifications on phones)
python node/node.py --sim --host 127.0.0.1 this PC only
```

Open the address with no `?demo`: the page connects to `/ws`, and its connection dot turns green. Sign in with the demo accounts from the dashboard README.

The demo panel doesn't appear in live mode. To play the scenarios, use `sim.py` from a second terminal:

```
python node/sim.py n07        smoke at N07, high confidence: drone, 90 s countdown, then fire A
python node/sim.py weak       weak smoke at N12, waits for a person
python node/sim.py burn       smoke at N08 during an accepted burn: labelled "planned burn"
python node/sim.py three      fires A, C and B at once
python node/sim.py sat        satellite detections
python node/sim.py silent     N09 stops calling in
python node/sim.py reset      back to the start, including the demo accounts and their passwords
python node/sim.py "{\"t\":\"event\",\"node\":\"N04\",\"score\":70,\"plume\":60,\"pm\":true}"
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

To start over without changing the accounts, use `--fresh`. To put the demo accounts back, use `sim.py reset`. Change the demo passwords before any real use: they're in the dashboard README.

## How it maps to the firmware

| PC file | Does | On the ESP32 |
|---|---|---|
| `wsnet.py` | HTTP for the web files, WebSocket on `/ws`. Refuses a socket opened from another site's page (`Origin`), and messages over 64 KB | `esp_http_server` + `httpd_ws`, files in LittleFS |
| `accounts.py` | PBKDF2-SHA256 hashes, 128-bit tokens, 12 h sessions, 5 tries then 30 s lock per username, same answer and delay (0.4 s) for an unknown name and a wrong password | mbedTLS `mbedtls_pkcs5_pbkdf2_hmac_ext`, `esp_fill_random`, NVS |
| `core.py` | State, alert rules, fusion score, fires, SMS queue and texts, landowner rules, per-role views | Main task |
| `node.py` | Sessions, actions with `reply`, `denied` and `auth_required`, per-session updates, 1 s clock, saving | Main task |
| `site.json` | Map size, sectors, hamlets, roads, sensors, parcels, and the ML engine's stand-in fires | A file in flash |

Updates follow the contract. After the `snapshot`, each session gets `upsert` and `remove` for lists whose items have an `id`, and `set` for anything else. The node computes this per session, from that role's view. When an administrator changes an account, its screens get a new `session` (changed rights) or `auth_required` (disabled or reset) at once.

## Radio packets

The radio is the one interface not in the dashboard contract, and it should be agreed with the electronics team. The PC version takes one JSON object per line on TCP `127.0.0.1:8766`, as if from the LoRa receiver. The node answers `{"ok": true}`, or `{"ok": false, "error": "unknown_node"}`.

```json
{ "t": "hb",    "node": "N07", "battery": 81, "rssi": -84 }
{ "t": "event", "node": "N07", "score": 82, "plume": 82, "heat": 70, "pm": true, "neighbour": "N06" }
```

- Any packet updates the sensor's last contact; `battery`, `rssi` and `fw` are copied when present.
- An event goes through the rules. Its cues are built on the node:
  - `cue_plume` when `plume` is set
  - `cue_pm` when `pm` is true
  - `cue_neighbour` when a neighbour sensor confirms
  - `cue_danger` when the weather danger is 2 or more
- The alert is corroborated with 2 cues or more, not counting danger, which adds 15 to the score.
- At a score of 80 or more, the 90 s countdown starts and the drone takes off.
- During an accepted burn at that sensor, the alert becomes `planned_burn` and nobody is woken.
- On LoRa this will be a compact binary frame. These field names are the decoded form the rules expect.

## Simulated on the PC

These parts are simulated and still need the real hardware:

- **SMS modem.** It prints each message and marks it sent after 1.5 s and delivered after 2.5 s. The first owner SMS for a confirmed fire fails once, to show the retry.
- **Radio ping in the chain test.** A sensor answers if it called in during the last 15 minutes and wasn't silenced.
- **Camera and thermal thumbnails.** These are drawn placeholders (`sim:cam:82`).
- **Spread forecast and fire values.** They come from `site.json` (sensors N07, N11 and N03 give fires A, C and B), or a plain fire at the place reported. The ML engine replaces this.
- **Weather.** It's fixed (FWI 41, wind 28 km/h towards the south-east). A weather source still has to be chosen.

NASA FIRMS detections are real when `tools/firms.py` has written `watchtower/data/firms.json`. The node reads the file when it changes, and checks every 10 s.

Times come from the PC clock, and the screens count down against their own clock. Keep the phones on network time. On the ESP32, set the clock by NTP, or from the GSM modem when there's no internet.
