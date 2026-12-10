/*
  PyroNet - Buzzer test (central node, ACTIVE buzzer module)
  Wiring: buzzer S/SIG -> GPIO25, VCC -> 3V3 (or 5 V if the module needs it), GND -> GND
  Serial Monitor 115200, line ending "Newline". Commands: on, off, beep, alarm
  At start: 3 short beeps. If nothing sounds: check the wiring, try VCC on 5 V,
  and check it is an ACTIVE buzzer (a passive one only clicks with a DC level).
  A module that sounds when the pin is LOW is "active low": swap ON/OFF below.
*/

#include <Arduino.h>

#define BUZZER_PIN 25
#define ON  HIGH
#define OFF LOW

String line;

void beep(int n, int onMs, int offMs) {
  for (int i = 0; i < n; i++) {
    digitalWrite(BUZZER_PIN, ON);  delay(onMs);
    digitalWrite(BUZZER_PIN, OFF); delay(offMs);
  }
}

void setup() {
  Serial.begin(115200);
  delay(1000);
  pinMode(BUZZER_PIN, OUTPUT);
  digitalWrite(BUZZER_PIN, OFF);
  Serial.println("\n=== Buzzer test (GPIO25) ===  commands: on, off, beep, alarm");
  beep(3, 150, 150);
}

void loop() {
  while (Serial.available()) {
    char c = Serial.read();
    if (c == '\r') continue;
    if (c != '\n') { line += c; continue; }
    line.trim();
    if (line == "on")         { digitalWrite(BUZZER_PIN, ON);  Serial.println("buzzer ON"); }
    else if (line == "off")   { digitalWrite(BUZZER_PIN, OFF); Serial.println("buzzer OFF"); }
    else if (line == "beep")  { beep(3, 150, 150);             Serial.println("3 beeps"); }
    else if (line == "alarm") { beep(10, 400, 200);            Serial.println("alarm pattern (6 s)"); }
    line = "";
  }
}
