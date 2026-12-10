/*
  PyroNet - SIM800L V2.2 test (central node)
  Wiring:
    SIM800L 5V  -> power bank +5 V (2 A port) + 1000 uF capacitor at the module (+ leg to 5 V)
    SIM800L GND -> common GND (power bank AND ESP32)
    SIM800L VDD -> ESP32 3V3   (sets 3.3 V logic)
    SIM800L TXD -> GPIO16      SIM800L RXD -> GPIO17
    GSM antenna fitted. SIM: 2G-capable, credit, PIN disabled.
  Serial Monitor 115200, line ending "Newline".

  At start the sketch runs the checks. Then:
    type any AT command (e.g. AT+CSQ)  -> sent to the module, answer printed
    #check                             -> run the checks again
    #sms                               -> send a test SMS to TEST_NUMBER
  Module LED: blinking every 1 s = searching network, every 3 s = registered.
  If the board or the module resets when the SMS is sent -> power problem (2 A peaks).
*/

#include <Arduino.h>

#define SIM_RX_PIN  16          // ESP32 RX <- SIM800L TXD
#define SIM_TX_PIN  17          // ESP32 TX -> SIM800L RXD

const char* TEST_NUMBER = "+216XXXXXXXX";    // <-- put your phone number here

HardwareSerial sim(2);
String line;

String simCmd(const char* cmd, const char* expect, uint32_t timeoutMs) {
  while (sim.available()) sim.read();
  sim.println(cmd);
  String r; uint32_t t0 = millis();
  while (millis() - t0 < timeoutMs) {
    while (sim.available()) r += (char)sim.read();
    if (r.indexOf(expect) >= 0 || r.indexOf("ERROR") >= 0) break;
  }
  r.replace("\r", ""); r.replace("\n", " "); r.trim();
  return r;
}

void runChecks() {
  Serial.println("\n--- SIM800L checks ---");
  bool ok = false;
  for (int i = 0; i < 5 && !ok; i++) ok = simCmd("AT", "OK", 1000).indexOf("OK") >= 0;
  if (!ok) {
    Serial.println("AT        : NO ANSWER -> check TXD->16 / RXD->17 (not swapped), VDD->3V3, 5V supply, common GND");
    return;
  }
  Serial.println("AT        : OK (module answers)");
  simCmd("ATE0", "OK", 1000);                                   // no echo
  Serial.printf("Module    : %s\n", simCmd("ATI", "OK", 1000).c_str());

  String pin = simCmd("AT+CPIN?", "+CPIN", 3000);
  Serial.printf("SIM card  : %s", pin.c_str());
  if (pin.indexOf("READY") >= 0)        Serial.println("  -> OK");
  else if (pin.indexOf("SIM PIN") >= 0) Serial.println("  -> PIN is enabled: disable it in a phone first");
  else                                  Serial.println("  -> SIM not detected: check it is inserted the right way");

  String csq = simCmd("AT+CSQ", "+CSQ", 2000);
  int rssi = 99; sscanf(csq.c_str() + max(0, csq.indexOf("+CSQ:")), "+CSQ: %d", &rssi);
  Serial.printf("Signal    : %s  -> %s\n", csq.c_str(),
                rssi == 99 ? "no signal (antenna? coverage?)" : rssi >= 15 ? "good" : rssi >= 10 ? "OK" : "weak");

  String reg = simCmd("AT+CREG?", "+CREG", 2000);
  bool registered = reg.indexOf(",1") >= 0 || reg.indexOf(",5") >= 0;
  Serial.printf("Network   : %s  -> %s\n", reg.c_str(),
                registered ? "registered" : reg.indexOf(",2") >= 0 ? "searching (wait 10-60 s, then #check)" : "NOT registered");

  Serial.printf("Operator  : %s\n", simCmd("AT+COPS?", "+COPS", 3000).c_str());

  String cbc = simCmd("AT+CBC", "+CBC", 2000);                  // +CBC: 0,<pct>,<mV>
  int a = 0, b = 0, mv = 0; sscanf(cbc.c_str() + max(0, cbc.indexOf("+CBC:")), "+CBC: %d,%d,%d", &a, &b, &mv);
  Serial.printf("Supply    : %d mV at the SIM800 chip -> %s\n", mv,
                mv == 0 ? "unknown" : mv < 3500 ? "TOO LOW (resets during SMS likely)" : "OK");

  simCmd("AT+CMGF=1", "OK", 2000);                              // text mode for SMS
  Serial.println(registered ? "--- ready: type #sms to send a test SMS ---" : "--- not ready for SMS yet ---");
}

void sendTestSms() {
  Serial.printf("Sending test SMS to %s ...\n", TEST_NUMBER);
  String cmd = String("AT+CMGS=\"") + TEST_NUMBER + "\"";
  if (simCmd(cmd.c_str(), ">", 5000).indexOf(">") < 0) { Serial.println("SMS: no prompt '>' -> network or number problem"); return; }
  sim.print("PyroNet test SMS from the central node. If you read this, the SMS path works.");
  sim.write(26);                                                // Ctrl+Z = send
  String r; uint32_t t0 = millis();
  while (millis() - t0 < 20000) {
    while (sim.available()) r += (char)sim.read();
    if (r.indexOf("+CMGS") >= 0 || r.indexOf("ERROR") >= 0) break;
  }
  Serial.println(r.indexOf("+CMGS") >= 0 ? "SMS: SENT" : "SMS: FAILED (credit? number format +216...?)");
}

void setup() {
  Serial.begin(115200);
  delay(1000);
  Serial.println("\n=== SIM800L test (TXD->GPIO16, RXD->GPIO17) ===");
  sim.begin(9600, SERIAL_8N1, SIM_RX_PIN, SIM_TX_PIN);
  delay(3000);                                                  // module boot
  runChecks();
}

void loop() {
  while (Serial.available()) {
    char c = Serial.read();
    if (c == '\r') continue;
    if (c != '\n') { line += c; continue; }
    line.trim();
    if (line == "#check")      runChecks();
    else if (line == "#sms")   sendTestSms();
    else if (line.length())    sim.println(line);              // manual AT command
    line = "";
  }
  while (sim.available()) Serial.write(sim.read());             // module answers / unsolicited messages
}
