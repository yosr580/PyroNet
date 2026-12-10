# PyroNet prototype — Pinout reference (matches the firmware)

Every pin below is the one used by `field_node.ino`, `central_node.ino`, `cam_side.ino` and
`pyronet_frame.h`. Module pin **labels** are given as printed on the common boards; their **order**
can differ between sellers, so always wire by **label**, not by position.
Electrical values are typical datasheet figures, for sizing and checking.

---

## 1. ESP32 DevKit (WROOM-32) — both nodes

**Board facts:** 3.3 V logic (pins are **not** 5 V tolerant) · VIN/5V pin = 5 V input or USB 5 V output ·
3V3 pin = on-board regulator output (powers LoRa, DHT11, SIM800L VDD) · ADC 12-bit, ADC1 pins work with Wi-Fi on.

### Field node (ESP32 #1)

| GPIO | Board label | Connected to | Direction | Code constant | Notes |
|---|---|---|---|---|---|
| 18 | D18 | LoRa **SCK** | out | default SPI bus | VSPI clock |
| 19 | D19 | LoRa **MISO** | in | default SPI bus | |
| 23 | D23 | LoRa **MOSI** | out | default SPI bus | |
| 5 | D5 | LoRa **NSS** | out | `LORA_NSS` (frame.h) | chip select |
| 14 | D14 | LoRa **RST** | out | `LORA_RST` (frame.h) | |
| 26 | D26 | LoRa **DIO0** | in | `LORA_DIO0` (frame.h) | TX/RX done interrupt |
| 34 | D34 | **MQ-2** AO via divider | analog in | `MQ_PINS[0]` | input-only, ADC1, atten 2.5 dB |
| 35 | D35 | **MQ-4** AO via divider | analog in | `MQ_PINS[1]` | input-only, ADC1, atten 2.5 dB |
| 32 | D32 | **MQ-5** AO via divider | analog in | `MQ_PINS[2]` | ADC1, atten 2.5 dB |
| 33 | D33 | **MQ-7** AO via divider | analog in | `MQ_PINS[3]` | ADC1, atten 0 dB (fine range) |
| 21 | D21 | **BME280** SDA | in/out | `I2C_SDA` | I2C data |
| 22 | D22 | **BME280** SCL | out | `I2C_SCL` | I2C clock |
| 27 | D27 | **DHT11** DATA | in/out | `DHT_PIN` | single-wire bus |
| 13 | D13 | **Flame sensor** DO | in | `FLAME_PIN` | digital, LOW = flame (`FLAME_ACTIVE`) |
| 4 | D4 | ESP32-CAM **U0R** | out (UART1 TX) | `CAM_TX_PIN` | 115200 baud |
| 39 | **VN** | ESP32-CAM **U0T** | in (UART1 RX) | `CAM_RX_PIN` | input-only; if the board has no VN, use GPIO16 and set `CAM_RX_PIN` (GPIO13 is the flame sensor) |
| — | 3V3 | LoRa 3V3, BME280 VIN, DHT11 +, flame sensor VCC | power out | — | |
| — | VIN / 5V | power bank +5 V (standalone demo) | power in | — | not with PC USB at the same time |
| — | GND | common ground | — | — | **mandatory link to the power bank GND** |

### Central node (ESP32 #2)

| GPIO | Board label | Connected to | Direction | Code constant | Notes |
|---|---|---|---|---|---|
| 18 / 19 / 23 | D18 / D19 / D23 | LoRa SCK / MISO / MOSI | | default SPI bus | |
| 5 / 14 / 26 | D5 / D14 / D26 | LoRa NSS / RST / DIO0 | | `LORA_NSS` / `LORA_RST` / `LORA_DIO0` | |
| 16 | RX2 / D16 | SIM800L **SIM_TXD** | in (UART2 RX) | `SIM_RX_PIN` | 9600 baud |
| 17 | TX2 / D17 | SIM800L **SIM_RXD** | out (UART2 TX) | `SIM_TX_PIN` | direct (VDD sets 3.3 V logic) |
| 25 | D25 | Buzzer signal (optional) | out | `BUZZER_PIN` | HIGH = on |
| — | 3V3 | LoRa 3V3, SIM800L VDD | power out | — | |
| — | VIN / 5V | power bank +5 V (standalone demo) | power in | — | |
| — | GND | common ground | — | — | |

**Pins deliberately avoided:** 0, 2, 12, 15 (boot strapping) · 6–11 (internal flash) · 1, 3 (USB serial) ·
ADC2 pins for analog (unusable with Wi-Fi on).

---

## 2. SX1278 LoRa module (Ai-Thinker Ra-02 or breakout) — both nodes

**Key specs:** supply **1.8–3.7 V (use 3.3 V only)** · 137–525 MHz, used at **433 MHz** · TX ≈ 120 mA at 20 dBm
(we use 10 dBm) · RX ≈ 11 mA · SPI up to 10 MHz · **never transmit without the antenna**.

| Module label | Function | Connect to | Code |
|---|---|---|---|
| **3.3V** / VCC | supply | ESP32 **3V3** | — |
| **GND** (several) | ground | GND (one is enough) | — |
| **SCK** | SPI clock | GPIO18 | default SPI |
| **MISO** | SPI data out of module | GPIO19 | default SPI |
| **MOSI** | SPI data into module | GPIO23 | default SPI |
| **NSS** (CS) | chip select | GPIO5 | `LORA_NSS` |
| **RESET** / RST | reset | GPIO14 | `LORA_RST` |
| **DIO0** | packet done interrupt | GPIO26 | `LORA_DIO0` |
| DIO1 – DIO5 | other interrupts | not connected | `RADIOLIB_NC` |
| **ANT** | antenna | 433 MHz antenna | — |

Radio settings (`pyronet_frame.h`, identical on both nodes): 433 MHz, BW 125 kHz, SF9, CR 4/7, sync word 0x12, 10 dBm.

---

## 3. MQ gas sensor modules (MQ-2, MQ-4, MQ-5, MQ-7) — field node

**Module pins:** VCC, GND, DO, AO (some boards print A0 / D0).
**Supply:** **5.0 V ± 0.1 V**, heater ≈ 150–180 mA each (≈ 650 mA for four) → from the power bank, not the ESP32.
**AO:** analog output 0 V … ≈ VCC (rises with gas) → **must go through the 10 k / 10 k divider**.
**DO:** comparator output (threshold set by the potentiometer) → **not used**.

| Module label | Function | Connect to |
|---|---|---|
| **VCC** | heater + sensing circuit supply | power bank **+5 V** |
| **GND** | ground | **common GND** |
| **AO** | analog gas signal | divider → ESP32 pin (table below) |
| DO | digital alarm | not connected |

| Sensor | Target gases (datasheet) | Role in PyroNet | ESP32 pin | Code index | Min. threshold |
|---|---|---|---|---|---|
| **MQ-2** | LPG, propane, H₂, smoke | smoke / VOC → **GAS** cue | GPIO34 | `MQ_PINS[0]` | 30 mV |
| **MQ-4** | methane (CH₄), natural gas | pyrolysis methane → **GAS** cue | GPIO35 | `MQ_PINS[1]` | 30 mV |
| **MQ-5** | LPG, natural gas, H₂ | pyrolysis hydrocarbons / H₂ → **GAS** cue | GPIO32 | `MQ_PINS[2]` | 30 mV |
| **MQ-7** | carbon monoxide (CO) | smouldering → **CO** cue | GPIO33 | `MQ_PINS[3]` | 12 mV |

Datasheet notes: preheat ≥ 24–48 h for stable readings (5 min minimum in the code); MQ-7 is specified with a
heater cycle (5 V 60 s / 1.4 V 90 s) — at constant 5 V it is used as a **CO trend** (adaptive threshold).

**Divider (×4):**
```
AO ──[10 kΩ]──┬──► ESP32 GPIO        V_pin = V_AO / 2  (max 2.5 V)      code: MQ_DIVIDER = 2.0
              └──[10 kΩ]──► GND (common)
```

---

## 4. BME280 module (temperature, humidity, pressure) — field node, main climate sensor

**Specs:** supply **3.3 V** (most breakouts accept 3.3–5 V on VIN; use 3.3 V) · temperature −40…85 °C ± 1 °C ·
humidity 0–100 % ± 3 % · pressure 300–1100 hPa ± 1 hPa · I2C address **0x76** (SDO to GND) or **0x77** (SDO to 3V3) ·
the code tries both. ⚠️ A **BMP280** looks identical but has **no humidity** (chip id 0x58): the code then falls back to the DHT11.

| Module label | Function | Connect to | Code |
|---|---|---|---|
| **VIN** / VCC | supply | ESP32 **3V3** | — |
| **GND** | ground | GND | — |
| **SDA** | I2C data | GPIO21 | `I2C_SDA` |
| **SCL** | I2C clock | GPIO22 | `I2C_SCL` |
| CSB / SDO (6-pin boards) | interface / address select | not connected (I2C mode, address set on the board) | `bme.begin(0x76 / 0x77)` |

Role in the firmware: main **temperature, humidity → VPD** and **pressure** (sent in the LoRa frame);
heat cue if it rises +3 °C. Library: **Adafruit BME280 Library** (+ Adafruit Unified Sensor, Adafruit BusIO).
Mount it **out of direct sun and away from the MQ heaters** (they warm the air around them).

---

## 5. DHT11 module — field node (backup + second heat point)

**Specs:** supply **3.3–5.5 V** (use 3.3 V) · temperature 0–50 °C ± 2 °C · humidity 20–90 % ± 5 % ·
max 1 reading per second (code reads every 2 s) · module already includes the pull-up resistor.

| Module label | Function | Connect to | Code |
|---|---|---|---|
| **S** / DATA / OUT | single-wire data | GPIO27 | `DHT_PIN`, type `DHT11` |

Role: **backup** if the BME280 fails, and a **second heat point** (heat cue if either sensor rises +3 °C).
| **+** / VCC | supply | ESP32 **3V3** | — |
| **−** / GND | ground | GND | — |

Bare 4-pin sensor (no module): pin 1 VCC, pin 2 DATA (+ 10 kΩ pull-up to 3V3), pin 3 not connected, pin 4 GND.

---

## 5b. IR flame sensor module (3 pins) — field node

**Specs:** supply 3.3–5 V (**use 3.3 V**, so DO never exceeds 3.3 V) · IR photodiode, 760–1100 nm · viewing angle ≈ 60° ·
range ≈ 1 m for a lighter flame · LM393 comparator, threshold set by the potentiometer · module LED lights on detection.

| Module label | Function | Connect to | Code |
|---|---|---|---|
| **VCC** | supply | ESP32 **3V3** | — |
| **GND** | ground | GND | — |
| **DO** | digital flame output (LOW = flame on most modules) | GPIO13 | `FLAME_PIN`, `FLAME_ACTIVE` |

Role in the firmware: sampled on every loop pass; **FLAME cue** when DO is active in ≥ 20 % of the samples of a
2 s cycle (`FLAME_MIN_FRAC`). Flame alone → SUSPECTED (camera every 8 s); flame + any other cue → FIRE.
Adds 20 to `S_node` and counts as corroboration in the central event score. Point it at the vegetation, shaded
from the sky: direct sunlight and hot lamps can trigger it. Bench check: `tests/flame_test`.

---

## 6. ESP32-CAM (AI Thinker) — field node (one camera)

**Specs:** supply **5 V on the 5V pin** (≈ 180–310 mA with Wi-Fi, peaks higher) · OV2640 camera ·
4 MB PSRAM · no USB → programmed with the ESP32-CAM-MB board · white flash LED on GPIO4 (on the CAM itself).

### Header pins used

| CAM pin label | Function | Connect to |
|---|---|---|
| **5V** | supply input | power bank +5 V (+470 µF) |
| **GND** | ground | common GND |
| **U0R** (GPIO3) | UART RX of the CAM | ← ESP32 **GPIO4** |
| **U0T** (GPIO1) | UART TX of the CAM | → ESP32 **GPIO39 (VN)** |
| 3V3, VCC, IO0, IO2, IO4, IO12–IO16 | — | not connected |

UART: 115200 baud, commands `PING`, `SNAP`, `IMG` (see `cam_side.ino`). **Unplug U0R/U0T during upload.**

### Internal camera pins (fixed by the AI Thinker board, set in `cam_side.ino`)

| Signal | GPIO | Signal | GPIO |
|---|---|---|---|
| PWDN | 32 | Y9 / Y8 / Y7 / Y6 | 35 / 34 / 39 / 36 |
| RESET | −1 (not used) | Y5 / Y4 / Y3 / Y2 | 21 / 19 / 18 / 5 |
| XCLK | 0 | VSYNC | 25 |
| SIOD (SDA) | 26 | HREF | 23 |
| SIOC (SCL) | 27 | PCLK | 22 |

Camera settings: JPEG 320×240, quality 12, 2 frame buffers in PSRAM; analysis at 80×60 grayscale.
Network: joins `PyroNet-NET` (created by the central node) with a **fixed address**: field camera **http://192.168.4.200** (`CAM_IP_LAST`); reconnects by itself and announces itself to the central node every 30 s (online / offline on the Watchtower page). Page on port 80, stream on port 81 (`:81/stream`).

---

## 7. SIM800L V2.2 (5 V version) — central node

**Specs:** module input **5 V** (on-board regulator) · **peaks up to 2 A** during transmission → 2 A port +
1000 µF at the module · quad-band 2G GSM · logic level set by **VDD** · 9600 baud (auto-baud) ·
LED: blinking every 1 s = searching, **every 3 s = registered**.

| Module label | Function | Connect to | Code |
|---|---|---|---|
| **5V** / VCC | supply | power bank +5 V + 1000 µF | — |
| **GND** | ground | common GND | — |
| **VDD** | logic level reference | ESP32 **3V3** | — |
| **SIM_TXD** / TXD | data from module | GPIO16 | `SIM_RX_PIN` |
| **SIM_RXD** / RXD | data into module | GPIO17 | `SIM_TX_PIN` |
| RST, RING, DTR, MIC±, SPK± | — | not connected | — |
| Antenna (u.FL / spring) | GSM antenna | fitted | — |

SIM card: 2G-capable, credit, **PIN disabled**. Alert numbers: on **http://192.168.4.1/sms** (saved in flash, *Send a test SMS* button), or the defaults `ALERT_NUMBERS[]` in `central_node.ino`. `SIM_PIN` if the card still has a PIN.

---

## 8. Buzzer module (optional) — central node

| Module label | Connect to | Code |
|---|---|---|
| **S** / I/O / SIG | GPIO25 | `BUZZER_PIN` (HIGH = on) |
| **VCC** | 3V3 (or 5 V if the module requires it) | — |
| **GND** | GND | — |

Use an **active** buzzer module (sounds with a DC level). A bare buzzer > 20 mA needs a transistor.

---

## 9. Power wiring

| Item | Connect to | Notes |
|---|---|---|
| Power bank cut USB cable **red** | 5 V rail | check 5.0–5.2 V with the multimeter |
| Power bank cut USB cable **black** | GND rail **and** ESP32 GND | common ground is mandatory |
| Green / white wires | insulate | data lines, unused |
| 1000 µF capacitor | SIM800L 5V–GND | **+** leg to 5 V |
| 470–1000 µF capacitor | ESP32-CAM 5V–GND | **+** leg to 5 V |
| ESP32 USB | PC during tests | for the Serial Monitor |
| ESP32 VIN | power bank 5 V for the standalone demo | unplug the PC then |

**Never:** 5 V on any ESP32 GPIO or 3V3 pin · 5 V on LoRa, DHT11 or the flame sensor · LoRa transmit without antenna ·
MQ AO straight to the ESP32 without its divider · 5 V on the BME280 SDA/SCL lines.
