/*
  PyroNet - ESP32-CAM firmware (the camera of the field node)
  Board: "AI Thinker ESP32-CAM" (upload with the MB board, UNPLUG U0R/U0T wires during upload)
  Libraries: PubSubClient (Nick O'Leary)

  The camera SLEEPS by default (sensor powered down, Wi-Fi off) and works only when the field node
  wakes it: fire suspected (level SUSPECTED or FIRE), or an operator asked to see it (5 min).

  1) UART link with the field ESP32 (115200 baud on U0R/U0T):
       "PING\n"  -> "CAM,PONG,<id>,<ip | asleep | offline>\n"
       "WAKE\n"  -> "CAM,AWAKE,<id>,<OK | CAMERA_FAIL>\n"   sensor on + Wi-Fi + MQTT images
       "SLEEP\n" -> "CAM,ASLEEP,<id>\n"                     sensor off + Wi-Fi off
       "LEARN\n" -> "CAM,LEARNED,<id>\n"                    new background for the plume analysis
       "SNAP\n"  -> "CAM,SNAP,<id>,<bytes>,<w>x<h>,<verdict>,<prob>,<bearing>\n"
                    verdict = SMOKE or NONE from the PLUME-GROWTH analysis (report §3.5.3):
                    3 frames ~0.8 s apart are compared with a learned background; smoke is a
                    changed area that GROWS over the 3 frames, without a global light change.
       "IMG\n"   -> "CAM,IMG,<id>,<len>\n" + <len> raw JPEG bytes
     SNAP / IMG / LEARN power the sensor on by themselves if needed (Wi-Fi stays as it is).
  2) While awake, over Wi-Fi "PyroNet-NET" (created by the central node, no internet):
       - fixed address http://192.168.4.200 ; announces itself to the central node every 30 s
         (http://192.168.4.1/cam?id=FIELD); the answer gives the MQTT broker address
       - MQTT: pyronet/cam/FIELD/status (retained JSON), pyronet/cam/FIELD/jpg (JPEG every 2 s)
         -> Node-RED dashboard + fire classifier (CNN) on the PC
       - http://<ip>/  live view page, /jpg or /capture snapshot, :81/stream MJPEG (5 min max)
  The UART link never prints anything on its own except at boot, so the node's image
  transfers are never mixed with Wi-Fi messages (the Wi-Fi task never prints).
*/

#include "esp_camera.h"
#include <WiFi.h>
#include <HTTPClient.h>
#include <PubSubClient.h>
#include "esp_http_server.h"
#include "img_converters.h"

// ======== per-camera settings ========
#define CAM_ID      "FIELD"          // the camera of the field node
#define CAM_IP_LAST 200              // fixed address 192.168.4.200

// ======== shared local network ========
const char* WIFI_SSID = "PyroNet-NET";
const char* WIFI_PASS = "pyronet123";
const IPAddress HUB_IP(192, 168, 4, 1);     // central node = gateway of PyroNet-NET
const IPAddress MY_IP(192, 168, 4, CAM_IP_LAST);
const IPAddress NET_MASK(255, 255, 255, 0);
const uint32_t ANNOUNCE_MS  = 30000;        // tell the central node "I am here" every 30 s
const uint32_t RECONNECT_MS = 10000;        // restart the connection after 10 s without Wi-Fi
const uint32_t MQTT_JPG_MS  = 2000;         // one JPEG on MQTT every 2 s while awake
const uint16_t MQTT_PORT    = 1883;

const uint32_t STREAM_MAX_MS   = 5UL * 60 * 1000;   // live view auto-stop
const uint32_t STREAM_FRAME_MS = 100;               // ~10 fps max

// ======== AI Thinker pin map ========
#define PWDN_GPIO_NUM     32
#define RESET_GPIO_NUM    -1
#define XCLK_GPIO_NUM      0
#define SIOD_GPIO_NUM     26
#define SIOC_GPIO_NUM     27
#define Y9_GPIO_NUM       35
#define Y8_GPIO_NUM       34
#define Y7_GPIO_NUM       39
#define Y6_GPIO_NUM       36
#define Y5_GPIO_NUM       21
#define Y4_GPIO_NUM       19
#define Y3_GPIO_NUM       18
#define Y2_GPIO_NUM        5
#define VSYNC_GPIO_NUM    25
#define HREF_GPIO_NUM     23
#define PCLK_GPIO_NUM     22

// ======== plume-growth analysis (80x60 grayscale, decoded from the 320x240 JPEG at 1/4 scale) ========
#define AW 80
#define AH 60
#define AN (AW * AH)
const float CAM_HFOV_DEG   = 66.0;   // OV2640 standard lens
const int   DIFF_LEVEL     = 22;     // grey-level change that counts as "changed"
const float MIN_AREA_FRAC  = 0.02;   // plume must cover >= 2 % of the image
const float GROWTH_MIN     = 1.15;   // area must grow >= 15 % from frame 1 to frame 3
const int   GLOBAL_SHIFT_MAX = 25;   // mean brightness change above this = lighting, not smoke
uint8_t* rgbBuf = nullptr;
uint8_t  bg[AN];
bool     bgReady = false;

// ======== state ========
volatile bool awake = false;                 // Wi-Fi + MQTT wanted (set by WAKE / SLEEP)
volatile bool camReady = false;              // sensor initialised
bool cameraFail = false;
volatile bool netUp = false;                 // joined PyroNet-NET
char myIp[16] = "asleep";                    // answered to PING (written only by the Wi-Fi task)
char broker[16] = "";                        // MQTT broker address given by the central node
SemaphoreHandle_t camLock;
httpd_handle_t webServer = NULL, streamServer = NULL;
WiFiClient mqttNet;
PubSubClient mqtt(mqttNet);

// ---------- camera power ----------
bool initCamera() {
  camera_config_t c = {};
  c.ledc_channel = LEDC_CHANNEL_0;
  c.ledc_timer   = LEDC_TIMER_0;
  c.pin_d0 = Y2_GPIO_NUM;  c.pin_d1 = Y3_GPIO_NUM;  c.pin_d2 = Y4_GPIO_NUM;  c.pin_d3 = Y5_GPIO_NUM;
  c.pin_d4 = Y6_GPIO_NUM;  c.pin_d5 = Y7_GPIO_NUM;  c.pin_d6 = Y8_GPIO_NUM;  c.pin_d7 = Y9_GPIO_NUM;
  c.pin_xclk = XCLK_GPIO_NUM;  c.pin_pclk = PCLK_GPIO_NUM;
  c.pin_vsync = VSYNC_GPIO_NUM; c.pin_href = HREF_GPIO_NUM;
  c.pin_sccb_sda = SIOD_GPIO_NUM; c.pin_sccb_scl = SIOC_GPIO_NUM;
  c.pin_pwdn = PWDN_GPIO_NUM;   c.pin_reset = RESET_GPIO_NUM;
  c.xclk_freq_hz = 20000000;
  c.pixel_format = PIXFORMAT_JPEG;
  c.frame_size   = FRAMESIZE_QVGA;      // 320x240 colour: good live view, ~6-12 kB per image
  c.jpeg_quality = 12;
  c.fb_count     = 2;                   // two buffers: live view + node requests
  c.fb_location  = CAMERA_FB_IN_PSRAM;
  c.grab_mode    = CAMERA_GRAB_LATEST;
  return esp_camera_init(&c) == ESP_OK;
}

bool cameraOn() {
  xSemaphoreTake(camLock, portMAX_DELAY);
  if (!camReady) {
    camReady = initCamera();
    cameraFail = !camReady;
    if (camReady) delay(300);                  // let exposure settle
  }
  bool ok = camReady;
  xSemaphoreGive(camLock);
  return ok;
}

void cameraOff() {
  xSemaphoreTake(camLock, portMAX_DELAY);
  if (camReady) { esp_camera_deinit(); camReady = false; }
  pinMode(PWDN_GPIO_NUM, OUTPUT);
  digitalWrite(PWDN_GPIO_NUM, HIGH);           // sensor power-down
  xSemaphoreGive(camLock);
}

// ---------- camera access shared by UART, web and MQTT ----------
camera_fb_t* grab() {
  xSemaphoreTake(camLock, portMAX_DELAY);
  camera_fb_t* fb = camReady ? esp_camera_fb_get() : nullptr;
  if (!fb) xSemaphoreGive(camLock);
  return fb;
}
void release(camera_fb_t* fb) {
  esp_camera_fb_return(fb);
  xSemaphoreGive(camLock);
}

// ---------- plume-growth analysis ----------
bool toGray(camera_fb_t* fb, uint8_t* gray) {
  if (!rgbBuf) rgbBuf = (uint8_t*)ps_malloc(AN * 2);
  if (!rgbBuf || !jpg2rgb565(fb->buf, fb->len, rgbBuf, JPG_SCALE_4X)) return false;
  for (int i = 0; i < AN; i++) {
    uint16_t p = rgbBuf[2 * i] | (rgbBuf[2 * i + 1] << 8);
    int r = (p >> 11) & 31, g = (p >> 5) & 63, b = p & 31;
    gray[i] = (uint8_t)((r * 8 * 30 + g * 4 * 59 + b * 8 * 11) / 100);
  }
  return true;
}

bool learnBackground() {
  camera_fb_t* fb = grab();
  if (!fb) return false;
  bool ok = toGray(fb, bg);
  release(fb);
  bgReady = ok;
  return ok;
}

// Returns prob 0..1, verdict and bearing; updates the background when no smoke is seen
const char* analysePlume(float& prob, int& bearing, size_t& lastLen) {
  static uint8_t g[3][AN];
  prob = 0; bearing = 0; lastLen = 0;
  for (int k = 0; k < 3; k++) {
    camera_fb_t* fb = grab();
    if (!fb) return "ERROR";
    bool ok = toGray(fb, g[k]);
    lastLen = fb->len;
    release(fb);
    if (!ok) return "ERROR";
    if (k < 2) delay(800);
  }
  if (!bgReady) { memcpy(bg, g[2], AN); bgReady = true; return "LEARNING"; }

  int area[3] = {0, 0, 0};
  long shift[3] = {0, 0, 0};
  long sumX = 0;
  for (int k = 0; k < 3; k++) {
    for (int i = 0; i < AN; i++) {
      int d = (int)g[k][i] - (int)bg[i];
      shift[k] += d;
      if (abs(d) > DIFF_LEVEL) { area[k]++; if (k == 2) sumX += i % AW; }
    }
    shift[k] /= AN;
  }
  bool lightingChange = abs(shift[2]) > GLOBAL_SHIFT_MAX;
  bool bigEnough  = area[2] >= MIN_AREA_FRAC * AN;
  bool growing    = area[2] >= GROWTH_MIN * max(area[0], 10) && area[1] >= area[0];
  bool smoke = bigEnough && growing && !lightingChange;

  float areaScore   = constrain((float)area[2] / (0.15f * AN), 0.0f, 1.0f);
  float growthScore = constrain((float)(area[2] - area[0]) / max(area[0], 20), 0.0f, 1.0f);
  prob = smoke ? constrain(0.5f + 0.25f * areaScore + 0.25f * growthScore, 0.0f, 1.0f)
               : 0.4f * areaScore * growthScore;
  if (area[2] > 0) bearing = (int)lroundf(((float)sumX / area[2] / AW - 0.5f) * CAM_HFOV_DEG);

  if (!smoke) for (int i = 0; i < AN; i++) bg[i] = (uint8_t)((bg[i] * 7 + g[2][i]) / 8);  // slow background update
  return smoke ? "SMOKE" : "NONE";
}

// ---------- Wi-Fi + MQTT (own task: the UART link is never blocked) ----------
void announce() {
  HTTPClient http;
  http.setConnectTimeout(1500);
  http.setTimeout(1500);
  String url = String("http://") + HUB_IP.toString() + "/cam?id=" + CAM_ID + "&ok=" + (cameraFail ? "0" : "1");
  if (!http.begin(url)) return;
  if (http.GET() == 200) {                       // "ok broker=192.168.4.23" (or just "ok")
    String r = http.getString();
    int k = r.indexOf("broker=");
    String b = k >= 0 ? r.substring(k + 7) : String("");
    b.trim();
    if (b != broker) { strlcpy(broker, b.c_str(), sizeof(broker)); mqtt.disconnect(); }
  }
  http.end();
}

void publishStatus(bool isAwake) {
  char js[128];
  snprintf(js, sizeof(js), "{\"id\":\"%s\",\"awake\":%s,\"ip\":\"%s\",\"camera\":\"%s\"}", CAM_ID,
           isAwake ? "true" : "false", myIp, cameraFail ? "fail" : "ok");
  mqtt.publish("pyronet/cam/" CAM_ID "/status", js, true);
}

void publishJpeg() {
  camera_fb_t* fb = grab();
  if (!fb) return;
  if (mqtt.beginPublish("pyronet/cam/" CAM_ID "/jpg", fb->len, false)) {   // streamed: no big MQTT buffer
    mqtt.write(fb->buf, fb->len);
    mqtt.endPublish();
  }
  release(fb);
}

void wifiTask(void*) {
  uint32_t lostSince = 0, lastAnnounce = 0, lastJpg = 0, lastMqttTry = 0;
  bool radioOn = false;
  for (;;) {
    if (!awake) {                                  // sleeping: Wi-Fi off
      if (radioOn) {
        if (mqtt.connected()) { publishStatus(false); mqtt.loop(); delay(50); mqtt.disconnect(); }
        WiFi.disconnect(true);
        WiFi.mode(WIFI_OFF);
        radioOn = false; netUp = false;
        strlcpy(myIp, "asleep", sizeof(myIp));
      }
      vTaskDelay(pdMS_TO_TICKS(200));
      continue;
    }
    if (!radioOn) {                                // just woken: Wi-Fi on
      WiFi.mode(WIFI_STA);
      WiFi.config(MY_IP, HUB_IP, NET_MASK, HUB_IP);
      WiFi.setSleep(false);
      WiFi.begin(WIFI_SSID, WIFI_PASS);
      radioOn = true; lostSince = millis();
      strlcpy(myIp, "offline", sizeof(myIp));
    }
    if (WiFi.status() == WL_CONNECTED) {
      if (!netUp) { netUp = true; strlcpy(myIp, WiFi.localIP().toString().c_str(), sizeof(myIp)); lastAnnounce = 0; }
      if (lastAnnounce == 0 || millis() - lastAnnounce >= ANNOUNCE_MS) { announce(); lastAnnounce = millis(); }
      if (broker[0] && !mqtt.connected() && millis() - lastMqttTry > 5000) {
        lastMqttTry = millis();
        IPAddress b; b.fromString(broker);
        mqtt.setServer(b, MQTT_PORT);
        mqtt.setSocketTimeout(3);
        if (mqtt.connect("pyronet-cam-" CAM_ID, "pyronet/cam/" CAM_ID "/status", 0, true,
                         "{\"id\":\"" CAM_ID "\",\"awake\":false,\"ip\":\"offline\"}"))
          publishStatus(true);
      }
      if (mqtt.connected()) {
        mqtt.loop();
        if (millis() - lastJpg >= MQTT_JPG_MS) { lastJpg = millis(); publishJpeg(); }
      }
    } else {
      if (netUp) { netUp = false; strlcpy(myIp, "offline", sizeof(myIp)); lostSince = millis(); }
      if (millis() - lostSince >= RECONNECT_MS) {   // central node off or restarted: try again
        WiFi.disconnect();
        WiFi.begin(WIFI_SSID, WIFI_PASS);
        lostSince = millis();
      }
    }
    vTaskDelay(pdMS_TO_TICKS(50));
  }
}

// ---------- web pages ----------
static esp_err_t indexHandler(httpd_req_t* req) {
  String html =
    "<!DOCTYPE html><html><head><meta name='viewport' content='width=device-width,initial-scale=1'>"
    "<title>PyroNet camera " CAM_ID "</title><style>"
    "body{font-family:sans-serif;background:#111;color:#eee;text-align:center;margin:0;padding:12px}"
    "img{max-width:100%;border:2px solid #444}a{color:#f80;margin:0 8px}"
    ".n{color:#9f9}.p{color:#aaa;font-size:12px}"
    "</style></head><body><h3>PyroNet - camera <span class='n'>" CAM_ID "</span></h3>"
    "<img id='v'><script>document.getElementById('v').src='http://'+location.hostname+':81/stream'</script>"
    "<p><a href='/jpg' target='_blank'>snapshot</a><a href='/'>restart live view</a>"
    "<a href='http://192.168.4.1/'>Watchtower</a></p>"
    "<p class='p'>This camera: " + String(myIp) + ". It is awake only while a fire is suspected or an "
    "operator asked to see it (5 min). Live view stops after 5 min. Nothing is recorded.</p></body></html>";
  httpd_resp_set_type(req, "text/html");
  return httpd_resp_send(req, html.c_str(), html.length());
}

static esp_err_t jpgHandler(httpd_req_t* req) {
  camera_fb_t* fb = grab();
  if (!fb) { httpd_resp_send_err(req, HTTPD_500_INTERNAL_SERVER_ERROR, "camera asleep"); return ESP_FAIL; }
  httpd_resp_set_type(req, "image/jpeg");
  httpd_resp_set_hdr(req, "Cache-Control", "no-store");
  httpd_resp_set_hdr(req, "Access-Control-Allow-Origin", "*");
  esp_err_t r = httpd_resp_send(req, (const char*)fb->buf, fb->len);
  release(fb);
  return r;
}

static esp_err_t streamHandler(httpd_req_t* req) {
  httpd_resp_set_type(req, "multipart/x-mixed-replace;boundary=frame");
  httpd_resp_set_hdr(req, "Access-Control-Allow-Origin", "*");
  char part[96];
  uint32_t t0 = millis();
  esp_err_t r = ESP_OK;
  while (r == ESP_OK && millis() - t0 < STREAM_MAX_MS) {
    camera_fb_t* fb = grab();
    if (!fb) break;                                // camera went to sleep
    int n = snprintf(part, sizeof(part),
                     "\r\n--frame\r\nContent-Type: image/jpeg\r\nContent-Length: %u\r\n\r\n", fb->len);
    r = httpd_resp_send_chunk(req, part, n);
    if (r == ESP_OK) r = httpd_resp_send_chunk(req, (const char*)fb->buf, fb->len);
    release(fb);
    vTaskDelay(pdMS_TO_TICKS(STREAM_FRAME_MS));
  }
  return ESP_OK;
}

void startWebServers() {
  httpd_config_t cfg = HTTPD_DEFAULT_CONFIG();
  cfg.server_port = 80;
  httpd_uri_t idx = {"/", HTTP_GET, indexHandler, NULL};
  httpd_uri_t jpg = {"/jpg", HTTP_GET, jpgHandler, NULL};
  httpd_uri_t cap = {"/capture", HTTP_GET, jpgHandler, NULL};   // same as /jpg: used by the PC tools
  if (httpd_start(&webServer, &cfg) == ESP_OK) {
    httpd_register_uri_handler(webServer, &idx);
    httpd_register_uri_handler(webServer, &jpg);
    httpd_register_uri_handler(webServer, &cap);
  }
  cfg.server_port = 81;                            // separate server: page and snapshots stay responsive
  cfg.ctrl_port  += 1;
  httpd_uri_t st = {"/stream", HTTP_GET, streamHandler, NULL};
  if (httpd_start(&streamServer, &cfg) == ESP_OK) httpd_register_uri_handler(streamServer, &st);
}

// ---------- setup / UART loop ----------
void setup() {
  Serial.begin(115200);
  delay(500);
  camLock = xSemaphoreCreateMutex();
  cameraOff();                                     // asleep until the field node says WAKE
  WiFi.mode(WIFI_OFF);
  Network.begin();                                 // TCP/IP stack up (radio stays off): httpd_start() needs it,
  startWebServers();                               // otherwise core 3.x asserts in lwIP and reboots in a loop
  xTaskCreatePinnedToCore(wifiTask, "wifi", 8192, NULL, 1, NULL, 0);
  Serial.printf("CAM,BOOT,%s,ASLEEP\n", CAM_ID);
}

void loop() {
  if (!Serial.available()) { delay(2); return; }
  String cmd = Serial.readStringUntil('\n');
  cmd.trim();

  if (cmd == "PING") {
    Serial.printf("CAM,PONG,%s,%s\n", CAM_ID, myIp);

  } else if (cmd == "WAKE") {
    bool ok = cameraOn();
    awake = true;                                  // the Wi-Fi task joins PyroNet-NET and starts MQTT
    Serial.printf("CAM,AWAKE,%s,%s\n", CAM_ID, ok ? "OK" : "CAMERA_FAIL");

  } else if (cmd == "SLEEP") {
    awake = false;                                 // the Wi-Fi task switches Wi-Fi off
    cameraOff();
    Serial.printf("CAM,ASLEEP,%s\n", CAM_ID);

  } else if (cmd == "LEARN") {
    bool wasOn = camReady;
    bool ok = cameraOn() && learnBackground();
    if (!wasOn && !awake) cameraOff();
    Serial.printf("CAM,LEARNED,%s,%s\n", CAM_ID, ok ? "OK" : "FAIL");

  } else if (cmd == "SNAP" || cmd == "IMG") {
    if (!cameraOn()) { Serial.printf("CAM,ERR,%s,NO_CAMERA\n", CAM_ID); return; }
    camera_fb_t* fb = grab();                      // first frame can be stale: drop it
    if (fb) release(fb);
    fb = grab();
    if (!fb) { Serial.printf("CAM,ERR,%s,CAPTURE_FAIL\n", CAM_ID); return; }

    if (cmd == "SNAP") {
      uint16_t w = fb->width, h = fb->height;
      release(fb);                                 // analysis grabs its own 3 frames
      float prob; int bearing; size_t len;
      const char* verdict = analysePlume(prob, bearing, len);
      Serial.printf("CAM,SNAP,%s,%u,%ux%u,%s,%.2f,%d\n", CAM_ID, len, w, h, verdict, prob, bearing);
      return;
    }
    Serial.printf("CAM,IMG,%s,%u\n", CAM_ID, fb->len);
    Serial.write(fb->buf, fb->len);
    Serial.flush();
    release(fb);
  }
}
