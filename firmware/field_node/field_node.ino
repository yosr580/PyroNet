/*
  PyroNet - FIELD NODE (ESP32 #1)
  Report §3.5.2 "Local risk on the node": heated vegetation pyrolyses and releases VOCs, CO and
  aerosols before any flame. The node reads that air signature and decides locally.

  - Reads MQ-2, MQ-4, MQ-5 (VOC / pyrolysis gases / smoke), MQ-7 (CO)
  - Climate: BME280 (main: T, RH, pressure -> VPD) + DHT11 (backup and second heat point)
  - Adaptive baseline + noise threshold per MQ, CUSUM for slow drifts
  - Cues: GAS, CO, HEAT (BME280 or DHT11 +3 C), CAM (camera plume growth), DRIFT (CUSUM)
  - Local risk score S_node 0-100 (gradient-boosted trees from risk_model.h, rule-based fallback)
  - Level: WATCH = 1 cue | SUSPECTED = strong gas or 2 gas sensors | CONFIRMED (FIRE) = 2 different cues,
    held in 3 of the last 5 cycles
  - Camera: SNAP (plume-growth verdict) + IMG (photo forwarded to the PC over USB)
  - LoRa: 26-byte frame to the central node with ACK and 3 retries;
    every 10 s, 5 s when SUSPECTED, 3 s when FIRE, immediately on any level change

  Board "ESP32 Dev Module", USB 115200.
  Libraries: RadioLib, "DHT sensor library" (Adafruit), "Adafruit BME280 Library" (+ Unified Sensor, BusIO).
  pyronet_frame.h must be in the same folder.
  Pins: LoRa SCK18 MISO19 MOSI23 NSS5 RST14 DIO0 26 (3V3)
        MQ2 34 | MQ4 35 | MQ5 32 | MQ7 33 (each AO through a 10k/10k divider)
        BME280 SDA 21, SCL 22 (3V3, I2C address 0x76 or 0x77)
        DHT11 DATA 27 (3V3) | CAM: ESP TX 4 -> U0R, ESP RX 39 (VN) <- U0T
*/

#include <RadioLib.h>
#include <DHT.h>
#include <Wire.h>
#include <Adafruit_BME280.h>
#include "base64.h"
#include "pyronet_frame.h"

// ---------- local risk model (report §3.5.2) ----------
// Feature vector computed every cycle. The SAME vector is logged on USB ("FEAT,..." lines) to
// build the bench recordings (ml/risk_model/collect_serial.py) and fed to the gradient-boosted
// trees trained in ml/risk_model/pyronet-gas-risk-model.ipynb (Kaggle). The notebook replays
// this exact computation on public MOX datasets; every gas value is in multiples of the channel's
// own alarm threshold and the 4 MQ channels are summarised by order statistics, so the model does
// not depend on the sensor type. Copy the generated risk_model.h next to this file; the model then
// replaces the rule-based S_node automatically. Do not reorder the features without retraining.
#define N_FEATURES 12
static const char* FEATURE_NAMES[N_FEATURES] = {
  "gas_max", "gas_2nd", "gas_mean", "gas_n_over",  // deviation / threshold: largest, 2nd, mean, count > 1
  "rise_max", "rise_mean",                         // 30 s change / threshold: largest, mean
  "cusum_max",                                     // largest CUSUM / (10 x threshold)
  "t_rise", "dt30", "drh30",                       // degC above baseline (>= 0), degC and %RH change in 30 s
  "co_dev", "co_rise"                              // MQ-7 (CO) deviation / threshold and 30 s change / threshold
};
const int CO_CH = 3;                               // MQ-7 index in MQ_PINS
const float DEV_CAP = 50.0f;                       // same clipping as in the notebook
#if __has_include("risk_model.h")
  #include "risk_model.h"                          // generated: risk_model_predict_proba(), RISK_MODEL_*
  #define HAVE_RISK_MODEL 1
  static_assert(RISK_MODEL_N_FEATURES == N_FEATURES, "risk_model.h was trained on another feature set");
#else
  #define HAVE_RISK_MODEL 0
#endif

#define NODE_ID     1
#define DHT_PIN     27
#define I2C_SDA     21
#define I2C_SCL     22
#define CAM_TX_PIN  4
#define CAM_RX_PIN  39

// ---------- timing ----------
const uint32_t SENSOR_PERIOD_MS   = 2000;
const uint32_t LORA_PERIOD_MS[4]  = {10000, 10000, 5000, 3000};   // per level
const uint32_t CAM_PERIOD_SLOW_MS = 30000;   // Sentinel / Watch
const uint32_t CAM_PERIOD_FAST_MS = 8000;    // Suspected / Confirmed
const uint32_t WARMUP_MS          = 300000;  // 5 min MQ heating (reduce if already hot)
const uint32_t BASELINE_MS        = 60000;   // 60 s clean-air baseline + noise

// ---------- detection settings (from bench tests) ----------
const float MQ_MIN_DELTA[4] = {30, 30, 30, 12};   // mV on AO: MQ2, MQ4, MQ5, MQ7
const float K_SIGMA         = 3.0;
const float SMOOTH          = 0.4;
const float DRIFT           = 0.004;
const float TEMP_RISE_FIRE  = 3.0;                 // degC
const float CAM_PROB_MIN    = 0.5;                 // camera smoke verdict threshold
const adc_attenuation_t MQ_ATTEN[4] = {ADC_2_5db, ADC_2_5db, ADC_2_5db, ADC_0db};
const float MQ_DIVIDER = 2.0;
const size_t MAX_IMG   = 30000;

SX1278 radio = new Module(LORA_NSS, LORA_DIO0, LORA_RST, RADIOLIB_NC);
DHT dht(DHT_PIN, DHT11);
Adafruit_BME280 bme;
HardwareSerial cam(1);

const uint8_t MQ_PINS[4] = {34, 35, 32, 33};
float  mqMv[4], mqBase[4], mqNoise[4], mqDelta[4], mqThr[4], mqDev[4], mqCusum[4];
bool   mqCue[4] = {false};
double mqSum[4] = {0}, mqSumSq[4] = {0};
uint32_t baseCount = 0;
bool calibrating = true, firstRead = true;
uint8_t cues = 0, sNode = 0;

// climate: tempC / rh = main values (BME280 if present, else DHT11)
float tempC = NAN, rh = NAN, vpd = 0, pressHpa = 0;
float bmeT = NAN, bmeH = NAN, dhtT = NAN, dhtH = NAN;
float bmeTBase = NAN, dhtTBase = NAN;
bool bmePresent = false, bmeOk = false, dhtOk = false, climOk = false;
bool camOk = false, camSmoke = false;
float camProb = 0; int camBearing = 0;
uint16_t lastImgBytes = 0, seq = 0;
uint8_t level = 0, history[5] = {0}, histIdx = 0;

uint32_t tSensor = 0, tLora = 0, tCam = 0;

// history for 30 s slopes (15 cycles x 2 s)
#define HIST_N 15
float mqHist[4][HIST_N], tHist[HIST_N], rhHist[HIST_N];
int histPos = 0, histFill = 0;
float feat[N_FEATURES];
float pFire = 0;                                   // model output (fire class probability)
bool forceSend = false, forceCam = true;

// ================= sensors =================
float readMq_mV(uint8_t pin) {
  uint32_t s = 0;
  for (int i = 0; i < 16; i++) { s += analogReadMilliVolts(pin); delayMicroseconds(300); }
  return (s / 16.0f) * MQ_DIVIDER;
}

// largest temperature rise among the climate sensors (they can sit at different places)
float maxTempRise() {
  float r = 0;
  if (bmeOk && !isnan(bmeTBase)) r = max(r, bmeT - bmeTBase);
  if (dhtOk && !isnan(dhtTBase)) r = max(r, dhtT - dhtTBase);
  return r;
}

void computeFeatures() {
  int old = (histPos + HIST_N - (histFill < HIST_N ? histFill : HIST_N)) % HIST_N;   // oldest sample
  float dev[4], rise4[4], best = -1e9f, second = -1e9f, devSum = 0, riseMax = -1e9f, riseSum = 0, cus = 0;
  int nOver = 0;
  for (int i = 0; i < 4; i++) {
    float thr = mqThr[i] > 0 ? mqThr[i] : MQ_MIN_DELTA[i];
    dev[i] = calibrating ? 0 : constrain(mqDelta[i] / thr, -DEV_CAP, DEV_CAP);
    float rise = (histFill > 0) ? constrain((mqMv[i] - mqHist[i][old]) / thr, -DEV_CAP, DEV_CAP) : 0;
    rise4[i] = rise;
    if (dev[i] > best) { second = best; best = dev[i]; } else if (dev[i] > second) second = dev[i];
    devSum += dev[i];
    riseMax = max(riseMax, rise); riseSum += rise;
    if (!calibrating && mqDelta[i] > thr) nOver++;
    cus = max(cus, mqCusum[i] / (10 * thr));
  }
  feat[0] = best;
  feat[1] = second;
  feat[2] = devSum / 4;
  feat[3] = nOver;
  feat[4] = riseMax;
  feat[5] = riseSum / 4;
  feat[6] = calibrating ? 0 : min(cus, DEV_CAP);
  feat[7] = maxTempRise();
  feat[8] = (histFill > 0 && climOk) ? tempC - tHist[old] : 0;
  feat[9] = (histFill > 0 && climOk) ? rh - rhHist[old] : 0;
  feat[10] = dev[CO_CH];
  feat[11] = rise4[CO_CH];
  // push the current sample into the 30 s history
  for (int i = 0; i < 4; i++) mqHist[i][histPos] = mqMv[i];
  tHist[histPos] = climOk ? tempC : 0;
  rhHist[histPos] = climOk ? rh : 0;
  histPos = (histPos + 1) % HIST_N;
  if (histFill < HIST_N) histFill++;
}

// Local risk score 0-100 from the air signature, heat and dryness
uint8_t computeSNode() {
  if (calibrating) return 0;
#if HAVE_RISK_MODEL
  float proba[RISK_MODEL_N_CLASSES];
  risk_model_predict_proba(feat, proba);
  pFire = proba[RISK_MODEL_FIRE_CLASS];
  return (uint8_t)constrain(lroundf(100 * pFire), 0, 100);
#endif
  float gasR = 0;
  for (int i = 0; i < 3; i++) gasR = max(gasR, mqDelta[i] / mqThr[i]);
  float coR   = mqDelta[3] / mqThr[3];
  float tRise = maxTempRise();
  float s = 35 * constrain(gasR / 2, 0.0f, 1.0f)                      // VOC / pyrolysis gases / smoke
          + 30 * constrain(coR / 2, 0.0f, 1.0f)                       // CO (smouldering)
          + 20 * constrain(tRise / (2 * TEMP_RISE_FIRE), 0.0f, 1.0f)  // heat
          + 10 * constrain(vpd / 3.0f, 0.0f, 1.0f)                    // drying power of the air
          + ((cues & CUE_DRIFT) ? 5 : 0);                             // slow persistent rise
  return (uint8_t)constrain(lroundf(s), 0, 100);
}

uint8_t candidateLevel() {
  if (calibrating) return 0;
  int gasCount = mqCue[0] + mqCue[1] + mqCue[2];
  bool strongGas = false;
  for (int i = 0; i < 3; i++) if (mqDelta[i] > 2 * mqThr[i]) strongGas = true;
  int kinds = ((cues & (CUE_GAS | CUE_DRIFT)) ? 1 : 0) + ((cues & CUE_CO) ? 1 : 0) +
              ((cues & CUE_HEAT) ? 1 : 0) + ((cues & CUE_CAM) ? 1 : 0);
  if (kinds >= 2) return 3;                         // two independent cues = FIRE
#if HAVE_RISK_MODEL
  if (pFire >= RISK_MODEL_THRESHOLD) return 2;      // fire-like gas signature (trained model)
#endif
  if (strongGas || gasCount >= 2) return 2;
  if (kinds >= 1) return 1;
  return 0;
}

uint8_t filteredLevel() {                           // "3 of 5 windows"
  for (int L = 3; L >= 1; L--) {
    int n = 0;
    for (int i = 0; i < 5; i++) if (history[i] >= L) n++;
    if (n >= 3) return L;
  }
  return 0;
}

float mqRaw[4];                                    // last unsmoothed AO reading (mV), sent on the RAW line

void readSensors() {
  uint32_t now = millis();
  for (int i = 0; i < 4; i++) {
    float ao = readMq_mV(MQ_PINS[i]);
    mqRaw[i] = ao;
    mqMv[i] = firstRead ? ao : SMOOTH * ao + (1 - SMOOTH) * mqMv[i];
  }
  firstRead = false;

  // BME280 (main) + DHT11 (backup / second heat point)
  if (bmePresent) {
    bmeT = bme.readTemperature(); bmeH = bme.readHumidity(); pressHpa = bme.readPressure() / 100.0f;
    bmeOk = !isnan(bmeT) && !isnan(bmeH) && bmeH > 0 && pressHpa > 300;
  }
  dhtT = dht.readTemperature(); dhtH = dht.readHumidity();
  dhtOk = !isnan(dhtT) && !isnan(dhtH);
  climOk = bmeOk || dhtOk;
  if (bmeOk)      { tempC = bmeT; rh = bmeH; }
  else if (dhtOk) { tempC = dhtT; rh = dhtH; }
  if (climOk) {
    float es = 0.6108 * exp(17.27 * tempC / (tempC + 237.3));
    vpd = es * (1.0 - rh / 100.0);
  }

  if (now >= WARMUP_MS && now < WARMUP_MS + BASELINE_MS) {
    for (int i = 0; i < 4; i++) { mqSum[i] += mqMv[i]; mqSumSq[i] += (double)mqMv[i] * mqMv[i]; }
    baseCount++;
  } else if (now >= WARMUP_MS + BASELINE_MS && calibrating && baseCount > 0) {
    for (int i = 0; i < 4; i++) {
      mqBase[i]  = mqSum[i] / baseCount;
      mqNoise[i] = sqrt(max(0.0, mqSumSq[i] / baseCount - (double)mqBase[i] * mqBase[i]));
      mqCusum[i] = 0;
    }
    calibrating = false;
    if (bmeOk) bmeTBase = bmeT;
    if (dhtOk) dhtTBase = dhtT;
    Serial.println("[BASE] baseline learned (AO mV / noise / alarm threshold):");
    for (int i = 0; i < 4; i++)
      Serial.printf("       %s  %.0f mV / %.1f mV / +%.0f mV\n", MQ_NAMES[i], mqBase[i], mqNoise[i],
                    max(K_SIGMA * mqNoise[i], MQ_MIN_DELTA[i]));
    if (bmeOk) Serial.printf("       BME280 %.1f C, %.0f %%, %.1f hPa\n", bmeT, bmeH, pressHpa);
    if (dhtOk) Serial.printf("       DHT11  %.1f C, %.0f %%\n", dhtT, dhtH);
    Serial.printf("       heat cue when a sensor rises +%.0f C\n", TEMP_RISE_FIRE);
  }

  bool drift = false;
  for (int i = 0; i < 4; i++) {
    if (calibrating) { mqDelta[i] = 0; mqDev[i] = 0; mqCue[i] = false; continue; }
    mqThr[i]   = max(K_SIGMA * mqNoise[i], MQ_MIN_DELTA[i]);
    mqDelta[i] = mqMv[i] - mqBase[i];
    mqDev[i]   = mqBase[i] > 1 ? 100.0f * mqDelta[i] / mqBase[i] : 0;
    mqCue[i]   = mqDelta[i] > mqThr[i];
    // CUSUM: accumulates small positive excesses that stay below the instant threshold
    mqCusum[i] = max(0.0f, mqCusum[i] + mqDelta[i] - mqThr[i] / 2);
    if (mqCusum[i] > 10 * mqThr[i]) drift = true;
    if (mqDelta[i] < mqThr[i] / 2 && mqCusum[i] == 0) mqBase[i] += DRIFT * (mqMv[i] - mqBase[i]);
  }

  cues = 0;
  if (!calibrating) {
    if (mqCue[0] || mqCue[1] || mqCue[2]) cues |= CUE_GAS;
    if (mqCue[3]) cues |= CUE_CO;
    if (maxTempRise() >= TEMP_RISE_FIRE) cues |= CUE_HEAT;
    if (camSmoke) cues |= CUE_CAM;
    if (drift) cues |= CUE_DRIFT;
  }
  computeFeatures();
  sNode = computeSNode();

  history[histIdx] = candidateLevel();
  histIdx = (histIdx + 1) % 5;
  level = filteredLevel();
}

// one CSV line per cycle for the bench recordings: FEAT,<ms>,<calibrating>,<cues>,<level>,<12 features>
void printFeatures() {
  Serial.printf("FEAT,%lu,%d,%u,%u", (unsigned long)millis(), calibrating ? 1 : 0, cues, level);
  for (int i = 0; i < N_FEATURES; i++) Serial.printf(",%.4f", feat[i]);
  Serial.println();
}

// raw sensor line for the PC pipeline (pc/pyronet_pc): the PC recomputes the features itself
// RAW,<ms>,<mq2>,<mq4>,<mq5>,<mq7> (mV on AO),<bmeT>,<bmeRH>,<hPa>,<dhtT>,<dhtRH>  (nan when absent)
void printRaw() {
  Serial.printf("RAW,%lu,%.1f,%.1f,%.1f,%.1f", (unsigned long)millis(), mqRaw[0], mqRaw[1], mqRaw[2], mqRaw[3]);
  if (bmeOk) Serial.printf(",%.2f,%.1f,%.1f", bmeT, bmeH, pressHpa); else Serial.print(",nan,nan,nan");
  if (dhtOk) Serial.printf(",%.1f,%.0f", dhtT, dhtH); else Serial.print(",nan,nan");
  Serial.println();
}

void printSensors() {
  if (bmeOk) Serial.printf("[SENS] BME %.1fC %.0f%% %.0fhPa", bmeT, bmeH, pressHpa);
  else       Serial.print("[SENS] BME --");
  if (dhtOk) Serial.printf(" | DHT %.1fC %.0f%%", dhtT, dhtH);
  else       Serial.print(" | DHT --");
  if (climOk) Serial.printf(" | VPD %.2fkPa | ", vpd);
  else        Serial.print(" | no T/RH | ");
  for (int i = 0; i < 4; i++)
    Serial.printf("%s=%.0fmV(%+.0f)%s ", MQ_NAMES[i], mqMv[i], mqDelta[i], mqCue[i] ? "*" : "");
  if (calibrating) {
    uint32_t now = millis();
    uint32_t left = (now < WARMUP_MS) ? (WARMUP_MS - now) / 1000 : (WARMUP_MS + BASELINE_MS - now) / 1000;
    Serial.printf("| %s %lus\n", now < WARMUP_MS ? "WARM-UP" : "BASELINE (keep smoke away)", (unsigned long)left);
  } else {
    Serial.printf("| cues:%s%s%s%s%s | S_node=%u | level=%s%s\n",
                  (cues & CUE_GAS) ? " GAS" : "", (cues & CUE_CO) ? " CO" : "",
                  (cues & CUE_HEAT) ? " HEAT" : "", (cues & CUE_CAM) ? " CAM" : "",
                  (cues & CUE_DRIFT) ? " DRIFT" : "", sNode,
                  LEVEL_NAMES[level], level >= 3 ? "  >>> FIRE DETECTED <<<" : "");
  }
}

// ================= camera =================
String readCamLine(uint32_t timeoutMs) {
  uint32_t t0 = millis();
  String line;
  while (millis() - t0 < timeoutMs) {
    while (cam.available()) {
      char ch = cam.read();
      if (ch == '\n') { line.trim(); if (line.startsWith("CAM,")) return line; line = ""; }
      else if (ch != '\r' && line.length() < 200) line += ch;
    }
    delay(1);
  }
  return "";
}

// SNAP -> "CAM,SNAP,<id>,<bytes>,<w>x<h>,<verdict>,<prob>,<bearing>"
void cameraVerdict() {
  while (cam.available()) cam.read();
  cam.print("SNAP\n");
  String r = readCamLine(8000);                     // 3 frames are analysed (~3 s)
  if (!r.startsWith("CAM,SNAP,")) { camOk = false; camSmoke = false; Serial.println("[CAM] no verdict"); return; }
  int p[8], n = 0, from = 0;
  while (n < 8) { int k = r.indexOf(',', from); if (k < 0) break; p[n++] = k; from = k + 1; }
  if (n < 7) { camSmoke = false; return; }
  String verdict = r.substring(p[5] + 1, p[6]);
  camProb    = r.substring(p[6] + 1, p[7]).toFloat();
  camBearing = r.substring(p[7] + 1).toInt();
  camSmoke   = ((verdict == "SMOKE" || verdict == "FIRE") && camProb >= CAM_PROB_MIN);   // FIRE = CNN verdict
  camOk = true;
  Serial.printf("[CAM] verdict %s p=%.2f bearing %+d deg%s\n", verdict.c_str(), camProb, camBearing,
                camSmoke ? "  -> CAM cue" : "");
}

void captureImage() {
  while (cam.available()) cam.read();
  cam.print("IMG\n");
  String header = readCamLine(5000);
  if (!header.startsWith("CAM,IMG,")) { camOk = false; Serial.println("[CAM] no image"); return; }
  size_t len = header.substring(header.lastIndexOf(',') + 1).toInt();
  if (len == 0 || len > MAX_IMG) { camOk = false; Serial.printf("[CAM] bad size %u\n", len); return; }
  uint8_t* img = (uint8_t*)malloc(len);
  if (!img) { Serial.println("[CAM] out of memory"); return; }
  size_t got = 0;
  uint32_t t0 = millis();
  while (got < len && millis() - t0 < 5000) {
    while (cam.available() && got < len) img[got++] = cam.read();
    delay(1);
  }
  bool ok = got == len && img[0] == 0xFF && img[1] == 0xD8 && img[len - 2] == 0xFF && img[len - 1] == 0xD9;
  lastImgBytes = ok ? len : 0;
  Serial.printf("[CAM] image %u/%u bytes %s\n", got, len, ok ? "OK" : "CORRUPTED");
  if (ok) {
    Serial.printf("IMG,%u,data:image/jpeg;base64,", len);      // for pc_viewer.py
    Serial.println(base64::encode(img, len));
  }
  free(img);
}

// ================= LoRa =================
bool sendFrame() {
  PyroFrame f = {};
  f.magic      = PYRO_MAGIC;
  f.nodeId     = NODE_ID;
  f.seq        = seq++;
  f.level      = level;
  f.flags      = (calibrating ? FLAG_CALIBRATING : 0) | (climOk ? FLAG_DHT_OK : 0) | (camOk ? FLAG_CAM_OK : 0) |
                 (bmeOk ? FLAG_BME_OK : 0);
  f.cues       = cues;
  f.sNode      = sNode;
  f.temp_x10   = climOk ? (int16_t)lroundf(tempC * 10) : INT16_MIN;
  f.rh         = climOk ? (uint8_t)lroundf(rh) : 255;
  f.vpd_x10    = (uint8_t)constrain(lroundf(vpd * 10), 0, 255);
  for (int i = 0; i < 4; i++) f.mqDev_x10[i] = (int16_t)constrain(lroundf(mqDev[i] * 10), -32000, 32000);
  f.imgBytes   = lastImgBytes;
  f.camProb    = (uint8_t)constrain(lroundf(camProb * 100), 0, 100);
  f.camBearing = (int8_t)constrain(camBearing, -90, 90);
  f.press_x10  = bmeOk ? (uint16_t)lroundf(pressHpa * 10) : 0;
  f.crc        = crc16((uint8_t*)&f, sizeof(f) - 2);

  for (int attempt = 1; attempt <= 3; attempt++) {
    int st = radio.transmit((uint8_t*)&f, sizeof(f));
    if (st != RADIOLIB_ERR_NONE) { Serial.printf("[LORA] transmit error %d\n", st); continue; }
    uint8_t ack[4] = {0};
    st = radio.receive(ack, sizeof(ack), 1500);
    if (st == RADIOLIB_ERR_NONE && ack[0] == PYRO_ACK && ack[1] == NODE_ID &&
        (uint16_t)(ack[2] | (ack[3] << 8)) == f.seq) {
      Serial.printf("[LORA] frame #%u (%s, S_node %u) sent, ACK OK on try %d | RSSI %.1f dBm\n",
                    f.seq, LEVEL_NAMES[f.level], f.sNode, attempt, radio.getRSSI());
      return true;
    }
    Serial.printf("[LORA] frame #%u: no ACK (try %d/3)\n", f.seq, attempt);
    delay(random(100, 400));
  }
  Serial.printf("[LORA] frame #%u LOST: central node not answering\n", f.seq);
  return false;
}

// ================= main =================
void setup() {
  Serial.begin(115200);
  delay(1000);
  Serial.println("\n=== PyroNet FIELD NODE ===");
  Serial.printf("[MODEL] local risk: %s\n", HAVE_RISK_MODEL ? "gradient-boosted trees (risk_model.h)" : "rule-based S_node (no risk_model.h yet)");
  Serial.print("FEATNAMES,ms,calibrating,cues,level");
  for (int i = 0; i < N_FEATURES; i++) Serial.printf(",%s", FEATURE_NAMES[i]);
  Serial.println();

  analogReadResolution(12);
  for (int i = 0; i < 4; i++) analogSetPinAttenuation(MQ_PINS[i], MQ_ATTEN[i]);
  dht.begin();
  Wire.begin(I2C_SDA, I2C_SCL);
  bmePresent = bme.begin(0x76, &Wire) || bme.begin(0x77, &Wire);
  if (bmePresent) Serial.println("[BME280] found");
  else Serial.println("[BME280] not found (check SDA 21 / SCL 22 / 3V3; a BMP280 has no humidity) -> using DHT11");
  cam.setRxBufferSize(MAX_IMG + 512);
  cam.begin(115200, SERIAL_8N1, CAM_RX_PIN, CAM_TX_PIN);

  ConfigLoRa_t cfg;
  cfg.frequency       = RADIOLIB_UNIT_MEGA(LORA_FREQ_MHZ);
  cfg.bandwidth       = RADIOLIB_UNIT_KILO(LORA_BW_KHZ);
  cfg.spreadingFactor = LORA_SF;
  cfg.codingRate      = LORA_CR;
  cfg.syncWord        = LORA_SYNC;
  cfg.power           = LORA_POWER;
  int st = radio.begin(cfg);
  if (st != RADIOLIB_ERR_NONE) {
    Serial.printf("[LORA] init failed, code %d -> check wiring\n", st);
    while (true) delay(1000);
  }
  Serial.printf("[LORA] OK %d MHz SF%d | MQ warm-up %lus then baseline %lus\n",
                LORA_FREQ_MHZ, LORA_SF, WARMUP_MS / 1000, BASELINE_MS / 1000);
  randomSeed(esp_random());

  for (int i = 0; i < 10; i++) {                   // the CAM joins Wi-Fi at boot (up to 15 s)
    while (cam.available()) cam.read();
    cam.print("PING\n");
    String r = readCamLine(2000);
    if (r.startsWith("CAM,PONG,")) {
      Serial.printf("[CAM] online. Live view: http://%s/  (Wi-Fi PyroNet-NET)\n",
                    r.substring(r.lastIndexOf(',') + 1).c_str());
      break;
    }
    if (i == 9) Serial.println("[CAM] no answer yet (check wiring / CAM power)");
  }
}

void loop() {
  uint32_t now = millis();

  if (now - tSensor >= SENSOR_PERIOD_MS) {
    tSensor = now;
    uint8_t old = level;
    readSensors();
    printSensors();
    printFeatures();
    printRaw();
    if (level != old) {
      Serial.printf("[LEVEL] %s -> %s\n", LEVEL_NAMES[old], LEVEL_NAMES[level]);
      if (level >= 3) {
        Serial.println("#########################################");
        Serial.println("#####        FIRE DETECTED !        #####");
        Serial.println("#########################################");
      } else if (old >= 3) {
        Serial.println("[FIRE] cleared: back below the fire condition");
      }
      forceSend = true;
      if (level >= 1) forceCam = true;
    }
  }

  uint32_t camPeriod = (level >= 2) ? CAM_PERIOD_FAST_MS : CAM_PERIOD_SLOW_MS;
  if (forceCam || now - tCam >= camPeriod) {
    tCam = now; forceCam = false;
    cameraVerdict();
    captureImage();
  }

  if (forceSend || now - tLora >= LORA_PERIOD_MS[level]) {
    tLora = now; forceSend = false;
    sendFrame();
  }
}
