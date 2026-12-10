/*
  PyroNet - FIELD NODE (ESP32 #1)
  Report §3.5.2 "Local risk on the node": heated vegetation pyrolyses and releases VOCs, CO and
  aerosols before any flame. The node reads that air signature and decides locally.

  - Reads MQ-2, MQ-4, MQ-5 (VOC / pyrolysis gases / smoke), MQ-7 (CO)
  - Climate: BME280 (main: T, RH, pressure -> VPD) + DHT11 (backup and second heat point)
  - IR flame sensor (3-pin module, digital DO), sampled continuously between sensor cycles
  - Self-calibration at power-on (and on 'c' over USB): MQ warm-up until the readings are stable,
    60-s clean-air baseline checked for drift (retried up to 3 times), faulty MQ excluded,
    flame sensor muted if it is on during the baseline (sunlight / potentiometer)
  - Adaptive baseline + noise threshold per MQ, CUSUM for slow drifts
  - Cues: GAS, CO, HEAT (BME280 or DHT11 +3 C), CAM (camera plume growth), DRIFT (CUSUM),
    FLAME (flame sensor active in >= 20 % of the samples of the cycle)
  - Local risk score S_node 0-100 (gradient-boosted trees from risk_model.h, rule-based fallback;
    +20 when the FLAME cue is on)
  - Level: WATCH = 1 cue | SUSPECTED = strong gas, 2 gas sensors, or flame alone |
    CONFIRMED (FIRE) = 2 different cues, held in 3 of the last 5 cycles
  - Camera: ASLEEP by default; woken only when a fire is suspected (level SUSPECTED or FIRE) or when
    an operator asks to see it (command in the central node's ACK, 5 min); then SNAP (plume-growth
    verdict) + IMG (photo forwarded to the PC over USB) every 8 s, and MQTT images from the camera
    itself. Back to sleep 60 s after the suspicion ends. Background relearned every 30 min while asleep.
  - Link to the central node: LoRa (28-byte frame, ACK, 3 retries) and/or the local Wi-Fi
    "PyroNet-NET" (same frame over UDP to 192.168.4.1:4210). LINK_MODE: LINK_AUTO = LoRa first,
    Wi-Fi when LoRa does not answer (default), LINK_LORA, LINK_WIFI. Frames are sent
    every 10 s, 5 s when SUSPECTED, 3 s when FIRE, immediately on any level change

  Board "ESP32 Dev Module", USB 115200.
  Libraries: RadioLib, "DHT sensor library" (Adafruit), "Adafruit BME280 Library" (+ Unified Sensor, BusIO).
  pyronet_frame.h must be in the same folder.
  Pins: LoRa SCK18 MISO19 MOSI23 NSS5 RST14 DIO0 26 (3V3)
        MQ2 34 | MQ4 35 | MQ5 32 | MQ7 33 (each AO through a 10k/10k divider)
        BME280 SDA 21, SCL 22 (3V3, I2C address 0x76 or 0x77)
        DHT11 DATA 27 (3V3) | CAM: ESP TX 4 -> U0R, ESP RX 39 (VN) <- U0T
        Flame sensor DO 13 (VCC 3V3, so DO never exceeds 3.3 V)
*/

#include <RadioLib.h>
#include <WiFi.h>
#include <WiFiUdp.h>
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
#define FLAME_PIN   13

// ---------- link to the central node ----------
#define LINK_LORA 0
#define LINK_WIFI 1
#define LINK_AUTO 2
#define LINK_MODE LINK_AUTO                        // LoRa first, local Wi-Fi when LoRa does not answer
const IPAddress HUB_IP(192, 168, 4, 1);
#define FLAME_ACTIVE LOW                           // most modules pull DO LOW on a flame (HIGH if yours is active-high)

// ---------- timing ----------
const uint32_t SENSOR_PERIOD_MS   = 2000;
const uint32_t LORA_PERIOD_MS[4]  = {10000, 10000, 5000, 3000};   // per level
const uint32_t CAM_PERIOD_FAST_MS = 8000;    // verdict + photo every 8 s while the camera is awake
const uint32_t CAM_LINGER_MS      = 60000;   // stays awake 60 s after the suspicion ends
const uint32_t CAM_BG_REFRESH_MS  = 1800000; // relearn the background every 30 min while asleep
// ---------- self-calibration at start-up (and on the 'c' command over USB) ----------
// 1) WARM-UP: MQ heaters warm until every working MQ is stable (30-s change <= CAL_STABLE_MV for
//    CAL_STABLE_HOLD cycles), at least WARMUP_MIN_MS, at most WARMUP_MAX_MS (then forced)
// 2) BASELINE: 60 s clean-air mean + noise. Rejected and retried (up to CAL_MAX_TRIES) if a sensor
//    still moves (2nd half vs 1st half > MQ_MIN_DELTA / 2): gas around, or not warm yet
// 3) CHECKS: MQ reading ~0 V or saturated -> sensor excluded; flame sensor on for most of the
//    baseline -> flame cue muted until it stays quiet for FLAME_CLEAR_CYCLES cycles
const uint32_t WARMUP_MIN_MS      = 90000;   // 1.5 min minimum MQ heating
const uint32_t WARMUP_MAX_MS      = 300000;  // 5 min maximum, then the baseline starts anyway
const uint32_t BASELINE_MS        = 60000;   // 60 s clean-air baseline + noise
const float    CAL_STABLE_MV[4]   = {10, 10, 10, 4};   // max 30-s change on AO (mV) to call an MQ stable
const int      CAL_STABLE_HOLD    = 5;       // ... for 5 consecutive cycles (10 s)
const int      CAL_MAX_TRIES      = 3;       // baseline attempts before accepting with a warning
const float    MQ_OK_MIN_MV       = 50;      // AO below this: disconnected / no 5 V
const float    MQ_OK_MAX_MV[4]    = {2375, 2375, 2375, 1805};   // AO near the top of the ADC range: saturated
const float    FLAME_BLIND_FRAC   = 0.5;     // flame on > 50 % of the baseline: sensor blinded
const int      FLAME_CLEAR_CYCLES = 30;      // 60 s fully quiet to re-enable a blinded flame sensor

// ---------- detection settings (from bench tests) ----------
const float MQ_MIN_DELTA[4] = {30, 30, 30, 12};   // mV on AO: MQ2, MQ4, MQ5, MQ7
const float K_SIGMA         = 3.0;
const float SMOOTH          = 0.4;
const float DRIFT           = 0.004;
const float TEMP_RISE_FIRE  = 3.0;                 // degC
const float CAM_PROB_MIN    = 0.5;                 // camera smoke verdict threshold
const float FLAME_MIN_FRAC  = 0.2;                 // flame cue if DO active in >= 20 % of a cycle's samples
const uint8_t FLAME_SNODE_BONUS = 20;              // added to S_node while the FLAME cue is on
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
double mqSum[4] = {0}, mqSumSq[4] = {0}, mqSumA[4] = {0}, mqSumB[4] = {0};
uint32_t baseCount = 0, baseCountA = 0, baseCountB = 0;
bool calibrating = true, firstRead = true;
bool mqFault[4] = {false};                         // excluded sensor (set by the calibration)
// calibration state
enum CalPhase { CAL_WARMUP, CAL_BASELINE };
CalPhase calPhase = CAL_WARMUP;
uint32_t calStart = 0, baseStart = 0;
int calTry = 0, calStableCycles = 0, calFill = 0, calPos = 0;
float calHist[15][4];                              // 30 s of smoothed MQ values (warm-up stability)
float flameCalSum = 0; int flameCalN = 0;
bool flameBlind = false; int flameQuiet = 0;
uint8_t cues = 0, sNode = 0;

// climate: tempC / rh = main values (BME280 if present, else DHT11)
float tempC = NAN, rh = NAN, vpd = 0, pressHpa = 0;
float bmeT = NAN, bmeH = NAN, dhtT = NAN, dhtH = NAN;
float bmeTBase = NAN, dhtTBase = NAN;
bool bmePresent = false, bmeOk = false, dhtOk = false, climOk = false;
bool camOk = false, camSmoke = false;
// flame sensor: sampled every loop pass (a flame flickers), summarised once per sensor cycle
uint32_t flameSamples = 0, flameHits = 0;
float flameFrac = 0;                               // fraction of samples with flame in the last cycle
bool flameOn = false;
float camProb = 0; int camBearing = 0;
uint16_t lastImgBytes = 0, seq = 0;
uint8_t level = 0, history[5] = {0}, histIdx = 0;

uint32_t tSensor = 0, tLora = 0, tCam = 0, tCamPing = 0;
String camIp = "";                                 // camera address on PyroNet-NET ("offline" until it joins)

// history for 30 s slopes (15 cycles x 2 s)
#define HIST_N 15
float mqHist[4][HIST_N], tHist[HIST_N], rhHist[HIST_N];
int histPos = 0, histFill = 0;
float feat[N_FEATURES];
float pFire = 0;                                   // model output (fire class probability)
bool forceSend = false, forceCam = true;
// camera power state (it sleeps unless a fire is suspected or an operator wants to see it)
bool camAwake = false, camLearnPending = false;
uint32_t camWakeUntil = 0, camLastWanted = 0, camLastLearn = 0;
// link state
SX1278* radioPtr = nullptr;
bool loraOk = false;
int loraFailStreak = 0;
WiFiUDP udp;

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
    float rise = (histFill > 0 && !mqFault[i]) ? constrain((mqMv[i] - mqHist[i][old]) / thr, -DEV_CAP, DEV_CAP) : 0;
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
              ((cues & CUE_HEAT) ? 1 : 0) + ((cues & CUE_CAM) ? 1 : 0) + ((cues & CUE_FLAME) ? 1 : 0);
  if (kinds >= 2) return 3;                         // two independent cues = FIRE
  if (cues & CUE_FLAME) return 2;                   // flame alone: SUSPECTED (fast camera check), not FIRE:
                                                    // IR modules can be fooled by sunlight / hot lamps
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

// called on every loop pass: counts how often the flame sensor fires during the cycle
void sampleFlame() {
  flameSamples++;
  if (digitalRead(FLAME_PIN) == FLAME_ACTIVE) flameHits++;
}

// ================= self-calibration =================
// The "[CAL] START / BASELINE / RETRY / DONE" lines are read by the PC pipeline to stay in step.
bool mqOutOfRange(int i, float mv) { return mv < MQ_OK_MIN_MV || mv > MQ_OK_MAX_MV[i]; }

void startCalibration(uint32_t now, const char* why) {
  calibrating = true; calPhase = CAL_WARMUP; calStart = now;
  calTry = 0; calStableCycles = 0; calFill = 0; calPos = 0;
  for (int i = 0; i < 4; i++) mqFault[i] = false;
  Serial.printf("[CAL] START (%s): MQ warm-up until stable (%lu-%lu s), then %lu s clean-air baseline\n",
                why, WARMUP_MIN_MS / 1000, WARMUP_MAX_MS / 1000, BASELINE_MS / 1000);
}

void startBaseline(uint32_t now) {
  calPhase = CAL_BASELINE; baseStart = now;
  baseCount = baseCountA = baseCountB = 0;
  for (int i = 0; i < 4; i++) mqSum[i] = mqSumSq[i] = mqSumA[i] = mqSumB[i] = 0;
  flameCalSum = 0; flameCalN = 0;
}

void finishCalibration() {
  for (int i = 0; i < 4; i++) {
    mqBase[i]  = mqSum[i] / baseCount;
    mqNoise[i] = sqrt(max(0.0, mqSumSq[i] / baseCount - (double)mqBase[i] * mqBase[i]));
    mqCusum[i] = 0;
    mqFault[i] = mqOutOfRange(i, mqBase[i]);
  }
  calibrating = false;
  camLearnPending = true;                           // camera: learn the clean scene now
  bmeTBase = bmeOk ? bmeT : NAN;
  dhtTBase = dhtOk ? dhtT : NAN;
  flameBlind = flameCalN > 0 && flameCalSum / flameCalN > FLAME_BLIND_FRAC;
  flameQuiet = 0;

  Serial.printf("[CAL] DONE after %lu s (baseline try %d). AO mV / noise / alarm threshold:\n",
                (millis() - calStart) / 1000, calTry + 1);
  for (int i = 0; i < 4; i++) {
    if (mqFault[i])
      Serial.printf("[CAL]   %s  %.0f mV -> EXCLUDED (%s)\n", MQ_NAMES[i], mqBase[i],
                    mqBase[i] < MQ_OK_MIN_MV ? "~0 V: AO wire, divider or 5 V supply" : "saturated: divider or common GND");
    else
      Serial.printf("[CAL]   %s  %.0f mV / %.1f mV / +%.0f mV\n", MQ_NAMES[i], mqBase[i], mqNoise[i],
                    max(K_SIGMA * mqNoise[i], MQ_MIN_DELTA[i]));
  }
  if (bmeOk) Serial.printf("[CAL]   BME280 %.1f C, %.0f %%, %.1f hPa\n", bmeT, bmeH, pressHpa);
  else       Serial.println("[CAL]   BME280 not available");
  if (dhtOk) Serial.printf("[CAL]   DHT11  %.1f C, %.0f %%\n", dhtT, dhtH);
  else       Serial.println("[CAL]   DHT11 not available");
  if (!climOk) Serial.println("[CAL]   WARNING: no temperature sensor -> no HEAT cue");
  Serial.printf("[CAL]   heat cue when a sensor rises +%.0f C\n", TEMP_RISE_FIRE);
  if (flameBlind)
    Serial.printf("[CAL]   FLAME sensor on %.0f %% of the baseline -> MUTED (sunlight? potentiometer?) until quiet 60 s\n",
                  100 * flameCalSum / flameCalN);
  else
    Serial.println("[CAL]   FLAME sensor quiet -> OK");
}

void calibrationStep(uint32_t now) {
  if (calPhase == CAL_WARMUP) {
    // stable = every in-range MQ moved <= CAL_STABLE_MV over the last 30 s
    bool stable = calFill >= 15;
    for (int i = 0; i < 4 && stable; i++)
      if (!mqOutOfRange(i, mqMv[i]) && fabs(mqMv[i] - calHist[calPos][i]) > CAL_STABLE_MV[i]) stable = false;
    for (int i = 0; i < 4; i++) calHist[calPos][i] = mqMv[i];
    calPos = (calPos + 1) % 15;
    if (calFill < 15) calFill++;
    calStableCycles = stable ? calStableCycles + 1 : 0;

    uint32_t el = now - calStart;
    bool ready = el >= WARMUP_MIN_MS && calStableCycles >= CAL_STABLE_HOLD;
    if (ready || el >= WARMUP_MAX_MS) {
      Serial.printf("[CAL] BASELINE: warm-up done after %lu s (%s). Learning clean air for %lu s - keep smoke and gas away\n",
                    el / 1000, ready ? "readings stable" : "time limit, readings still moving", BASELINE_MS / 1000);
      startBaseline(now);
    }
    return;
  }

  // baseline phase
  if (now - baseStart < BASELINE_MS) {
    bool firstHalf = now - baseStart < BASELINE_MS / 2;
    for (int i = 0; i < 4; i++) {
      mqSum[i] += mqMv[i]; mqSumSq[i] += (double)mqMv[i] * mqMv[i];
      if (firstHalf) mqSumA[i] += mqMv[i]; else mqSumB[i] += mqMv[i];
    }
    baseCount++;
    if (firstHalf) baseCountA++; else baseCountB++;
    flameCalSum += flameFrac; flameCalN++;
    return;
  }

  // 60 s collected: was the air clean and the sensors settled?
  int moving = -1; float trend = 0;
  if (baseCountA > 0 && baseCountB > 0)
    for (int i = 0; i < 4; i++) {
      float tr = mqSumB[i] / baseCountB - mqSumA[i] / baseCountA;
      if (!mqOutOfRange(i, mqSum[i] / baseCount) && fabs(tr) > MQ_MIN_DELTA[i] / 2) { moving = i; trend = tr; break; }
    }
  if (moving >= 0 && calTry + 1 < CAL_MAX_TRIES) {
    calTry++;
    Serial.printf("[CAL] RETRY %d/%d: %s moved %+.0f mV during the baseline (gas around, or not warm yet)\n",
                  calTry + 1, CAL_MAX_TRIES, MQ_NAMES[moving], trend);
    startBaseline(now);
    return;
  }
  if (moving >= 0)
    Serial.printf("[CAL] WARNING: %s still moving (%+.0f mV) after %d tries, baseline accepted anyway\n",
                  MQ_NAMES[moving], trend, CAL_MAX_TRIES);
  finishCalibration();
}

void readSensors() {
  // flame: fraction of the samples taken since the last cycle (one read if the loop was busy)
  if (flameSamples == 0) sampleFlame();
  flameFrac = (float)flameHits / flameSamples;
  flameOn = flameFrac >= FLAME_MIN_FRAC;
  flameSamples = flameHits = 0;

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

  if (calibrating) calibrationStep(now);

  // flame sensor blinded at calibration: muted until it stays quiet for FLAME_CLEAR_CYCLES cycles
  if (!calibrating && flameBlind) {
    flameQuiet = (flameFrac == 0) ? flameQuiet + 1 : 0;
    if (flameQuiet >= FLAME_CLEAR_CYCLES) {
      flameBlind = false;
      Serial.println("[FLAME] sensor quiet for 60 s -> flame cue enabled");
    }
  }
  if (flameBlind) flameOn = false;

  bool drift = false;
  for (int i = 0; i < 4; i++) {
    if (calibrating) { mqDelta[i] = 0; mqDev[i] = 0; mqCue[i] = false; continue; }
    if (mqFault[i]) {                               // excluded by the calibration: never a cue
      mqThr[i] = MQ_MIN_DELTA[i]; mqDelta[i] = 0; mqDev[i] = 0; mqCue[i] = false; mqCusum[i] = 0;
      continue;
    }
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
    if (flameOn) cues |= CUE_FLAME;
  }
  computeFeatures();                                // the 12 model features do not include the flame
  sNode = computeSNode();
  if (cues & CUE_FLAME) sNode = (uint8_t)min(100, sNode + FLAME_SNODE_BONUS);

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
// RAW,<ms>,<mq2>,<mq4>,<mq5>,<mq7> (mV on AO),<bmeT>,<bmeRH>,<hPa>,<dhtT>,<dhtRH>,<flame 0..1>  (nan when absent)
void printRaw() {
  Serial.printf("RAW,%lu,%.1f,%.1f,%.1f,%.1f", (unsigned long)millis(), mqRaw[0], mqRaw[1], mqRaw[2], mqRaw[3]);
  if (bmeOk) Serial.printf(",%.2f,%.1f,%.1f", bmeT, bmeH, pressHpa); else Serial.print(",nan,nan,nan");
  if (dhtOk) Serial.printf(",%.1f,%.0f", dhtT, dhtH); else Serial.print(",nan,nan");
  Serial.printf(",%.2f", flameFrac);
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
  Serial.printf("FLAME=%.0f%%%s ", 100 * flameFrac, flameOn ? "*" : "");
  if (calibrating) {
    uint32_t now = millis();
    if (calPhase == CAL_WARMUP)
      Serial.printf("| CAL warm-up %lus, stable %d/%d (max %lus)\n", (unsigned long)((now - calStart) / 1000),
                    calStableCycles, CAL_STABLE_HOLD, (unsigned long)(WARMUP_MAX_MS / 1000));
    else
      Serial.printf("| CAL baseline %lus left, try %d/%d (keep smoke away)\n",
                    (unsigned long)((BASELINE_MS - min(BASELINE_MS, now - baseStart)) / 1000), calTry + 1, CAL_MAX_TRIES);
  } else {
    Serial.printf("| cues:%s%s%s%s%s%s | S_node=%u | level=%s%s\n",
                  (cues & CUE_GAS) ? " GAS" : "", (cues & CUE_CO) ? " CO" : "",
                  (cues & CUE_HEAT) ? " HEAT" : "", (cues & CUE_CAM) ? " CAM" : "",
                  (cues & CUE_DRIFT) ? " DRIFT" : "", (cues & CUE_FLAME) ? " FLAME" : "", sNode,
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

// PING -> "CAM,PONG,<id>,<ip>": prints the live-view link when the camera joins / leaves PyroNet-NET
bool pingCamera(bool verbose) {
  while (cam.available()) cam.read();
  cam.print("PING\n");
  String r = readCamLine(2000);
  if (!r.startsWith("CAM,PONG,")) {
    if (verbose) Serial.println("[CAM] no answer on the UART link (wiring U0R/U0T, CAM power, cam_side.ino)");
    return false;
  }
  String ip = r.substring(r.lastIndexOf(',') + 1);
  if (ip != camIp) {
    if (ip == "asleep") Serial.println("[CAM] camera connected, asleep (wakes when a fire is suspected)");
    else if (ip == "offline") Serial.println("[CAM] camera awake, not on Wi-Fi PyroNet-NET yet (retrying by itself)");
    else Serial.printf("[CAM] online. Live view: http://%s/  (Wi-Fi PyroNet-NET)\n", ip.c_str());
    camIp = ip;
  }
  return true;
}

// one UART command to the camera, waits for the answer line starting with 'expect'
bool camCmd(const char* cmd, const char* expect, uint32_t timeoutMs) {
  while (cam.available()) cam.read();
  cam.print(cmd); cam.print("\n");
  String r = readCamLine(timeoutMs);
  return r.startsWith(expect);
}

// wakes the camera when a fire is suspected (or an operator asked), puts it back to sleep after
void manageCamera(uint32_t now) {
  bool want = level >= 2 || now < camWakeUntil;
  if (want) camLastWanted = now;
  if (want && !camAwake) {
    if (camCmd("WAKE", "CAM,AWAKE", 5000)) {
      camAwake = true; forceCam = true;
      Serial.printf("[CAM] woken (%s): verdict + photo every %lu s, images on MQTT\n",
                    level >= 2 ? "fire suspected" : "operator request", CAM_PERIOD_FAST_MS / 1000);
    } else Serial.println("[CAM] no answer to WAKE (wiring U0R/U0T, CAM power, cam_side.ino)");
  } else if (!want && camAwake && now - camLastWanted >= CAM_LINGER_MS) {
    camCmd("SLEEP", "CAM,ASLEEP", 2000);
    camAwake = false; camSmoke = false; camProb = 0; camBearing = 0;
    Serial.println("[CAM] back to sleep (no suspicion for 60 s)");
  }
  // background of the plume analysis: after calibration, then every 30 min while asleep and calm
  if (!camAwake && !calibrating && level == 0 &&
      (camLearnPending || now - camLastLearn >= CAM_BG_REFRESH_MS)) {
    camLearnPending = false; camLastLearn = now;
    bool ok = camCmd("LEARN", "CAM,LEARNED", 5000);
    Serial.printf("[CAM] background %s\n", ok ? "learned (camera back asleep)" : "NOT learned: camera not answering");
  }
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

// ================= link to the central node: LoRa and / or local Wi-Fi =================
// returns the command bits of the ACK (>= 0), or -1 when the central node did not answer
int sendLoRa(const PyroFrame& f) {
  for (int attempt = 1; attempt <= 3; attempt++) {
    int st = radioPtr->transmit((uint8_t*)&f, sizeof(f));
    if (st != RADIOLIB_ERR_NONE) { Serial.printf("[LORA] transmit error %d\n", st); continue; }
    uint8_t ack[8] = {0};
    st = radioPtr->receive(ack, sizeof(ack), 1500);
    size_t len = radioPtr->getPacketLength();
    if (st == RADIOLIB_ERR_NONE && len >= 4 && ack[0] == PYRO_ACK && ack[1] == NODE_ID &&
        (uint16_t)(ack[2] | (ack[3] << 8)) == f.seq) {
      Serial.printf("[LORA] frame #%u (%s, S_node %u) sent, ACK OK on try %d | RSSI %.1f dBm\n",
                    f.seq, LEVEL_NAMES[f.level], f.sNode, attempt, radioPtr->getRSSI());
      return len >= ACK_LEN ? ack[4] : 0;
    }
    Serial.printf("[LORA] frame #%u: no ACK (try %d/3)\n", f.seq, attempt);
    delay(random(100, 400));
  }
  return -1;
}

int sendWifi(const PyroFrame& f) {
  if (WiFi.status() != WL_CONNECTED) { Serial.println("[WIFI] not connected to PyroNet-NET"); return -1; }
  for (int attempt = 1; attempt <= 2; attempt++) {
    udp.beginPacket(HUB_IP, HUB_UDP_PORT);
    udp.write((const uint8_t*)&f, sizeof(f));
    udp.endPacket();
    uint32_t t0 = millis();
    while (millis() - t0 < 800) {
      if (udp.parsePacket() >= 4) {
        uint8_t ack[8] = {0};
        int len = udp.read(ack, sizeof(ack));
        if (ack[0] == PYRO_ACK && ack[1] == NODE_ID && (uint16_t)(ack[2] | (ack[3] << 8)) == f.seq) {
          Serial.printf("[WIFI] frame #%u (%s, S_node %u) sent over Wi-Fi, ACK OK | RSSI %d dBm\n",
                        f.seq, LEVEL_NAMES[f.level], f.sNode, WiFi.RSSI());
          return len >= ACK_LEN ? ack[4] : 0;
        }
      }
      delay(5);
    }
  }
  Serial.printf("[WIFI] frame #%u: no ACK\n", f.seq);
  return -1;
}

void sealFrame(PyroFrame& f) { f.crc = crc16((uint8_t*)&f, sizeof(f) - 2); }

bool sendFrame() {
  PyroFrame f = {};
  f.magic      = PYRO_MAGIC;
  f.nodeId     = NODE_ID;
  f.seq        = seq++;
  f.level      = level;
  f.flags      = (calibrating ? FLAG_CALIBRATING : 0) | (climOk ? FLAG_DHT_OK : 0) | (camOk ? FLAG_CAM_OK : 0) |
                 (bmeOk ? FLAG_BME_OK : 0) | (camAwake ? FLAG_CAM_AWAKE : 0);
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
  sealFrame(f);

  // LINK_AUTO: LoRa first; after 3 lost frames in a row, Wi-Fi first (LoRa retried every 6th frame)
  bool useLora = LINK_MODE != LINK_WIFI && loraOk;
  bool useWifi = LINK_MODE != LINK_LORA;
  bool wifiFirst = useWifi && (!useLora || (loraFailStreak >= 3 && f.seq % 6 != 0));
  int cmd = -1;
  for (int pass = 0; pass < 2 && cmd < 0; pass++) {
    bool tryWifi = (pass == 0) == wifiFirst;
    if (tryWifi && useWifi) {
      PyroFrame w = f; w.flags |= FLAG_VIA_WIFI; sealFrame(w);
      cmd = sendWifi(w);
    } else if (!tryWifi && useLora) {
      cmd = sendLoRa(f);
      loraFailStreak = cmd >= 0 ? 0 : loraFailStreak + 1;
    }
  }
  if (cmd < 0) { Serial.printf("[LINK] frame #%u LOST: central node not answering (LoRa and Wi-Fi)\n", f.seq); return false; }
  if (cmd & ACK_CMD_CAM_WAKE) {
    camWakeUntil = millis() + CAM_WAKE_MIN * 60000UL;
    Serial.printf("[CAM] operator asked to see the camera: awake for %d min\n", CAM_WAKE_MIN);
  }
  if (cmd & ACK_CMD_RECAL) {
    Serial.println("[CAL] technician asked for a recalibration (Watchtower)");
    startCalibration(millis(), "remote request");
  }
  return true;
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
  pinMode(FLAME_PIN, INPUT_PULLUP);                // module drives DO; the pull-up only matters if DO is loose
  delay(20);
  if (digitalRead(FLAME_PIN) == FLAME_ACTIVE)
    Serial.println("[FLAME] sensor reports a flame at boot -> turn its potentiometer down, shade it, or set FLAME_ACTIVE");
  else
    Serial.println("[FLAME] sensor idle (GPIO13)");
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
  radioPtr = &radio;
  int st = LINK_MODE == LINK_WIFI ? RADIOLIB_ERR_NONE : radio.begin(cfg);
  loraOk = LINK_MODE != LINK_WIFI && st == RADIOLIB_ERR_NONE;
  if (LINK_MODE != LINK_WIFI) {
    if (loraOk) Serial.printf("[LORA] OK %d MHz SF%d\n", LORA_FREQ_MHZ, LORA_SF);
    else Serial.printf("[LORA] init failed, code %d -> check wiring%s\n", st,
                       LINK_MODE == LINK_AUTO ? " (frames go over Wi-Fi)" : "");
  }
  if (LINK_MODE != LINK_LORA) {                    // local Wi-Fi of the central node
    WiFi.mode(WIFI_STA);
    WiFi.setHostname("pyronet-node1");
    WiFi.setAutoReconnect(true);
    WiFi.begin(NET_SSID_DEF, NET_PASS_DEF);
    udp.begin(HUB_UDP_PORT + 1);
    Serial.printf("[WIFI] joining %s (link %s)\n", NET_SSID_DEF, LINK_MODE == LINK_WIFI ? "Wi-Fi only" : "fallback when LoRa does not answer");
  }
  randomSeed(esp_random());

  for (int i = 0; i < 5; i++) if (pingCamera(i == 4)) break;   // the CAM may still be booting
  camCmd("SLEEP", "CAM,ASLEEP", 2000);             // the camera sleeps until a fire is suspected
  tCamPing = millis();
  startCalibration(0, "power-on");                 // counted from power-on: the MQ heaters started then
  Serial.println("[CAL] type 'c' + Enter in the Serial Monitor to recalibrate at any time (clean air)");
}

void loop() {
  uint32_t now = millis();
  sampleFlame();

  if (Serial.available()) {                         // 'c' = recalibrate (sensors already hot: ~1.5 min + 1 min)
    char ch = Serial.read();
    if (ch == 'c' || ch == 'C') startCalibration(now, "requested");
  }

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
    }
  }

  if (now - tCamPing >= 60000) { tCamPing = now; pingCamera(false); }   // camera address / Wi-Fi state

  manageCamera(now);                                 // awake only while a fire is suspected
  if (camAwake && (forceCam || now - tCam >= CAM_PERIOD_FAST_MS)) {
    tCam = now; forceCam = false;
    cameraVerdict();
    captureImage();
  }

  static uint32_t tWifi = 0;                         // Wi-Fi link: rejoin if lost (central restarted)
  if (LINK_MODE != LINK_LORA && now - tWifi >= 15000) {
    tWifi = now;
    static bool wasUp = false;
    bool up = WiFi.status() == WL_CONNECTED;
    if (up && !wasUp) Serial.printf("[WIFI] connected to %s, %s\n", NET_SSID_DEF, WiFi.localIP().toString().c_str());
    if (!up) WiFi.reconnect();
    wasUp = up;
  }

  if (forceSend || now - tLora >= LORA_PERIOD_MS[level]) {
    tLora = now; forceSend = false;
    sendFrame();
  }
}
