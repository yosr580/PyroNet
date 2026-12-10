# PyroNet hardware tests (before the dashboard)

Test every part on its own first, then together, then the radio link. Only when everything here passes,
upload `field_node.ino`, `central_node.ino` and `cam_side.ino` and connect the dashboard.

Arduino IDE: board **ESP32 Dev Module** for both ESP32s, **AI Thinker ESP32-CAM** for the cameras.
Serial Monitor **115200 baud**, line ending **Newline**.
Libraries: RadioLib, Adafruit BME280 (+ Adafruit Unified Sensor, Adafruit BusIO), DHT sensor library.

## 0. Power check (multimeter, nothing connected)

| Check | Pass |
|---|---|
| Cut USB cable red-black | 5.0–5.2 V, polarity identified |
| ESP32 3V3 pin (board on USB) | 3.2–3.4 V |
| Power bank GND linked to each ESP32 GND | 0 Ω |

## 1. Field node (ESP32 #1)

| # | Sketch | Part | Pass |
|---|---|---|---|
| 1 | `bme280_test` | BME280 + DHT11 | I2C scan shows 0x76 or 0x77, both sensors give a sensible T / RH; breathing on them raises RH |
| 2 | `mq2_test` | MQ-2 (GPIO34) | after 5 min warm-up, stable AO; lighter gas (unlit) → "GAS / SMOKE DETECTED" |
| 3 | `mq45_test` | MQ-4 (GPIO35) + MQ-5 (GPIO32) | baseline learned; lighter gas → "DETECTED" on MQ-5 (MQ-4 reacts less) |
| 4 | `mq7_sensitive` | MQ-7 (GPIO33) | baseline learned; smouldering cotton / extinguished match → "CO / GAS DETECTED" |
| 5 | `flame_test` | Flame sensor (GPIO13) | lighter at 20–50 cm → FLAME; window / lamp → no flame |
| 6 | `field_sensors_all` | everything above together | all lines "ok", no SATURATED, no read failed |
| 7 | `cam_uart_test` | ESP32-CAM link (GPIO4 / GPIO39) | PING answered, SNAP gives 320x240, IMG = valid JPEG |

For test 7, upload `../cam_side/cam_side.ino` to the ESP32-CAM first (with the ESP32-CAM-MB board,
U0R/U0T unplugged). The CAM joins Wi-Fi `PyroNet-NET`, which the central node creates: without the
central node running, PING still works but answers `offline` and there is no live view. With the central
node on, the camera joins within ~30 s at the fixed address http://192.168.4.200.

## 2. Central node (ESP32 #2)

| # | Sketch | Part | Pass |
|---|---|---|---|
| 8 | `buzzer_test` | Buzzer (GPIO25) | 3 beeps at start; `on` / `off` / `alarm` work |
| 9 | `sim800l_test` | SIM800L (GPIO16 / GPIO17) | AT OK, SIM READY, CSQ ≥ 10, registered, supply ≥ 3.5 V; `#sms` → SMS received on the phone, no reset |

## 3. Link between the nodes

| # | Sketch | Pass |
|---|---|---|
| 10 | `lora_link_test` (`ROLE_FIELD 1` on the field board, `0` on the central board) | bench: ACK rate ~100 %, RSSI −30…−60 dBm; then note RSSI / SNR / loss at 50 m, 100 m, 200 m… |

## 4. Then the real firmware

1. `cam_side.ino` on the field ESP32-CAM (fixed address http://192.168.4.200).
2. `central_node.ino` → phone joins `PyroNet-NET`, opens the page.
3. `field_node.ino` → frames arrive on the central node, then follow `docs/TEST_SCENARIOS.md`.

## If something fails

| Symptom | Usual cause |
|---|---|
| MQ raw 4095 / SATURATED | missing divider, or no common GND between power bank and ESP32 |
| MQ ~0 V | AO wire loose, or the module has no 5 V |
| BME280 not found, scan shows 0x76 | it is a BMP280 (no humidity), the firmware falls back to the DHT11 |
| LoRa code −2 | SPI wiring (NSS / SCK / MISO / MOSI / RST) or no 3V3 |
| LoRa works at 1 m only | no antenna, or the two boards have different settings |
| SIM800L resets when sending | supply: 2 A port, 1000 µF at the module, short thick wires |
| CAM no answer | U0R/U0T swapped, no common GND, or `cam_side.ino` not uploaded |
| Flame always ON | potentiometer too sensitive, sunlight, or the module is active-high (`FLAME_ACTIVE HIGH`) |
