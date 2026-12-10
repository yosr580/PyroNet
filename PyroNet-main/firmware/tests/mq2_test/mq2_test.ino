/*
  PyroNet - MQ-2 single sensor test (powered from the ESP32 5V pin)
  Wiring:
    MQ-2 VCC -> ESP32 5V / VIN      MQ-2 GND -> ESP32 GND
    MQ-2 AO  -> 10k -> GPIO34 ; GPIO34 -> 10k -> GND      (DO not connected)
  Serial Monitor: 115200 baud  (or Tools > Serial Plotter, type 'p' + Enter)
  Type 'b' + Enter to (re)learn the clean-air baseline.
*/

#include <Arduino.h>

#define MQ2_PIN   34
#define DIVIDER   2.0          // 10k / 10k

float baseline = 0;
bool plotter = false;

// average of 16 readings: returns pin mV, fills raw
uint32_t readPin(uint32_t& raw) {
  uint32_t sRaw = 0, sMv = 0;
  for (int i = 0; i < 16; i++) {
    sRaw += analogRead(MQ2_PIN);
    sMv  += analogReadMilliVolts(MQ2_PIN);
    delay(2);
  }
  raw = sRaw / 16;
  return sMv / 16;
}

void setup() {
  Serial.begin(115200);
  delay(1000);
  analogReadResolution(12);
  Serial.println("\n=== MQ-2 test (GPIO34) ===");
  Serial.println("Wait 5-10 min warm-up, then type 'b' + Enter in clean air to set the baseline.");
}

void loop() {
  if (Serial.available()) {
    char c = Serial.read();
    if (c == 'p') plotter = !plotter;
    if (c == 'b') {
      uint32_t r; baseline = readPin(r) * DIVIDER;
      Serial.printf(">>> baseline set to %.0f mV\n", baseline);
    }
  }

  uint32_t raw;
  uint32_t pinMv = readPin(raw);
  float aoMv = pinMv * DIVIDER;
  float dev = baseline > 0 ? 100.0f * (aoMv - baseline) / baseline : 0;
  uint32_t t = millis() / 1000;

  if (plotter) {
    Serial.printf("MQ2_AO_mV:%.0f\n", aoMv);
  } else {
    const char* state;
    if (raw >= 4090)        state = "SATURATED! >3.1 V on pin -> check divider / GND";
    else if (pinMv < 30)    state = "~0 V -> AO wire disconnected?";
    else if (t < 300)       state = "warming up (wait ~5 min)";
    else if (baseline == 0) state = "ready: type 'b' to set baseline";
    else if (dev > 50)      state = ">>> GAS / SMOKE DETECTED <<<";
    else if (dev > 20)      state = "rising";
    else                    state = "clean air";

    Serial.printf("[%4lus] MQ2 raw=%4u | pin=%4u mV | AO=%4.0f mV", (unsigned long)t, raw, pinMv, aoMv);
    if (baseline > 0) Serial.printf(" | %+5.0f %%", dev);
    Serial.printf(" | %s\n", state);
  }
  delay(1000);
}
