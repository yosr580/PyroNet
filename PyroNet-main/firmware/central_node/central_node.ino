/*
  PyroNet - CENTRAL NODE (ESP32 #2)
  - LoRa: receives the 26-byte frames of all field nodes (up to 8), checks CRC, sends ACK
  - Regional danger (report §3.5.1): FWI of the day (entered from the forecast, e.g. EFFIS / INM)
    + VPD x wind from the nodes' own measurements
  - Event score (report §3.7):  S = 0.6 S_node + 25 min(FWI/38, 1) + 15 [corroboration], max 100
    corroboration = camera plume, heat cue, flame sensor, or a second node also reacting
  - Spread (report §3.6.1): ISI from wind + FFMC, head rate of spread per fuel (Canadian FBP form),
    length-to-breadth from wind -> ellipse at +30 / +60 min, direction = downwind
  - Gravity (report §3.6.2): Byram intensity -> means needed
  - Alerts: SMS (SIM800L) + buzzer on FIRE (node level CONFIRMED)
    alert numbers set on http://192.168.4.1/sms (saved in flash), test SMS button there,
    SIM status (card, signal, network, operator) checked every 60 s
  - Local Wi-Fi "PyroNet-NET" (no internet): http://192.168.4.1 = mini Watchtower
    (status, event score, danger, spread drawing, settings, links to every camera)
  - Cameras have fixed addresses (FIELD 192.168.4.200, CENTRAL 192.168.4.201) and announce
    themselves every 30 s on /cam: the page shows them online / offline
  - USB commands: 't' = send a test SMS to every alert number, 's' = SIM status now
  - Field link: LoRa OR the local Wi-Fi (UDP port 4210 on 192.168.4.1), same 28-byte frame,
    same 5-byte ACK. ACK byte 5 = commands: ACK_CMD_CAM_WAKE wakes the field camera for 5 min.
  - MQTT (to Node-RED / the Watchtower PC): publishes
      pyronet/central/status   (retained, every 10 s, LWT "offline")
      pyronet/node/<id>/frame  (every frame, decoded + event score)
      pyronet/node/<id>/alert  (FIRE / cleared)
    subscribes  pyronet/cmd/{camwake,recal,weather,smstest,buzzer,numbers}, pyronet/vision/FIELD
    Broker: the host set on http://192.168.4.1/net, or found automatically on PyroNet-NET (port 1883).
    Optional uplink Wi-Fi (AP+STA with NAT) set on the same page, so the PC can stay on its own network.

  Board "ESP32 Dev Module", USB 115200. Libraries: RadioLib, PubSubClient, ArduinoJson. pyronet_frame.h in the same folder.
  Wiring: LoRa SCK18 MISO19 MOSI23 NSS5 RST14 DIO0 26 (3V3)
          SIM800L V2.2: TXD->GPIO16, RXD->GPIO17, VDD->3V3, 5V + GND from power bank (+1000 uF)
          Buzzer module (optional): signal->GPIO25
*/

#include <RadioLib.h>
#include <WiFi.h>
#include <WebServer.h>
#include <ESPmDNS.h>
#include <Preferences.h>
#include <WiFiUdp.h>
#include <PubSubClient.h>
#include <ArduinoJson.h>
#include "pyronet_frame.h"
#if __has_include("danger_model.h")          // exported by ml/danger_model/pyronet-danger-model.ipynb
  #include "danger_model.h"
  #define HAVE_DANGER_MODEL 1
#else
  #define HAVE_DANGER_MODEL 0
#endif

// ======== settings to edit ========
// Default alert numbers, international format. Used until numbers are saved on http://192.168.4.1/sms
// (the page saves them in flash; they survive a restart). Entries containing 'X' are ignored.
const char* ALERT_NUMBERS[] = {"+21628548169","+21629304427"};
const char* SIM_PIN  = "";                          // SIM PIN if the card still has one ("" = PIN disabled)
const char* NET_SSID = "PyroNet-NET";               // same as in cam_side.ino
const char* NET_PASS = "pyronet123";

// ======== hardware ========
#define SIM_RX_PIN  16
#define SIM_TX_PIN  17
#define BUZZER_PIN  25
SX1278 radio = new Module(LORA_NSS, LORA_DIO0, LORA_RST, RADIOLIB_NC);
HardwareSerial sim(2);
WebServer web(80);

// ======== weather / fuel context (set from the page, defaults = hot dry summer day) ========
float FWI = 30;            // fire weather index of the day (forecast)
float FFMC = 90;           // fine fuel moisture code (forecast)
float windKmh = 20;        // wind speed
int   windFromDeg = 225;   // wind comes FROM (225 = south-west, sirocco-like case)
int   fuel = 1;            // 0 dry grass, 1 Aleppo pine, 2 maquis
const char* FUEL_NAMES[] = {"dry grass", "Aleppo pine", "maquis"};
const float FUEL_A[] = {250, 45, 110}, FUEL_B[] = {0.035, 0.0305, 0.033}, FUEL_C[] = {1.7, 2.0, 1.85};
const float FUEL_LOAD[] = {0.3, 1.5, 1.0};          // kg/m2 consumed (prototype assumption)

// ======== per-node state ========
struct NodeState {
  bool seen = false;
  PyroFrame f;
  uint32_t ms = 0;
  float rssi = 0, snr = 0;
  long lastSeq = -1;
  uint32_t received = 0, lost = 0, dup = 0;
  uint8_t lastLevel = 0;
  uint8_t S = 0;
};
NodeState nodes[9];                                  // index = nodeId (1..8)

// spread prediction result (declared before any function: the Arduino IDE adds prototypes at the top)
struct Spread { float isi, rHead, lb, d30, d60, intensity; int towardDeg; const char* means; };
// MQTT messages queued between the radio loop and the MQTT task
struct MqMsg  { char topic[48]; char payload[1200]; bool retain; };
struct CmdMsg { char topic[48]; char payload[240]; };

// ======== cameras on the local network (fixed addresses, set in cam_side.ino) ========
struct CamEntry { const char* id; IPAddress ip; uint32_t lastSeen; bool camOk; bool online; };
CamEntry cams[] = {{"FIELD", IPAddress(192, 168, 4, 200), 0, false, false},
                   {"CENTRAL", IPAddress(192, 168, 4, 201), 0, false, false}};
const int NCAMS = sizeof(cams) / sizeof(cams[0]);
const uint32_t CAM_TIMEOUT_MS = 75000;               // offline after 2 missed announces (30 s each)

// ======== SMS alert numbers + SIM status ========
#define MAX_NUMBERS 5
String alertNums[MAX_NUMBERS];
int nNums = 0;
Preferences prefs;
bool simBusy = false;                                // a SIM command is running (no nested use from the web page)
bool simRegistered = false;
int  simCsq = 99;
String simCard = "?", simOperator = "?";
uint32_t simCheckedMs = 0;

volatile bool rxFlag = false;
void IRAM_ATTR onRx() { rxFlag = true; }
bool simOk = false;
bool loraOk = false;
uint32_t lastSmsMs = 0;
String smsStatus = "no SMS sent yet";
String testStatus = "";
bool testRequested = false;                          // set by the web page / MQTT / USB, done in loop()

void listen() { rxFlag = false; radio.startReceive(); }

// ======== Wi-Fi field link + MQTT ========
#define CAM_NODE 1                                   // the node that carries the FIELD camera
WiFiUDP udp;
WiFiClient mqttNet;
PubSubClient mqtt(mqttNet);
char upSsid[33] = "", upPass[65] = "", mqttHost[40] = "";   // from http://192.168.4.1/net (flash)
char brokerIp[16] = "";                              // broker in use (given to the camera on /cam)
volatile bool mqttUp = false;
bool naptOn = false;
bool camWakePending[9] = {false};                    // send ACK_CMD_CAM_WAKE with the next ACK to that node
bool recalPending[9] = {false};                      // send ACK_CMD_RECAL with the next ACK to that node
bool buzzerOn = false;                               // buzzer sounding (FIRE); silenced from the Watchtower
float visionP = -1; bool visionFire = false; uint32_t visionMs = 0;   // PC fire CNN verdict on the FIELD image
uint32_t lastStatusMs = 0;
QueueHandle_t pubQ, cmdQ;

void mqttPublish(const String& topic, const String& payload, bool retain = false) {
  MqMsg m;
  strlcpy(m.topic, topic.c_str(), sizeof(m.topic));
  strlcpy(m.payload, payload.c_str(), sizeof(m.payload));
  m.retain = retain;
  if (pubQ) xQueueSend(pubQ, &m, 0);                 // never blocks the radio loop (dropped if full)
}

// ================= models =================
bool nodeFresh(int id) { return nodes[id].seen && millis() - nodes[id].ms < 120000; }

// Event score, report §3.7
// Initial Spread Index from FFMC and wind (Canadian FWI system), shared by the danger model and the spread
float currentIsi() {
  float m  = 147.2f * (101 - FFMC) / (59.5f + FFMC);
  float fF = 91.9f * exp(-0.1386f * m) * (1 + pow(m, 5.31f) / 4.93e7f);
  return 0.208f * exp(0.05039f * windKmh) * fF;
}

// Danger term of the event score, 0..1: trained P(fire day) if danger_model.h is present, else FWI / 38
float dangerTerm() {
#if HAVE_DANGER_MODEL
  return danger_probability(FFMC, currentIsi(), FWI);
#else
  return min(FWI / 38.0f, 1.0f);
#endif
}

uint8_t eventScore(int id) {
  const PyroFrame& f = nodes[id].f;
  bool corr = (f.cues & (CUE_CAM | CUE_HEAT | CUE_FLAME));   // evidence independent of the gas sensors
  for (int j = 1; j <= 8; j++)                       // a neighbour also reacting
    if (j != id && nodeFresh(j) && nodes[j].f.level >= 1) corr = true;
  if (id == CAM_NODE && visionFire && millis() - visionMs < 60000) corr = true;   // PC fire CNN on the camera image
  float s = 0.6f * f.sNode + 25.0f * dangerTerm() + (corr ? 15 : 0);
  return (uint8_t)constrain(lroundf(s), 0, 100);
}

const char* dangerClass(float fwi) {
#if HAVE_DANGER_MODEL
  return danger_class_name(danger_probability(FFMC, currentIsi(), fwi));
#endif
  if (fwi < 5)  return "LOW";
  if (fwi < 12) return "MODERATE";
  if (fwi < 24) return "HIGH";
  if (fwi < 38) return "VERY HIGH";
  return "EXTREME";
}

// Report §3.6.1-3.6.2 (Canadian FBP form + Byram intensity)
Spread computeSpread() {
  Spread s;
  s.isi   = currentIsi();
  s.rHead = FUEL_A[fuel] * pow(1 - exp(-FUEL_B[fuel] * s.isi), FUEL_C[fuel]);   // m/min
  s.lb    = 1 + 8.729f * pow(1 - exp(-0.030f * windKmh), 2.155f);
  s.d30   = s.rHead * 30;
  s.d60   = s.rHead * 60;
  s.towardDeg = (windFromDeg + 180) % 360;           // flat terrain: spreads downwind
  s.intensity = 300 * FUEL_LOAD[fuel] * s.rHead;     // kW/m
  s.means = s.intensity < 500 ? "hand crews" : s.intensity < 2000 ? "engines" :
            s.intensity < 4000 ? "heavy machinery" : "aerial support";
  return s;
}

const char* compass(int deg) {
  static const char* n[] = {"N", "NE", "E", "SE", "S", "SW", "W", "NW"};
  return n[((deg + 22) % 360) / 45];
}

// ================= SIM800L =================
bool simCmd(const char* cmd, const char* expect, uint32_t timeoutMs, String* out = nullptr) {
  while (sim.available()) sim.read();
  sim.println(cmd);
  String r; uint32_t t0 = millis();
  while (millis() - t0 < timeoutMs) {
    while (sim.available()) r += (char)sim.read();
    if (r.indexOf(expect) >= 0 || r.indexOf("ERROR") >= 0) break;
    web.handleClient();
  }
  if (out) *out = r;
  return r.indexOf(expect) >= 0;
}

// --- alert numbers: flash (Preferences) first, else the defaults above ---
bool validNumber(const String& n) {
  if (n.length() < 8 || n.length() > 16) return false;
  for (int i = 0; i < (int)n.length(); i++)
    if (!(isdigit(n[i]) || (i == 0 && n[i] == '+'))) return false;
  return true;
}

int parseNumbers(const String& list) {             // "a, b; c" -> alertNums[], returns count
  nNums = 0;
  String cur;
  for (int i = 0; i <= (int)list.length(); i++) {
    char c = i < (int)list.length() ? list[i] : ',';
    if (c == ',' || c == ';' || c == '\n' || c == '\r') {
      cur.trim(); cur.replace(" ", "");
      if (validNumber(cur) && nNums < MAX_NUMBERS) alertNums[nNums++] = cur;
      cur = "";
    } else cur += c;
  }
  return nNums;
}

String numbersText() {
  String t;
  for (int i = 0; i < nNums; i++) t += (i ? ", " : "") + alertNums[i];
  return t;
}

void loadNumbers() {
  prefs.begin("pyronet", true);
  String saved = prefs.getString("nums", "");
  prefs.end();
  if (saved.length()) parseNumbers(saved);
  else {
    String def;
    for (const char* n : ALERT_NUMBERS) def += String(n) + ",";
    parseNumbers(def);                              // placeholders with 'X' are dropped here
  }
  if (nNums) Serial.printf("[SMS] alert numbers: %s\n", numbersText().c_str());
  else Serial.println("[SMS] NO alert number set -> open http://192.168.4.1/sms (or edit ALERT_NUMBERS)");
}

void saveNumbers(const String& list) {
  parseNumbers(list);
  prefs.begin("pyronet", false);
  prefs.putString("nums", numbersText());
  prefs.end();
  Serial.printf("[SMS] numbers saved: %s\n", nNums ? numbersText().c_str() : "(none)");
}

// --- SIM status, refreshed every 60 s ---
void simRefresh() {
  if (simBusy) return;
  simBusy = true;
  String r;
  if (!simOk) {                                     // not answering yet: try again
    for (int i = 0; i < 3 && !simOk; i++) simOk = simCmd("AT", "OK", 800);
    if (simOk) { simCmd("ATE0", "OK", 1000); simCmd("AT+CMGF=1", "OK", 2000); Serial.println("[SIM] module answers now"); }
  }
  if (simOk) {
    simCmd("AT+CPIN?", "+CPIN", 3000, &r);
    if (r.indexOf("READY") >= 0) simCard = "ready";
    else if (r.indexOf("SIM PIN") >= 0) {
      simCard = "PIN required";
      if (strlen(SIM_PIN)) { String c = String("AT+CPIN=") + SIM_PIN; simCmd(c.c_str(), "OK", 5000); }
    } else simCard = "not detected (inserted the right way?)";
    simCmd("AT+CSQ", "+CSQ", 2000, &r);
    int k = r.indexOf("+CSQ:"); simCsq = k >= 0 ? r.substring(k + 5).toInt() : 99;
    simCmd("AT+CREG?", "+CREG", 2000, &r);
    simRegistered = r.indexOf(",1") >= 0 || r.indexOf(",5") >= 0;
    simCmd("AT+COPS?", "+COPS", 3000, &r);
    int q1 = r.indexOf('"'), q2 = r.indexOf('"', q1 + 1);
    simOperator = (q1 >= 0 && q2 > q1) ? r.substring(q1 + 1, q2) : String("-");
  }
  simCheckedMs = millis();
  simBusy = false;
}

String simSummary() {
  if (!simOk) return "SIM800L not answering (TXD/RXD, VDD 3V3, 5 V 2 A, GND)";
  String q = simCsq == 99 ? "no signal" : simCsq >= 15 ? "good" : simCsq >= 10 ? "ok" : "weak";
  return "card " + simCard + ", " + (simRegistered ? "registered on " + simOperator : String("NOT registered")) +
         ", signal " + String(simCsq) + " (" + q + ")";
}

void initSim() {
  sim.begin(9600, SERIAL_8N1, SIM_RX_PIN, SIM_TX_PIN);
  delay(2000);
  for (int i = 0; i < 5 && !simOk; i++) simOk = simCmd("AT", "OK", 1000);
  if (!simOk) { Serial.println("[SIM] no answer -> check TXD/RXD, VDD 3V3, 5V 2A, GND (retried every 60 s)"); return; }
  simCmd("ATE0", "OK", 1000);
  simCmd("AT+CMGF=1", "OK", 2000);
  simRefresh();
  Serial.printf("[SIM] %s\n", simSummary().c_str());
  if (!simRegistered) Serial.println("[SIM] not registered yet: normal for 10-60 s after power-up (LED blinks every 3 s when registered)");
}

bool sendSms(const String& number, const String& text) {
  if (!simOk) return false;
  String cmd = "AT+CMGS=\"" + number + "\"";
  if (!simCmd(cmd.c_str(), ">", 5000)) return false;
  sim.print(text);
  sim.write(26);
  String r; uint32_t t0 = millis();
  while (millis() - t0 < 20000) {
    while (sim.available()) r += (char)sim.read();
    if (r.indexOf("+CMGS") >= 0 || r.indexOf("ERROR") >= 0) break;
    web.handleClient();
  }
  return r.indexOf("+CMGS") >= 0;
}

// sends text to every alert number, returns how many were sent
int smsAll(const String& text, const char* tag) {
  if (nNums == 0) { Serial.printf("[SMS] %s: no alert number set (http://192.168.4.1/sms)\n", tag); return 0; }
  simBusy = true;
  int ok = 0;
  for (int i = 0; i < nNums; i++) {
    bool sent = sendSms(alertNums[i], text);
    Serial.printf("[SMS] %s %s -> %s\n", tag, alertNums[i].c_str(), sent ? "SENT" : "FAILED");
    ok += sent;
  }
  simBusy = false;
  return ok;
}

void sendTestSms() {
  int ok = smsAll("PyroNet test: SMS alerts from the central node work.", "test");
  lastStatusMs = 0;
  testStatus = String(ok) + "/" + nNums + " test SMS sent" + (ok < nNums ? " - check credit, signal and number format" : "");
}

void fireAlert(int id) {
  digitalWrite(BUZZER_PIN, HIGH); buzzerOn = true;
  if (lastSmsMs != 0 && millis() - lastSmsMs < 5UL * 60 * 1000) { Serial.println("[SMS] skipped (cooldown)"); return; }
  Spread sp = computeSpread();
  String msg = "PYRONET FIRE ALERT node " + String(id) + ", score " + String(nodes[id].S) + "/100. " +
               "Spreading " + compass(sp.towardDeg) + ", ~" + String((int)sp.d30) + " m in 30 min (" +
               FUEL_NAMES[fuel] + "). Danger " + dangerClass(FWI) + ". Follow civil protection instructions.";
  int ok = smsAll(msg, "fire");
  lastSmsMs = millis();
  smsStatus = String(ok) + "/" + nNums + " fire SMS sent (node " + id + ")";
}

// ================= web (mini Watchtower) =================
String cueText(uint8_t c) {
  String s;
  if (c & CUE_GAS) s += "GAS ";
  if (c & CUE_CO) s += "CO ";
  if (c & CUE_HEAT) s += "HEAT ";
  if (c & CUE_CAM) s += "CAMERA ";
  if (c & CUE_DRIFT) s += "DRIFT ";
  if (c & CUE_FLAME) s += "FLAME ";
  return s.length() ? s : String("none");
}

String spreadSvg(const Spread& sp) {
  // node at the centre, ellipses for +30 and +60 min, arrow = spread direction (north up)
  float scale = 110.0f / max(sp.d60, 1.0f);
  String svg = "<svg viewBox='-150 -150 300 300' width='280' height='280' style='background:#1b1b1b'>"
               "<text x='0' y='-135' fill='#888' font-size='12' text-anchor='middle'>N</text>";
  for (int k = 0; k < 2; k++) {
    float d = (k == 0 ? sp.d30 : sp.d60) * scale;
    float back = d * 0.15f;
    float a = (d + back) / 2, b = a / sp.lb, c = (d - back) / 2;
    float th = sp.towardDeg * DEG_TO_RAD;
    float cx = c * sin(th), cy = -c * cos(th);
    svg += "<ellipse cx='" + String(cx, 1) + "' cy='" + String(cy, 1) + "' rx='" + String(a, 1) + "' ry='" +
           String(b, 1) + "' transform='rotate(" + String(sp.towardDeg - 90) + " " + String(cx, 1) + " " +
           String(cy, 1) + ")' fill='" + (k == 0 ? "rgba(255,80,0,0.45)" : "rgba(255,160,0,0.18)") +
           "' stroke='#f80'/>";
  }
  float ax = 125 * sin(sp.towardDeg * DEG_TO_RAD), ay = -125 * cos(sp.towardDeg * DEG_TO_RAD);
  svg += "<line x1='0' y1='0' x2='" + String(ax, 1) + "' y2='" + String(ay, 1) + "' stroke='#fff' stroke-dasharray='4'/>"
         "<circle r='6' fill='#e00'/><text x='8' y='-8' fill='#fff' font-size='11'>node</text></svg>";
  return svg;
}

void handleRoot() {
  Spread sp = computeSpread();
  int worst = 0;
  for (int i = 1; i <= 8; i++) if (nodes[i].seen && (!worst || nodes[i].S > nodes[worst].S)) worst = i;
  bool fire = false;
  for (int i = 1; i <= 8; i++) if (nodeFresh(i) && nodes[i].f.level >= 3) fire = true;

  String h = "<!DOCTYPE html><html><head><meta name='viewport' content='width=device-width,initial-scale=1'>"
             "<meta http-equiv='refresh' content='4'><title>PyroNet Watchtower</title><style>"
             "body{font-family:sans-serif;background:#111;color:#eee;margin:0;padding:10px;max-width:720px}"
             ".b{padding:12px;font-size:22px;font-weight:bold;text-align:center;border-radius:6px;margin:6px 0}"
             "table{border-collapse:collapse;width:100%}td,th{padding:5px;border-bottom:1px solid #333;text-align:left}"
             "a{color:#f80}h3{margin:14px 0 4px}input,select{width:70px}</style></head><body>"
             "<h2 style='margin:4px 0'>PyroNet Watchtower (local)</h2>";
  if (fire) h += "<div class='b' style='background:#c00'>FIRE DETECTED - node " + String(worst) + "</div>";
  else      h += "<div class='b' style='background:#1a7f37'>No confirmed fire</div>";
  h += "<p>Regional danger: <b>" + String(dangerClass(FWI)) + "</b> (FWI " + String(FWI, 0) +
       (HAVE_DANGER_MODEL ? ", P(fire day) " + String(100 * dangerTerm(), 0) + " %" : String("")) +
       ") | wind " + String(windKmh, 0) + " km/h from " + compass(windFromDeg) + "</p>";

  h += "<h3>Field nodes</h3><table><tr><th>Node</th><th>Level</th><th>Event score S</th><th>S_node</th>"
       "<th>Cues</th><th>T / RH / VPD</th><th>Radio</th></tr>";
  const char* col[] = {"#1a7f37", "#b8a200", "#d06000", "#c00000"};
  for (int i = 1; i <= 8; i++) {
    if (!nodes[i].seen) continue;
    const PyroFrame& f = nodes[i].f;
    uint8_t lv = min(f.level, (uint8_t)3);
    h += "<tr><td>" + String(i) + "</td><td style='background:" + col[lv] + "'>" + LEVEL_NAMES[lv] +
         ((f.flags & FLAG_CALIBRATING) ? " (calib.)" : "") + "</td><td><b>" + String(nodes[i].S) +
         "</b>/100</td><td>" + String(f.sNode) + "</td><td>" + cueText(f.cues) + "</td><td>";
    if (f.flags & FLAG_DHT_OK) {
      h += String(f.temp_x10 / 10.0, 1) + "C / " + f.rh + "% / " + String(f.vpd_x10 / 10.0, 1) + "kPa";
      if (f.flags & FLAG_BME_OK) h += " / " + String(f.press_x10 / 10.0, 0) + " hPa (BME280)";
      else                       h += " (DHT11)";
    } else h += "-";
    h += "</td><td>" + String(nodes[i].rssi, 0) + " dBm, " + String((millis() - nodes[i].ms) / 1000) + "s ago, lost " +
         nodes[i].lost + "</td></tr>";
    h += "<tr><td></td><td colspan='6' style='color:#aaa;font-size:13px'>air: ";
    for (int k = 0; k < 4; k++) h += String(MQ_NAMES[k]) + " " + String(f.mqDev_x10[k] / 10.0, 1) + "% &nbsp;";
    h += "| camera: " + String((f.flags & FLAG_CAM_OK) ? "ok" : "-") + ", smoke p=" + String(f.camProb) + "% bearing " +
         String(f.camBearing) + "&deg;</td></tr>";
  }
  if (!worst) h += "<tr><td colspan='7'>waiting for the first LoRa frame...</td></tr>";
  h += "</table>";

  h += "<h3>Spread prediction (" + String(FUEL_NAMES[fuel]) + ")</h3>" + spreadSvg(sp) +
       "<p>Head spreads toward <b>" + compass(sp.towardDeg) + "</b> at <b>" + String(sp.rHead, 1) + " m/min</b> "
       "(ISI " + String(sp.isi, 1) + ", L/B " + String(sp.lb, 2) + "): <b>" + String((int)sp.d30) + " m</b> at +30 min, <b>" +
       String((int)sp.d60) + " m</b> at +60 min (&plusmn;30% wind band). Intensity ~" + String((int)sp.intensity) +
       " kW/m &rarr; <b>" + sp.means + "</b>.</p>";

  h += "<h3>Alerts</h3><p>SIM: " + simSummary() + "<br>Numbers: " + (nNums ? numbersText() : String("<b>none set</b>")) +
       "<br>Last alert: " + smsStatus + "<br><a href='/sms'>SMS settings and test</a></p>";

  h += "<h3>Camera (field node)</h3>";
  bool camAwake = nodes[CAM_NODE].seen && (nodes[CAM_NODE].f.flags & FLAG_CAM_AWAKE);
  for (int i = 0; i < NCAMS; i++) {
    String url = "http://" + cams[i].ip.toString() + "/";
    if (cams[i].online)
      h += "<p>Camera " + String(cams[i].id) + ": <b style='color:#3c3'>awake, online</b> " + (cams[i].camOk ? "" : "(sensor error) ") +
           "<a href='" + url + "'>" + url + "</a> (seen " + String((millis() - cams[i].lastSeen) / 1000) + " s ago)</p>";
    else
      h += "<p>Camera " + String(cams[i].id) + ": <b style='color:#888'>" + (camAwake ? "waking up..." : "asleep") +
           "</b> (it only runs while a fire is suspected, or for 5 min on request)</p>";
  }
  if (visionP >= 0 && millis() - visionMs < 120000)
    h += "<p>Fire CNN (PC) on the last image: <b>" + String(visionFire ? "FIRE/SMOKE" : "clear") + "</b> p=" + String(visionP, 2) + "</p>";
  h += "<form action='/camwake' method='post'><button type='submit'" + String(camWakePending[CAM_NODE] ? " disabled" : "") +
       ">" + (camWakePending[CAM_NODE] ? "wake request sent with the next ACK..." : "Wake the camera for 5 min") + "</button></form>";

  h += "<h3>Network</h3><p>MQTT broker: " + (mqttUp ? "<b style='color:#3c3'>connected</b> " + String(brokerIp) : String("<b>not connected</b>")) +
       " | uplink: " + (strlen(upSsid) ? String(upSsid) + (WiFi.status() == WL_CONNECTED ? " (" + WiFi.localIP().toString() + ")" : " (not joined)") : String("none")) +
       " | <a href='/net'>network settings</a>";
  if (brokerIp[0]) h += "<br>Dashboard: <a href='http://" + String(brokerIp) + ":1880/dashboard'>http://" + brokerIp + ":1880/dashboard</a>"
                        " | Watchtower: <a href='http://" + String(brokerIp) + ":8000/'>http://" + brokerIp + ":8000/</a>";
  h += "</p>";

  h += "<h3>Weather context (from forecast)</h3><form action='/set'>"
       "FWI <input name='fwi' value='" + String(FWI, 0) + "'> FFMC <input name='ffmc' value='" + String(FFMC, 0) +
       "'> wind km/h <input name='ws' value='" + String(windKmh, 0) + "'> from &deg; <input name='wd' value='" +
       String(windFromDeg) + "'> fuel <select name='fuel'>";
  for (int k = 0; k < 3; k++) h += "<option value='" + String(k) + "'" + (k == fuel ? " selected" : "") + ">" + FUEL_NAMES[k] + "</option>";
  h += "</select> <input type='submit' value='Apply' style='width:auto'></form>"
       "<p style='color:#888;font-size:12px'>Local network only, no internet. Live view stops after 5 min; nothing is recorded.</p>"
       "</body></html>";
  web.send(200, "text/html", h);
}

void handleSet() {
  if (web.hasArg("fwi"))  FWI = constrain(web.arg("fwi").toFloat(), 0, 150);
  if (web.hasArg("ffmc")) FFMC = constrain(web.arg("ffmc").toFloat(), 0, 101);
  if (web.hasArg("ws"))   windKmh = constrain(web.arg("ws").toFloat(), 0, 120);
  if (web.hasArg("wd"))   windFromDeg = ((web.arg("wd").toInt() % 360) + 360) % 360;
  if (web.hasArg("fuel")) fuel = constrain(web.arg("fuel").toInt(), 0, 2);
  for (int i = 1; i <= 8; i++) if (nodes[i].seen) nodes[i].S = eventScore(i);
  lastStatusMs = 0;                                  // publish the new context now
  Serial.printf("[SET] FWI %.0f FFMC %.0f wind %.0f km/h from %d deg, fuel %s\n", FWI, FFMC, windKmh, windFromDeg, FUEL_NAMES[fuel]);
  web.sendHeader("Location", "/");
  web.send(303);
}

// camera announce: GET /cam?id=FIELD&ok=1 (every 30 s, from cam_side.ino)
void handleCam() {
  String id = web.arg("id");
  IPAddress from = web.client().remoteIP();
  for (int i = 0; i < NCAMS; i++) {
    if (id != cams[i].id) continue;
    if (!cams[i].online || from != cams[i].ip)
      Serial.printf("[NET] camera %s online at http://%s/\n", cams[i].id, from.toString().c_str());
    cams[i].ip = from; cams[i].lastSeen = millis(); cams[i].online = true; cams[i].camOk = web.arg("ok") == "1";
  }
  web.send(200, "text/plain", brokerIp[0] ? String("ok broker=") + brokerIp : String("ok"));
}

void handleCamWake() {
  camWakePending[CAM_NODE] = true;
  Serial.println("[CAM] wake requested from the web page (sent with the next ACK)");
  web.sendHeader("Location", "/");
  web.send(303);
}

// network settings: uplink Wi-Fi (optional) + MQTT broker host (optional: empty = auto-discovery on PyroNet-NET)
void handleNet() {
  String h = "<!DOCTYPE html><html><head><meta name='viewport' content='width=device-width,initial-scale=1'>"
             "<title>PyroNet network</title><style>body{font-family:sans-serif;background:#111;color:#eee;padding:10px;max-width:600px}"
             "a{color:#f80}input{width:100%;font-size:16px;margin:4px 0 10px}button{font-size:16px;padding:8px 14px}</style></head><body>"
             "<h2>Network</h2><p>Local Wi-Fi: <b>" NET_SSID_DEF "</b> at 192.168.4.1<br>Uplink: " +
             (strlen(upSsid) ? String(upSsid) + (WiFi.status() == WL_CONNECTED ? ", joined, IP " + WiFi.localIP().toString() +
                                                 (naptOn ? " (NAT on)" : "") : String(", NOT joined")) : String("none")) +
             "<br>MQTT: " + (mqttUp ? String("connected to ") + brokerIp : String("not connected")) +
             (strlen(mqttHost) ? String(" (host ") + mqttHost + ")" : String(" (auto-discovery on " NET_SSID_DEF ")")) + "</p>"
             "<form action='/net/save' method='post'>"
             "<p>Uplink Wi-Fi name (empty = none; the PC then joins " NET_SSID_DEF "):</p><input name='ss' value='" + String(upSsid) + "'>"
             "<p>Uplink password:</p><input name='pw' type='password' value='" + String(upPass) + "'>"
             "<p>MQTT broker host (the PC running Node-RED; empty = find it automatically on " NET_SSID_DEF "):</p>"
             "<input name='mq' value='" + String(mqttHost) + "' placeholder='e.g. 192.168.1.20'>"
             "<button type='submit'>Save and restart</button></form>"
             "<p style='color:#888;font-size:13px'>With an uplink, the access point moves to the uplink's channel; the field node "
             "and camera reconnect by themselves.</p><p><a href='/'>Back to the Watchtower</a></p></body></html>";
  web.send(200, "text/html", h);
}

void handleNetSave() {
  prefs.begin("pyronet", false);
  prefs.putString("upss", web.arg("ss"));
  prefs.putString("uppw", web.arg("pw"));
  prefs.putString("mqtt", web.arg("mq"));
  prefs.end();
  web.send(200, "text/html", "<meta http-equiv='refresh' content='8;url=/'>Saved, restarting...");
  delay(500);
  ESP.restart();
}

void loadNet() {
  prefs.begin("pyronet", true);
  strlcpy(upSsid, prefs.getString("upss", "").c_str(), sizeof(upSsid));
  strlcpy(upPass, prefs.getString("uppw", "").c_str(), sizeof(upPass));
  strlcpy(mqttHost, prefs.getString("mqtt", "").c_str(), sizeof(mqttHost));
  prefs.end();
}

// ================= MQTT (own task on core 0: never delays a LoRa ACK) =================
bool discoverBroker(IPAddress& ip) {               // a PC on PyroNet-NET with port 1883 open
  WiFiClient c;
  for (int a = 2; a <= 40; a++) {
    if (a == 200) continue;
    IPAddress t(192, 168, 4, a);
    if (c.connect(t, 1883, 120)) { c.stop(); ip = t; return true; }
  }
  return false;
}

void onMqtt(char* topic, byte* payload, unsigned int len) {
  CmdMsg m;
  strlcpy(m.topic, topic, sizeof(m.topic));
  len = min(len, (unsigned int)sizeof(m.payload) - 1);
  memcpy(m.payload, payload, len); m.payload[len] = 0;
  xQueueSend(cmdQ, &m, 0);                           // handled in loop()
}

void mqttTask(void*) {
  uint32_t lastTry = 0;
  mqtt.setBufferSize(1536);
  mqtt.setCallback(onMqtt);
  mqtt.setKeepAlive(20);
  for (;;) {
    if (!mqtt.connected()) {
      if (mqttUp) { mqttUp = false; }
      if (millis() - lastTry > 5000) {
        lastTry = millis();
        IPAddress ip; bool have = false;
        if (strlen(mqttHost)) have = ip.fromString(mqttHost) || WiFi.hostByName(mqttHost, ip);
        else if (WiFi.softAPgetStationNum() > 0) have = discoverBroker(ip);
        if (have) {
          mqtt.setServer(ip, 1883);
          if (mqtt.connect("pyronet-central", "pyronet/central/status", 1, true, "{\"online\":false}")) {
            strlcpy(brokerIp, ip.toString().c_str(), sizeof(brokerIp));
            mqtt.subscribe("pyronet/cmd/#");
            mqtt.subscribe("pyronet/vision/FIELD");
            mqttUp = true;
            lastStatusMs = 0;                        // status right away
          }
        }
      }
    } else mqtt.loop();
    MqMsg m;
    while (mqtt.connected() && xQueueReceive(pubQ, &m, 0) == pdTRUE) mqtt.publish(m.topic, m.payload, m.retain);
    vTaskDelay(pdMS_TO_TICKS(20));
  }
}

String frameJson(int id, const char* via) {
  const NodeState& n = nodes[id];
  const PyroFrame& f = n.f;
  JsonDocument d;
  d["node"] = id; d["seq"] = f.seq; d["level"] = min(f.level, (uint8_t)3);
  d["levelName"] = LEVEL_NAMES[min(f.level, (uint8_t)3)];
  d["calibrating"] = (bool)(f.flags & FLAG_CALIBRATING);
  d["S"] = n.S; d["sNode"] = f.sNode; d["danger"] = dangerTerm(); d["dangerClass"] = dangerClass(FWI);
  JsonObject c = d["cues"].to<JsonObject>();
  c["gas"] = (bool)(f.cues & CUE_GAS);   c["co"] = (bool)(f.cues & CUE_CO);
  c["heat"] = (bool)(f.cues & CUE_HEAT); c["cam"] = (bool)(f.cues & CUE_CAM);
  c["drift"] = (bool)(f.cues & CUE_DRIFT); c["flame"] = (bool)(f.cues & CUE_FLAME);
  if (f.flags & FLAG_DHT_OK) { d["t"] = f.temp_x10 / 10.0; d["rh"] = f.rh; d["vpd"] = f.vpd_x10 / 10.0; }
  if (f.flags & FLAG_BME_OK) d["p"] = f.press_x10 / 10.0;
  JsonObject mq = d["mq"].to<JsonObject>();
  for (int k = 0; k < 4; k++) mq[MQ_NAMES[k]] = f.mqDev_x10[k] / 10.0;
  d["camOk"] = (bool)(f.flags & FLAG_CAM_OK); d["camAwake"] = (bool)(f.flags & FLAG_CAM_AWAKE);
  d["camProb"] = f.camProb; d["camBearing"] = f.camBearing;
  d["via"] = via; d["rssi"] = n.rssi; d["lost"] = n.lost;
  String s; serializeJson(d, s);
  return s;
}

void publishStatus() {
  Spread sp = computeSpread();
  JsonDocument d;
  d["online"] = true; d["uptime"] = millis() / 1000;
  d["lora"] = loraOk; d["uplink"] = WiFi.status() == WL_CONNECTED; d["stations"] = WiFi.softAPgetStationNum();
  d["sim"] = simSummary(); d["simOk"] = simOk && simRegistered; d["numbers"] = nNums; d["lastSms"] = smsStatus;
  d["numbersList"] = numbersText(); d["testSms"] = testStatus; d["buzzer"] = buzzerOn;
  d["csq"] = simCsq; d["simRegistered"] = simRegistered; d["operator"] = simOperator;
  d["mqttHost"] = mqttHost; d["uplinkSsid"] = upSsid; d["ip"] = WiFi.localIP().toString();
  JsonArray pend = d["pending"].to<JsonArray>();
  for (int i = 1; i <= 8; i++) {
    if (camWakePending[i]) pend.add("camwake:" + String(i));
    if (recalPending[i])   pend.add("recal:" + String(i));
  }
  d["fwi"] = FWI; d["ffmc"] = FFMC; d["windKmh"] = windKmh; d["windFrom"] = windFromDeg; d["fuel"] = FUEL_NAMES[fuel];
  d["danger"] = dangerTerm(); d["dangerClass"] = dangerClass(FWI);
  JsonObject s = d["spread"].to<JsonObject>();
  s["toward"] = compass(sp.towardDeg); s["towardDeg"] = sp.towardDeg; s["rHead"] = sp.rHead;
  s["d30"] = (int)sp.d30; s["d60"] = (int)sp.d60; s["intensity"] = (int)sp.intensity; s["means"] = sp.means;
  JsonObject c = d["camera"].to<JsonObject>();
  c["online"] = cams[0].online; c["awake"] = nodes[CAM_NODE].seen && (nodes[CAM_NODE].f.flags & FLAG_CAM_AWAKE);
  c["wakePending"] = camWakePending[CAM_NODE]; c["ip"] = cams[0].ip.toString();
  String out; serializeJson(d, out);
  mqttPublish("pyronet/central/status", out, true);
}

void handleCommand(const CmdMsg& m) {
  String t = m.topic;
  if (t == "pyronet/cmd/camwake") {
    int id = atoi(m.payload); if (id < 1 || id > 8) id = CAM_NODE;
    camWakePending[id] = true;
    Serial.printf("[MQTT] camera wake requested for node %d\n", id);
  } else if (t == "pyronet/cmd/recal") {
    int id = atoi(m.payload); if (id < 1 || id > 8) id = CAM_NODE;
    recalPending[id] = true;
    Serial.printf("[MQTT] recalibration requested for node %d\n", id);
  } else if (t == "pyronet/cmd/buzzer") {
    if (strcmp(m.payload, "off") == 0) { digitalWrite(BUZZER_PIN, LOW); buzzerOn = false; Serial.println("[MQTT] buzzer silenced"); }
    else if (strcmp(m.payload, "test") == 0) { digitalWrite(BUZZER_PIN, HIGH); delay(300); digitalWrite(BUZZER_PIN, buzzerOn ? HIGH : LOW); }
    lastStatusMs = 0;
  } else if (t == "pyronet/cmd/numbers") {
    saveNumbers(String(m.payload));
    lastStatusMs = 0;
  } else if (t == "pyronet/cmd/smstest") {
    testRequested = true;
  } else if (t == "pyronet/cmd/weather") {
    JsonDocument d;
    if (deserializeJson(d, m.payload)) return;
    if (d["fwi"].is<float>())  FWI = constrain(d["fwi"].as<float>(), 0, 150);
    if (d["ffmc"].is<float>()) FFMC = constrain(d["ffmc"].as<float>(), 0, 101);
    if (d["ws"].is<float>())   windKmh = constrain(d["ws"].as<float>(), 0, 120);
    if (d["wd"].is<int>())     windFromDeg = ((d["wd"].as<int>() % 360) + 360) % 360;
    if (d["fuel"].is<int>())   fuel = constrain(d["fuel"].as<int>(), 0, 2);
    for (int i = 1; i <= 8; i++) if (nodes[i].seen) nodes[i].S = eventScore(i);
    Serial.printf("[MQTT] weather: FWI %.0f FFMC %.0f wind %.0f km/h from %d, fuel %s\n", FWI, FFMC, windKmh, windFromDeg, FUEL_NAMES[fuel]);
    lastStatusMs = 0;
  } else if (t == "pyronet/vision/FIELD") {
    JsonDocument d;
    if (deserializeJson(d, m.payload)) return;
    visionP = d["p"] | 0.0f; visionFire = d["fire"] | false; visionMs = millis();
    if (visionFire) Serial.printf("[VISION] PC fire CNN: FIRE/SMOKE p=%.2f on the field camera image\n", visionP);
  }
}

void checkCameras() {
  for (int i = 0; i < NCAMS; i++)
    if (cams[i].online && millis() - cams[i].lastSeen > CAM_TIMEOUT_MS) {
      cams[i].online = false;
      Serial.printf("[NET] camera %s offline (no announce for %lu s)\n", cams[i].id, CAM_TIMEOUT_MS / 1000);
    }
}

// SMS settings page (no auto-refresh, so typing is not interrupted)
void handleSms() {
  String h = "<!DOCTYPE html><html><head><meta name='viewport' content='width=device-width,initial-scale=1'>"
             "<title>PyroNet SMS</title><style>body{font-family:sans-serif;background:#111;color:#eee;padding:10px;max-width:600px}"
             "a{color:#f80}textarea{width:100%;font-size:16px}button{font-size:16px;padding:8px 14px;margin:6px 0}</style></head><body>"
             "<h2>SMS alerts</h2><p>SIM: " + simSummary() + "<br><span style='color:#888'>checked " +
             String((millis() - simCheckedMs) / 1000) + " s ago</span></p>"
             "<form action='/sms/save' method='post'><p>Alert numbers, international format, comma separated (max " +
             String(MAX_NUMBERS) + "):</p><textarea name='nums' rows='3' placeholder='+21612345678, +21698765432'>" +
             numbersText() + "</textarea><br><button type='submit'>Save numbers</button></form>"
             "<form action='/sms/test' method='post'><button type='submit'" + (nNums ? "" : " disabled") +
             ">Send a test SMS to every number</button></form>";
  if (testStatus.length()) h += "<p><b>" + testStatus + "</b></p>";
  h += "<p style='color:#888;font-size:13px'>A fire alert SMS goes to every number when a node reaches FIRE (5-min cooldown). "
       "The SIM needs credit and the PIN disabled (or SIM_PIN set in the code).</p><p><a href='/'>Back to the Watchtower</a></p></body></html>";
  web.send(200, "text/html", h);
}

void handleSmsSave() {
  saveNumbers(web.arg("nums"));
  testStatus = String(nNums) + " number(s) saved";
  web.sendHeader("Location", "/sms");
  web.send(303);
}

void handleSmsTest() {
  testRequested = true;                              // sent from loop(): never inside a web request
  testStatus = "sending test SMS... reload this page in ~10 s";
  web.sendHeader("Location", "/sms");
  web.send(303);
}

// ================= main =================
void printFrame(int id, const PyroFrame& f) {
  Serial.printf("[RX] node %u #%u | %s%s | S_node %u -> event score S %u | cues %s\n", id, f.seq,
                LEVEL_NAMES[min(f.level, (uint8_t)3)], (f.flags & FLAG_CALIBRATING) ? " (calibrating)" : "",
                f.sNode, nodes[id].S, cueText(f.cues).c_str());
  if (f.flags & FLAG_DHT_OK) Serial.printf("     T=%.1fC RH=%u%% VPD=%.1fkPa %s| ", f.temp_x10 / 10.0, f.rh, f.vpd_x10 / 10.0,
                                           (f.flags & FLAG_BME_OK) ? (String("P=") + String(f.press_x10 / 10.0, 0) + "hPa ").c_str() : "(DHT11) ");
  else Serial.print("     T/RH: no data | ");
  for (int i = 0; i < 4; i++) Serial.printf("%s %+.1f%% ", MQ_NAMES[i], f.mqDev_x10[i] / 10.0);
  Serial.printf("| cam p=%u%% | RSSI %.0f dBm\n", f.camProb, nodes[id].rssi);
}

// ---- frame handling, shared by LoRa and the Wi-Fi (UDP) link ----
// checks a received packet; fills f and the 5-byte ACK; returns false if the packet is not a valid frame
bool checkFrame(const uint8_t* buf, size_t len, PyroFrame& f, uint8_t* ack, const char* via) {
  if (len != sizeof(PyroFrame) || buf[0] != PYRO_MAGIC) { Serial.printf("[RX/%s] unknown packet (%u bytes)\n", via, len); return false; }
  memcpy(&f, buf, sizeof(f));
  if (crc16(buf, sizeof(f) - 2) != f.crc) { Serial.printf("[RX/%s] CRC error, dropped\n", via); return false; }
  if (f.nodeId < 1 || f.nodeId > 8) return false;
  uint8_t cmd = 0;
  if (camWakePending[f.nodeId]) { cmd |= ACK_CMD_CAM_WAKE; camWakePending[f.nodeId] = false;
                                  Serial.printf("[CAM] wake command sent to node %u\n", f.nodeId); }
  if (recalPending[f.nodeId]) { cmd |= ACK_CMD_RECAL; recalPending[f.nodeId] = false;
                                Serial.printf("[CAL] recalibration command sent to node %u\n", f.nodeId); }
  ack[0] = PYRO_ACK; ack[1] = f.nodeId; ack[2] = f.seq & 0xFF; ack[3] = f.seq >> 8; ack[4] = cmd;
  return true;
}

void handleFrame(const PyroFrame& f, float rssi, float snr, const char* via) {
  NodeState& n = nodes[f.nodeId];
  if ((long)f.seq == n.lastSeq) { n.dup++; return; }
  if (n.lastSeq >= 0 && (long)f.seq > n.lastSeq + 1) n.lost += f.seq - n.lastSeq - 1;
  n.lastSeq = f.seq;
  n.received++;
  n.f = f; n.seen = true; n.ms = millis(); n.rssi = rssi; n.snr = snr;
  n.S = eventScore(f.nodeId);
  Serial.printf("[%s] ", via);
  printFrame(f.nodeId, f);
  mqttPublish("pyronet/node/" + String(f.nodeId) + "/frame", frameJson(f.nodeId, via));

  if (f.level >= 3 && n.lastLevel < 3) {
    Serial.println("#########################################");
    Serial.printf ("#####  FIRE DETECTED at node %u !     #####\n", f.nodeId);
    Serial.println("#########################################");
    Spread sp = computeSpread();
    mqttPublish("pyronet/node/" + String(f.nodeId) + "/alert",
                "{\"node\":" + String(f.nodeId) + ",\"level\":\"FIRE\",\"S\":" + n.S + ",\"toward\":\"" + compass(sp.towardDeg) +
                "\",\"d30\":" + (int)sp.d30 + ",\"d60\":" + (int)sp.d60 + ",\"means\":\"" + sp.means + "\"}", true);
    if (loraOk) listen();
    fireAlert(f.nodeId);
  }
  if (f.level < 3 && n.lastLevel >= 3) {
    digitalWrite(BUZZER_PIN, LOW); buzzerOn = false;
    Serial.println("[ALERT] fire cleared");
    mqttPublish("pyronet/node/" + String(f.nodeId) + "/alert", "{\"node\":" + String(f.nodeId) + ",\"level\":\"cleared\"}", true);
  }
  n.lastLevel = f.level;
}

void setup() {
  Serial.begin(115200);
  delay(1000);
  Serial.println("\n=== PyroNet CENTRAL NODE ===");
  pinMode(BUZZER_PIN, OUTPUT);
  digitalWrite(BUZZER_PIN, LOW);
  pubQ = xQueueCreate(10, sizeof(MqMsg));
  cmdQ = xQueueCreate(6, sizeof(CmdMsg));

  // 1) local network first: works even before LoRa / SIM800L are wired
  loadNet();
  WiFi.mode(strlen(upSsid) ? WIFI_AP_STA : WIFI_AP);
  WiFi.softAP(NET_SSID, NET_PASS, 6, 0, 8);
  WiFi.setSleep(false);
  if (strlen(upSsid)) { WiFi.begin(upSsid, upPass); Serial.printf("[NET] joining uplink \"%s\"...\n", upSsid); }
  MDNS.begin("pyronet-hub");
  web.on("/", handleRoot);
  web.on("/set", handleSet);
  web.on("/cam", handleCam);
  web.on("/camwake", HTTP_POST, handleCamWake);
  web.on("/net", HTTP_GET, handleNet);
  web.on("/net/save", HTTP_POST, handleNetSave);
  web.on("/sms", HTTP_GET, handleSms);
  web.on("/sms/save", HTTP_POST, handleSmsSave);
  web.on("/sms/test", HTTP_POST, handleSmsTest);
  web.begin();
  udp.begin(HUB_UDP_PORT);
  Serial.printf("[NET] Wi-Fi \"%s\" created. Phone: join it, open http://%s/\n", NET_SSID, WiFi.softAPIP().toString().c_str());
  Serial.printf("[NET] field nodes over Wi-Fi: UDP port %d | field camera expected at http://192.168.4.200/\n", HUB_UDP_PORT);
  Serial.printf("[MQTT] broker: %s\n", strlen(mqttHost) ? mqttHost : "auto-discovery (a PC on PyroNet-NET with port 1883 open)");
  xTaskCreatePinnedToCore(mqttTask, "mqtt", 8192, nullptr, 1, nullptr, 0);

  // 2) LoRa (the node keeps running without it: field nodes then use the Wi-Fi link)
  ConfigLoRa_t cfg;
  cfg.frequency       = RADIOLIB_UNIT_MEGA(LORA_FREQ_MHZ);
  cfg.bandwidth       = RADIOLIB_UNIT_KILO(LORA_BW_KHZ);
  cfg.spreadingFactor = LORA_SF;
  cfg.codingRate      = LORA_CR;
  cfg.syncWord        = LORA_SYNC;
  cfg.power           = LORA_POWER;
  int st = radio.begin(cfg);
  if (st == RADIOLIB_ERR_NONE) {
    loraOk = true;
    radio.setIrqAction(onRx);
    listen();
    Serial.println("[LORA] listening...");
  } else {
    Serial.printf("[LORA] not available (code %d) -> Wi-Fi link, network and camera still work; check LoRa wiring\n", st);
  }

  // 3) SIM800L + alert numbers
  loadNumbers();
  initSim();
  Serial.println("[SMS] USB commands: 't' = test SMS to every number, 's' = SIM status");
}

void serviceNetwork() {
  static bool upWas = false, mqttWas = false;
  bool up = WiFi.status() == WL_CONNECTED;
  if (strlen(upSsid) && up != upWas) {
    upWas = up;
    if (up) {
      naptOn = WiFi.AP.enableNAPT(true);
      Serial.printf("[NET] uplink joined, IP %s, NAT %s\n", WiFi.localIP().toString().c_str(), naptOn ? "on" : "FAILED");
    } else Serial.println("[NET] uplink lost (retrying)");
  }
  if (mqttUp != mqttWas) {
    mqttWas = mqttUp;
    if (mqttUp) Serial.printf("[MQTT] connected to %s -> dashboard http://%s:1880/dashboard\n", brokerIp, brokerIp);
    else        Serial.println("[MQTT] disconnected");
  }
  CmdMsg c;
  while (xQueueReceive(cmdQ, &c, 0) == pdTRUE) handleCommand(c);
  if (mqttUp && (lastStatusMs == 0 || millis() - lastStatusMs > 10000)) { lastStatusMs = millis(); publishStatus(); }

  // field frames over the local Wi-Fi
  int sz = udp.parsePacket();
  if (sz > 0) {
    uint8_t buf[64]; PyroFrame f; uint8_t ack[ACK_LEN];
    int len = udp.read(buf, sizeof(buf));
    if (len > 0 && checkFrame(buf, len, f, ack, "WIFI")) {
      udp.beginPacket(udp.remoteIP(), udp.remotePort());
      udp.write(ack, sizeof(ack));
      udp.endPacket();
      handleFrame(f, 0, 0, "WIFI");
    }
  }
}

void loop() {
  web.handleClient();
  checkCameras();
  serviceNetwork();
  if (Serial.available()) {
    char c = Serial.read();
    if (c == 't') testRequested = true;
    if (c == 's') { simRefresh(); Serial.printf("[SIM] %s\n", simSummary().c_str()); }
  }
  if (testRequested && !rxFlag && !simBusy) { testRequested = false; sendTestSms(); }
  if (!rxFlag && millis() - simCheckedMs > 60000) simRefresh();   // SIM status every 60 s, never during a frame
  if (!loraOk || !rxFlag) return;
  rxFlag = false;

  uint8_t buf[64];
  size_t len = radio.getPacketLength();
  if (len > sizeof(buf)) len = sizeof(buf);
  int st = radio.readData(buf, len);
  float rssi = radio.getRSSI(), snr = radio.getSNR();
  if (st != RADIOLIB_ERR_NONE) { Serial.printf("[RX] read error %d\n", st); listen(); return; }
  PyroFrame f; uint8_t ack[ACK_LEN];
  if (!checkFrame(buf, len, f, ack, "LORA")) { listen(); return; }
  radio.transmit(ack, sizeof(ack));                  // ACK first (field node waits 1.5 s)
  listen();
  handleFrame(f, rssi, snr, "LORA");
  listen();
}
