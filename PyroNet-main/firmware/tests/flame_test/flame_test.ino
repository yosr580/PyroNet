/*
  PyroNet - Flame sensor test (field node, 3-pin IR module: VCC, GND, DO)
  Wiring:
    Flame VCC -> ESP32 3V3     (NOT 5 V: DO would then reach 5 V)
    Flame GND -> GND
    Flame DO  -> GPIO13
  Set the threshold with the module's potentiometer: its LED must light only with a flame
  in front of the sensor, not with room light or sunlight.
  Serial Monitor 115200.

  Test:
    1) nothing in front          -> "no flame", LED on the module off
    2) lighter at 20-50 cm       -> "FLAME", count increases
    3) point at a window / lamp  -> should stay "no flame" (otherwise turn the potentiometer)
  If the state is the opposite (FLAME with nothing there), set FLAME_ACTIVE to HIGH.
*/

#include <Arduino.h>

#define FLAME_PIN     13
#define FLAME_ACTIVE  LOW      // most modules pull DO LOW when they see a flame

int  lastState = -1;
uint32_t detections = 0, activeSince = 0;
uint32_t samplesActive = 0, samples = 0, lastReport = 0;

void setup() {
  Serial.begin(115200);
  delay(1000);
  pinMode(FLAME_PIN, INPUT_PULLUP);   // module has its own pull-up; this one only helps if DO is loose
  Serial.println("\n=== Flame sensor test (DO -> GPIO13) ===");
  Serial.printf("Idle level now: %s\n", digitalRead(FLAME_PIN) ? "HIGH" : "LOW");
}

void loop() {
  bool flame = digitalRead(FLAME_PIN) == FLAME_ACTIVE;
  samples++;
  if (flame) samplesActive++;

  if ((int)flame != lastState) {                       // print every change at once
    if (flame) { detections++; activeSince = millis(); }
    if (lastState != -1) {
      if (flame) Serial.printf(">>> FLAME detected (#%lu)\n", (unsigned long)detections);
      else       Serial.printf("    flame gone after %lu ms\n", (unsigned long)(millis() - activeSince));
    }
    lastState = flame;
  }

  if (millis() - lastReport >= 1000) {                 // 1-s summary
    lastReport = millis();
    int pct = samples ? (int)(100 * samplesActive / samples) : 0;
    Serial.printf("[%4lus] %-9s | active %3d %% of last second | detections %lu\n",
                  (unsigned long)(millis() / 1000), flame ? "FLAME" : "no flame", pct,
                  (unsigned long)detections);
    samples = samplesActive = 0;
  }
  delay(10);
}
