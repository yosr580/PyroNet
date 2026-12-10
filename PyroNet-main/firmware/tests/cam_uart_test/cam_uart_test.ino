/*
  PyroNet - Field ESP32 <-> ESP32-CAM UART link test
  Upload to the FIELD ESP32. The ESP32-CAM must already run cam_side.ino.
  Wiring:
    ESP32 GPIO4         -> CAM U0R
    ESP32 GPIO39 (VN)   <- CAM U0T
    CAM 5V -> power bank +5 V (+470-1000 uF)   CAM GND -> common GND (with the ESP32 GND)
    Unplug U0R/U0T while uploading to the CAM.
  Serial Monitor 115200. Commands: p = PING, s = SNAP (capture + plume verdict), i = IMG (full JPEG transfer)

  Pass:
    p -> "CAM,PONG,<id>,<ip>"   (ip = 192.168.4.200 on PyroNet-NET, "offline" until the CAM joins it)
    s -> "CAM,SNAP,..." with a size > 0 and 320x240
    i -> JPEG received, starts with FF D8 and ends with FF D9
*/

#include <Arduino.h>

#define CAM_TX_PIN 4
#define CAM_RX_PIN 39
const size_t MAX_IMG = 30000;           // same limit as field_node

HardwareSerial cam(1);
bool camSeen = false;
uint32_t lastAutoPing = 0;

String readCamLine(uint32_t timeoutMs) {
  uint32_t t0 = millis();
  String s;
  while (millis() - t0 < timeoutMs) {
    while (cam.available()) {
      char c = cam.read();
      if (c == '\n') {
        s.trim();
        if (s.startsWith("CAM,")) return s;
        if (s.length()) Serial.printf("  [cam other] %s\n", s.c_str());   // boot messages, noise
        s = "";
      } else if (c != '\r') s += c;
    }
    delay(1);
  }
  return "";
}

void doPing() {
  while (cam.available()) cam.read();
  cam.print("PING\n");
  String r = readCamLine(2000);
  if (r.startsWith("CAM,PONG,")) { camSeen = true; Serial.printf("PING -> %s   OK\n", r.c_str()); }
  else Serial.println("PING -> no answer (CAM powered? cam_side.ino uploaded? U0R/U0T swapped? common GND?)");
}

void doSnap() {
  while (cam.available()) cam.read();
  uint32_t t0 = millis();
  cam.print("SNAP\n");
  String r = readCamLine(6000);                  // capture + 3-frame plume analysis takes a few seconds
  if (r.startsWith("CAM,SNAP,")) Serial.printf("SNAP -> %s  (%lu ms)  OK\n", r.c_str(), (unsigned long)(millis() - t0));
  else Serial.println("SNAP -> no answer (camera init failed on the CAM? check the ribbon cable)");
}

void doImg() {
  while (cam.available()) cam.read();
  uint32_t t0 = millis();
  cam.print("IMG\n");
  String r = readCamLine(6000);                  // "CAM,IMG,<id>,<len>"
  if (!r.startsWith("CAM,IMG,")) { Serial.println("IMG -> no header"); return; }
  size_t len = r.substring(r.lastIndexOf(',') + 1).toInt();
  if (len == 0 || len > MAX_IMG) { Serial.printf("IMG -> bad length %u (max %u)\n", (unsigned)len, (unsigned)MAX_IMG); return; }

  uint8_t first[2] = {0}, last[2] = {0};
  size_t got = 0; uint32_t tLast = millis();
  while (got < len && millis() - tLast < 3000) {
    while (cam.available() && got < len) {
      uint8_t b = cam.read();
      if (got < 2) first[got] = b;
      last[0] = last[1]; last[1] = b;
      got++; tLast = millis();
    }
  }
  uint32_t ms = millis() - t0;
  bool jpeg = first[0] == 0xFF && first[1] == 0xD8 && last[0] == 0xFF && last[1] == 0xD9;
  Serial.printf("IMG -> %u / %u bytes in %lu ms (%.1f kB/s) | start %02X %02X end %02X %02X | %s\n",
                (unsigned)got, (unsigned)len, (unsigned long)ms, ms ? got / (float)ms : 0,
                first[0], first[1], last[0], last[1],
                got < len ? "INCOMPLETE (bytes lost: wiring, GND, baud)" : jpeg ? "valid JPEG  OK" : "NOT a valid JPEG");
}

void setup() {
  Serial.begin(115200);
  cam.setRxBufferSize(4096);                     // must be before begin(): image bytes arrive fast
  cam.begin(115200, SERIAL_8N1, CAM_RX_PIN, CAM_TX_PIN);
  delay(1000);
  Serial.println("\n=== ESP32-CAM UART test (TX GPIO4 -> U0R, RX GPIO39 <- U0T) ===");
  Serial.println("Commands: p = PING, s = SNAP, i = IMG. The CAM may need up to 15 s after power-on.");
}

void loop() {
  if (Serial.available()) {
    char c = Serial.read();
    if (c == 'p') doPing();
    if (c == 's') doSnap();
    if (c == 'i') doImg();
  }
  if (!camSeen && millis() - lastAutoPing > 5000) {   // keep pinging until the CAM answers
    lastAutoPing = millis();
    doPing();
  }
}
