/*
  PyroNet - MQ-7 "sensitive trend" detection (constant 5 V, no MOSFET)
  Detects SMALL rises above a learned baseline:
    - fine ADC range (0 - ~1 V on the pin) + 32-sample averaging + smoothing
    - learns the baseline AND the noise level in clean air
    - alarm if rise > max(3 x noise, MIN_DELTA_MV) for 3 consecutive seconds
    - baseline follows slow drift only (not fast rises)
  Wiring: MQ-7 VCC 5V, GND, AO -> 10k -> GPIO33 -> 10k -> GND   (final field node pin)
  Serial Monitor 115200. Commands: 'b' = relearn baseline, 'p' = plotter mode
*/

#include <Arduino.h>

#define MQ_PIN        33
#define DIVIDER       2.0

const uint32_t WARMUP_S     = 300;    // 5 min heating before learning
const uint32_t LEARN_S      = 60;     // learn baseline + noise for 60 s
const float    MIN_DELTA_MV = 15;     // smallest rise (on AO) that counts  <-- sensitivity
const float    K_SIGMA      = 3.0;    // rise must also exceed 3 x noise
const int      CONFIRM_S    = 3;      // must last 3 s
const float    SMOOTH       = 0.3;    // smoothing (0..1, lower = smoother)
const float    DRIFT        = 0.002;  // baseline follow speed when calm

float ema = 0, baseline = 0, noise = 0;
double sum = 0, sumSq = 0; int nLearn = 0;
bool learning = false, ready = false, plotter = false;
uint32_t learnStart = 0;
int above = 0;

float readAo() {
  uint32_t s = 0;
  for (int i = 0; i < 32; i++) { s += analogReadMilliVolts(MQ_PIN); delayMicroseconds(500); }
  return (s / 32.0) * DIVIDER;
}

void startLearning() {
  learning = true; ready = false; sum = sumSq = 0; nLearn = 0; learnStart = millis();
  Serial.println(">>> learning baseline + noise (60 s) - keep clean air");
}

void setup() {
  Serial.begin(115200);
  delay(1000);
  analogReadResolution(12);
  analogSetPinAttenuation(MQ_PIN, ADC_0db);   // ~0 - 1 V on the pin = AO 0 - 2 V, finest steps
  ema = readAo();
  Serial.println("\n=== MQ-7 sensitive trend test ===");
}

void loop() {
  if (Serial.available()) {
    char c = Serial.read();
    if (c == 'b') startLearning();
    if (c == 'p') plotter = !plotter;
  }

  float ao = readAo();
  ema = SMOOTH * ao + (1 - SMOOTH) * ema;
  uint32_t t = millis() / 1000;

  if (!learning && !ready && t >= WARMUP_S) startLearning();

  if (learning) {
    sum += ema; sumSq += (double)ema * ema; nLearn++;
    if (millis() - learnStart >= LEARN_S * 1000UL) {
      baseline = sum / nLearn;
      noise = sqrt(max(0.0, sumSq / nLearn - (double)baseline * baseline));
      learning = false; ready = true; above = 0;
      Serial.printf(">>> baseline %.0f mV, noise %.1f mV -> alarm threshold +%.0f mV\n",
                    baseline, noise, max(K_SIGMA * noise, MIN_DELTA_MV));
    }
  }

  float delta = ready ? ema - baseline : 0;
  float threshold = max(K_SIGMA * noise, MIN_DELTA_MV);
  bool alarm = false;

  if (ready) {
    if (delta > threshold) above++; else above = 0;
    alarm = above >= CONFIRM_S;
    if (delta < threshold / 2) baseline += DRIFT * (ema - baseline);   // follow slow drift only when calm
  }

  if (plotter) {
    Serial.printf("AO_mV:%.0f baseline:%.0f threshold:%.0f\n", ema, baseline, baseline + threshold);
  } else if (!ready) {
    Serial.printf("[%4lus] MQ7 AO=%.0f mV | %s\n", (unsigned long)t, ema,
                  learning ? "learning..." : "warming up");
  } else {
    float pct = baseline > 0 ? 100.0f * delta / baseline : 0;
    Serial.printf("[%4lus] MQ7 AO=%.0f mV | rise %+.0f mV (%+.0f %%) | %s\n",
                  (unsigned long)t, ema, delta, pct,
                  alarm ? ">>> CO / GAS DETECTED <<<" : (delta > threshold ? "rising..." : "clean air"));
  }
  delay(1000);
}
