/*
  PyroNet - MQ-4 + MQ-5 test (same adaptive detection as mq7_sensitive / field_node)
  Wiring (both modules powered from the ESP32 5V/VIN pin on USB: ~380 mA total, OK):
    MQ-4 VCC 5V, GND, AO -> 10k -> GPIO35 -> 10k -> GND
    MQ-5 VCC 5V, GND, AO -> 10k -> GPIO32 -> 10k -> GND
  Serial Monitor 115200. Commands: 'b' = relearn baseline + noise, 'p' = plotter mode
*/

#include <Arduino.h>

struct Sensor {
  const char* name; uint8_t pin; float minDelta;
  float ema, base, noise; double sum, sumSq; int above;
};
Sensor s[] = {
  {"MQ4", 35, 30},     // methane / natural gas
  {"MQ5", 32, 30},     // LPG / butane / natural gas
};
const int N = sizeof(s) / sizeof(s[0]);

const float    DIVIDER   = 2.0;
const uint32_t WARMUP_S  = 300;     // 5 min heating
const uint32_t LEARN_S   = 60;
const float    K_SIGMA   = 3.0;
const int      CONFIRM_S = 3;
const float    SMOOTH    = 0.3;
const float    DRIFT     = 0.002;

bool learning = false, ready = false, plotter = false;
uint32_t learnStart = 0; int nLearn = 0;

float readAo(uint8_t pin) {
  uint32_t t = 0;
  for (int i = 0; i < 32; i++) { t += analogReadMilliVolts(pin); delayMicroseconds(500); }
  return (t / 32.0) * DIVIDER;
}

void startLearning() {
  learning = true; ready = false; nLearn = 0; learnStart = millis();
  for (int i = 0; i < N; i++) { s[i].sum = s[i].sumSq = 0; s[i].above = 0; }
  Serial.println(">>> learning baseline + noise (60 s) - keep clean air");
}

void setup() {
  Serial.begin(115200);
  delay(1000);
  analogReadResolution(12);
  for (int i = 0; i < N; i++) {
    analogSetPinAttenuation(s[i].pin, ADC_2_5db);   // ~0 - 1.25 V on pin = AO 0 - 2.5 V
    s[i].ema = readAo(s[i].pin);
  }
  Serial.println("\n=== MQ-4 (GPIO35) + MQ-5 (GPIO32) test ===");
}

void loop() {
  if (Serial.available()) {
    char c = Serial.read();
    if (c == 'b') startLearning();
    if (c == 'p') plotter = !plotter;
  }
  uint32_t t = millis() / 1000;
  if (!learning && !ready && t >= WARMUP_S) startLearning();

  for (int i = 0; i < N; i++) s[i].ema = SMOOTH * readAo(s[i].pin) + (1 - SMOOTH) * s[i].ema;

  if (learning) {
    for (int i = 0; i < N; i++) { s[i].sum += s[i].ema; s[i].sumSq += (double)s[i].ema * s[i].ema; }
    nLearn++;
    if (millis() - learnStart >= LEARN_S * 1000UL) {
      learning = false; ready = true;
      for (int i = 0; i < N; i++) {
        s[i].base  = s[i].sum / nLearn;
        s[i].noise = sqrt(max(0.0, s[i].sumSq / nLearn - (double)s[i].base * s[i].base));
        Serial.printf(">>> %s baseline %.0f mV, noise %.1f mV -> threshold +%.0f mV\n",
                      s[i].name, s[i].base, s[i].noise, max(K_SIGMA * s[i].noise, s[i].minDelta));
      }
    }
  }

  if (plotter) {
    for (int i = 0; i < N; i++) Serial.printf("%s_mV:%.0f ", s[i].name, s[i].ema);
    Serial.println();
  } else {
    Serial.printf("[%4lus] ", (unsigned long)t);
    for (int i = 0; i < N; i++) {
      Sensor& x = s[i];
      if (!ready) { Serial.printf("%s AO=%4.0f mV   ", x.name, x.ema); continue; }
      float thr = max(K_SIGMA * x.noise, x.minDelta);
      float d = x.ema - x.base;
      if (d > thr) x.above++; else x.above = 0;
      if (d < thr / 2) x.base += DRIFT * (x.ema - x.base);
      const char* st = x.above >= CONFIRM_S ? "DETECTED" : (d > thr ? "rising" : "clean");
      Serial.printf("%s AO=%4.0f mV %+5.0f mV (%+4.0f%%) %-8s | ", x.name, x.ema, d,
                    x.base > 0 ? 100 * d / x.base : 0, st);
    }
    Serial.println(ready ? "" : (learning ? "| learning..." : "| warming up"));
  }
  delay(1000);
}
