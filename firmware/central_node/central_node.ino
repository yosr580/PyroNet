/*
  PyroNet - CENTRAL NODE (ESP32 #2)
  - LoRa: receives the 26-byte frames of all field nodes (up to 8), checks CRC, sends ACK
  - Regional danger (report §3.5.1): FWI of the day (entered from the forecast, e.g. EFFIS / INM)
    + VPD x wind from the nodes' own measurements
  - Event score (report §3.7):  S = 0.6 S_node + 25 min(FWI/38, 1) + 15 [corroboration], max 100
    corroboration = camera plume, heat cue, or a second node also reacting
  - Spread (report §3.6.1): ISI from wind + FFMC, head rate of spread per fuel (Canadian FBP form),
    length-to-breadth from wind -> ellipse at +30 / +60 min, direction = downwind
  - Gravity (report §3.6.2): Byram intensity -> means needed
  - Alerts: SMS (SIM800L) + buzzer on FIRE (node level CONFIRMED)
  - Local Wi-Fi "PyroNet-NET" (no internet): http://192.168.4.1 = mini Watchtower
    (status, event score, danger, spread drawing, settings, links to every camera)

  Board "ESP32 Dev Module", USB 115200. Library: RadioLib. pyronet_frame.h in the same folder.
  Wiring: LoRa SCK18 MISO19 MOSI23 NSS5 RST14 DIO0 26 (3V3)
          SIM800L V2.2: TXD->GPIO16, RXD->GPIO17, VDD->3V3, 5V + GND from power bank (+1000 uF)
          Buzzer module (optional): signal->GPIO25
*/

#include <RadioLib.h>
#include <WiFi.h>
#include <WebServer.h>
#include <ESPmDNS.h>
#include "pyronet_frame.h"
#if __has_include("danger_model.h")          // exported by ml/danger_model/pyronet-danger-model.ipynb
  #include "danger_model.h"
  #define HAVE_DANGER_MODEL 1
#else
  #define HAVE_DANGER_MODEL 0
#endif

// ======== settings to edit ========
const char* ALERT_NUMBERS[] = {"+216XXXXXXXX"};     // phone numbers, international format
const int   N_NUMBERS = sizeof(ALERT_NUMBERS) / sizeof(ALERT_NUMBERS[0]);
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

// ======== cameras on the local network ========
struct CamEntry { const char* id; const char* host; IPAddress ip; };
CamEntry cams[] = {{"FIELD", "pyronet-field", IPAddress()}, {"CENTRAL", "pyronet-central", IPAddress()}};
const int NCAMS = sizeof(cams) / sizeof(cams[0]);

volatile bool rxFlag = false;
void IRAM_ATTR onRx() { rxFlag = true; }
bool simOk = false;
bool loraOk = false;
uint32_t lastSmsMs = 0;
String smsStatus = "no SMS sent yet";

void listen() { rxFlag = false; radio.startReceive(); }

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
  bool corr = (f.cues & (CUE_CAM | CUE_HEAT));
  for (int j = 1; j <= 8; j++)                       // a neighbour also reacting
    if (j != id && nodeFresh(j) && nodes[j].f.level >= 1) corr = true;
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

void initSim() {
  sim.begin(9600, SERIAL_8N1, SIM_RX_PIN, SIM_TX_PIN);
  delay(2000);
  for (int i = 0; i < 5 && !simOk; i++) simOk = simCmd("AT", "OK", 1000);
  if (!simOk) { Serial.println("[SIM] no answer -> check TXD/RXD, VDD 3V3, 5V 2A, GND"); return; }
  simCmd("ATE0", "OK", 1000);
  simCmd("AT+CMGF=1", "OK", 2000);
  String r;
  simCmd("AT+CSQ", "+CSQ", 2000, &r);    r.trim(); Serial.printf("[SIM] signal: %s (10-31 good, 99 none)\n", r.c_str());
  simCmd("AT+CREG?", "+CREG", 2000, &r); r.trim(); Serial.printf("[SIM] network: %s (0,1 or 0,5 = registered)\n", r.c_str());
}

bool sendSms(const char* number, const String& text) {
  if (!simOk) return false;
  String cmd = String("AT+CMGS=\"") + number + "\"";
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

void fireAlert(int id) {
  digitalWrite(BUZZER_PIN, HIGH);
  if (lastSmsMs != 0 && millis() - lastSmsMs < 5UL * 60 * 1000) { Serial.println("[SMS] skipped (cooldown)"); return; }
  Spread sp = computeSpread();
  String msg = "PYRONET FIRE ALERT node " + String(id) + ", score " + String(nodes[id].S) + "/100. " +
               "Spreading " + compass(sp.towardDeg) + ", ~" + String((int)sp.d30) + " m in 30 min (" +
               FUEL_NAMES[fuel] + "). Danger " + dangerClass(FWI) + ". Follow civil protection instructions.";
  int ok = 0;
  for (int i = 0; i < N_NUMBERS; i++) {
    bool sent = sendSms(ALERT_NUMBERS[i], msg);
    Serial.printf("[SMS] %s -> %s\n", ALERT_NUMBERS[i], sent ? "SENT" : "FAILED");
    ok += sent;
  }
  lastSmsMs = millis();
  smsStatus = String(ok) + "/" + N_NUMBERS + " fire SMS sent (node " + id + ")";
}

// ================= web (mini Watchtower) =================
String cueText(uint8_t c) {
  String s;
  if (c & CUE_GAS) s += "GAS ";
  if (c & CUE_CO) s += "CO ";
  if (c & CUE_HEAT) s += "HEAT ";
  if (c & CUE_CAM) s += "CAMERA ";
  if (c & CUE_DRIFT) s += "DRIFT ";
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

  h += "<h3>Alerts</h3><p>SMS: " + smsStatus + (simOk ? "" : " (SIM800L not ready)") + "</p>";

  h += "<h3>Cameras (live view)</h3>";
  for (int i = 0; i < NCAMS; i++)
    if (cams[i].ip != IPAddress()) h += "<p><a href='http://" + cams[i].ip.toString() + "/'>Camera " + cams[i].id + "</a></p>";
    else                           h += "<p>Camera " + String(cams[i].id) + ": searching...</p>";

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
  Serial.printf("[SET] FWI %.0f FFMC %.0f wind %.0f km/h from %d deg, fuel %s\n", FWI, FFMC, windKmh, windFromDeg, FUEL_NAMES[fuel]);
  web.sendHeader("Location", "/");
  web.send(303);
}

void findCameras() {
  static uint32_t last = 0;
  if (millis() - last < 20000 || rxFlag) return;
  last = millis();
  for (int i = 0; i < NCAMS; i++) {
    if (rxFlag) return;
    IPAddress ip = MDNS.queryHost(cams[i].host, 300);
    if (ip != IPAddress() && ip != cams[i].ip) {
      cams[i].ip = ip;
      Serial.printf("[NET] camera %s found at http://%s/\n", cams[i].id, ip.toString().c_str());
    }
  }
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

void setup() {
  Serial.begin(115200);
  delay(1000);
  Serial.println("\n=== PyroNet CENTRAL NODE ===");
  pinMode(BUZZER_PIN, OUTPUT);
  digitalWrite(BUZZER_PIN, LOW);

  // 1) local network first: works even before LoRa / SIM800L are wired
  WiFi.mode(WIFI_AP);
  WiFi.softAP(NET_SSID, NET_PASS, 6, 0, 8);
  MDNS.begin("pyronet-hub");
  web.on("/", handleRoot);
  web.on("/set", handleSet);
  web.begin();
  Serial.printf("[NET] Wi-Fi \"%s\" created. Phone: join it, open http://%s/\n", NET_SSID, WiFi.softAPIP().toString().c_str());

  // 2) LoRa (the node keeps running without it, for step-by-step tests)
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
    Serial.printf("[LORA] not available (code %d) -> network and cameras still work; check LoRa wiring\n", st);
  }

  // 3) SIM800L

  initSim();
}

void loop() {
  web.handleClient();
  findCameras();
  if (!loraOk || !rxFlag) return;
  rxFlag = false;

  uint8_t buf[64];
  size_t len = radio.getPacketLength();
  if (len > sizeof(buf)) len = sizeof(buf);
  int st = radio.readData(buf, len);
  float rssi = radio.getRSSI(), snr = radio.getSNR();
  if (st != RADIOLIB_ERR_NONE) { Serial.printf("[RX] read error %d\n", st); listen(); return; }
  if (len != sizeof(PyroFrame) || buf[0] != PYRO_MAGIC) { Serial.printf("[RX] unknown packet (%u bytes)\n", len); listen(); return; }

  PyroFrame f;
  memcpy(&f, buf, sizeof(f));
  if (crc16(buf, sizeof(f) - 2) != f.crc) { Serial.println("[RX] CRC error, dropped"); listen(); return; }
  if (f.nodeId < 1 || f.nodeId > 8) { listen(); return; }

  uint8_t ack[4] = {PYRO_ACK, f.nodeId, (uint8_t)(f.seq & 0xFF), (uint8_t)(f.seq >> 8)};
  radio.transmit(ack, sizeof(ack));                  // ACK first (field node waits 1.5 s)

  NodeState& n = nodes[f.nodeId];
  if ((long)f.seq == n.lastSeq) { n.dup++; listen(); return; }
  if (n.lastSeq >= 0 && (long)f.seq > n.lastSeq + 1) n.lost += f.seq - n.lastSeq - 1;
  n.lastSeq = f.seq;
  n.received++;
  n.f = f; n.seen = true; n.ms = millis(); n.rssi = rssi; n.snr = snr;
  n.S = eventScore(f.nodeId);
  printFrame(f.nodeId, f);

  if (f.level >= 3 && n.lastLevel < 3) {
    Serial.println("#########################################");
    Serial.printf ("#####  FIRE DETECTED at node %u !     #####\n", f.nodeId);
    Serial.println("#########################################");
    listen();
    fireAlert(f.nodeId);
  }
  if (f.level < 3 && n.lastLevel >= 3) { digitalWrite(BUZZER_PIN, LOW); Serial.println("[ALERT] fire cleared"); }
  n.lastLevel = f.level;
  listen();
}
