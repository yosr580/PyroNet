/*
  PyroNet - ESP32-CAM firmware (flash on EACH ESP32-CAM)
  Board: "AI Thinker ESP32-CAM" (upload with the MB board, UNPLUG U0R/U0T wires during upload)

  1) UART link with its ESP32 node (115200 baud on U0R/U0T) - unchanged protocol:
       "PING\n" -> "CAM,PONG,<id>,<ip>\n"
       "SNAP\n" -> "CAM,SNAP,<id>,<bytes>,<w>x<h>,<verdict>,<prob>,<bearing>\n"
                   verdict = SMOKE or NONE from the PLUME-GROWTH analysis (report §3.5.3):
                   3 frames ~0.8 s apart are compared with a learned background; smoke is a
                   changed area that GROWS over the 3 frames, without a global light change
                   (sunset, cloud shadow). Bearing = horizontal position of the plume.
       "IMG\n"  -> "CAM,IMG,<id>,<len>\n" + <len> raw JPEG bytes
  2) LOCAL LIVE VIEW over Wi-Fi (new):
       - joins the local network WIFI_SSID (phone hotspot or router shared by all nodes)
       - "PyroNet-NET" is created by the CENTRAL NODE (no router, no internet needed);
         a phone hotspot or router with the same name/password also works
       - if that network is not found in 15 s, creates its own Wi-Fi "PyroNet-CAM-<id>"
         and keeps looking for PyroNet-NET in the background
       - http://<ip>/          page with live view + links to the other nodes' cameras
         http://<ip>/jpg       single snapshot (also /capture, used by ml/fire_classifier/live_web.py --esp32)
         http://<ip>:81/stream live MJPEG (stops by itself after 5 min, reload to resume)
       - also reachable as http://<HOSTNAME>.local on PCs / iPhones (mDNS)
  The UART link never prints anything on its own except at boot, so the node's image
  transfers are never mixed with Wi-Fi messages.
*/

#include "esp_camera.h"
#include <WiFi.h>
#include <ESPmDNS.h>
#include "esp_http_server.h"
#include "img_converters.h"

// ======== per-camera settings ========
#define CAM_ID    "FIELD"            // "CENTRAL" on the second camera
#define HOSTNAME  "pyronet-field"    // "pyronet-central" on the second camera

// ======== shared local network (same on every camera) ========
const char* WIFI_SSID = "PyroNet-NET";
const char* WIFI_PASS = "pyronet123";
const char* AP_PASS   = "pyronet123";       // fallback own Wi-Fi password (>= 8 chars)

// All cameras of the system (shown as links on every page)
struct CamLink { const char* id; const char* host; };
const CamLink ALL_CAMS[] = {
  {"FIELD",   "pyronet-field"},
  {"CENTRAL", "pyronet-central"},
};

const uint32_t STREAM_MAX_MS = 5UL * 60 * 1000;   // live view auto-stop (privacy / power)
const uint32_t STREAM_FRAME_MS = 100;             // ~10 fps max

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

bool cameraOk = false;
String myIp = "none";
SemaphoreHandle_t camLock;
httpd_handle_t webServer = NULL, streamServer = NULL;

// ---------- camera access shared by UART and Wi-Fi ----------
camera_fb_t* grab() {
  xSemaphoreTake(camLock, portMAX_DELAY);
  camera_fb_t* fb = esp_camera_fb_get();
  if (!fb) xSemaphoreGive(camLock);
  return fb;
}
void release(camera_fb_t* fb) {
  esp_camera_fb_return(fb);
  xSemaphoreGive(camLock);
}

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

// ---------- Wi-Fi ----------
void startWifi() {
  WiFi.mode(WIFI_STA);
  WiFi.setHostname(HOSTNAME);
  WiFi.begin(WIFI_SSID, WIFI_PASS);
  uint32_t t0 = millis();
  while (WiFi.status() != WL_CONNECTED && millis() - t0 < 15000) delay(250);

  if (WiFi.status() == WL_CONNECTED) {
    myIp = WiFi.localIP().toString();
  } else {                                     // shared network not found yet:
    WiFi.mode(WIFI_AP_STA);                    // own access point + keep trying PyroNet-NET
    String apName = String("PyroNet-CAM-") + CAM_ID;
    WiFi.softAP(apName.c_str(), AP_PASS);
    WiFi.begin(WIFI_SSID, WIFI_PASS);
    myIp = WiFi.softAPIP().toString();         // 192.168.4.1 on its own network
  }
  WiFi.setSleep(false);                        // smoother streaming
  MDNS.begin(HOSTNAME);
  MDNS.addService("http", "tcp", 80);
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
    "<img id='v' src='http://" + myIp + ":81/stream'>"
    "<p><a href='/jpg' target='_blank'>snapshot</a><a href='/'>restart live view</a></p>"
    "<p>Other nodes: ";
  for (const CamLink& c : ALL_CAMS) {
    if (String(c.id) == CAM_ID) continue;
    html += "<a href='http://" + String(c.host) + ".local/'>" + c.id + "</a>";
  }
  html += "</p><p class='p'>This camera: " + myIp + " (" HOSTNAME ".local). "
          "Live view stops after 5 min. Cameras face the forest; nothing is recorded.</p>"
          "</body></html>";
  httpd_resp_set_type(req, "text/html");
  return httpd_resp_send(req, html.c_str(), html.length());
}

static esp_err_t jpgHandler(httpd_req_t* req) {
  camera_fb_t* fb = grab();
  if (!fb) { httpd_resp_send_500(req); return ESP_FAIL; }
  httpd_resp_set_type(req, "image/jpeg");
  httpd_resp_set_hdr(req, "Cache-Control", "no-store");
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
    if (!fb) break;
    int n = snprintf(part, sizeof(part),
                     "\r\n--frame\r\nContent-Type: image/jpeg\r\nContent-Length: %u\r\n\r\n", fb->len);
    r = httpd_resp_send_chunk(req, part, n);
    if (r == ESP_OK) r = httpd_resp_send_chunk(req, (const char*)fb->buf, fb->len);
    release(fb);
    vTaskDelay(pdMS_TO_TICKS(STREAM_FRAME_MS));
  }
  return ESP_OK;     // viewer closed the page or 5 min reached
}

void startWebServers() {
  httpd_config_t cfg = HTTPD_DEFAULT_CONFIG();
  cfg.server_port = 80;
  httpd_uri_t idx = {"/", HTTP_GET, indexHandler, NULL};
  httpd_uri_t jpg = {"/jpg", HTTP_GET, jpgHandler, NULL};
  httpd_uri_t cap = {"/capture", HTTP_GET, jpgHandler, NULL};   // same as /jpg: endpoint used by PyroNet Live
  if (httpd_start(&webServer, &cfg) == ESP_OK) {
    httpd_register_uri_handler(webServer, &idx);
    httpd_register_uri_handler(webServer, &jpg);
    httpd_register_uri_handler(webServer, &cap);
  }
  // separate server for the stream, so the page and snapshots stay responsive
  cfg.server_port = 81;
  cfg.ctrl_port  += 1;
  httpd_uri_t st = {"/stream", HTTP_GET, streamHandler, NULL};
  if (httpd_start(&streamServer, &cfg) == ESP_OK) httpd_register_uri_handler(streamServer, &st);
}

// ---------- setup / UART loop ----------
void setup() {
  Serial.begin(115200);
  delay(500);
  camLock = xSemaphoreCreateMutex();
  cameraOk = initCamera();
  startWifi();
  startWebServers();
  Serial.printf("CAM,BOOT,%s,%s,%s\n", CAM_ID, cameraOk ? "OK" : "CAMERA_FAIL", myIp.c_str());
}

void loop() {
  // joined PyroNet-NET later (e.g. central node switched on after the camera)
  if (WiFi.getMode() == WIFI_AP_STA && WiFi.status() == WL_CONNECTED) {
    myIp = WiFi.localIP().toString();
    WiFi.softAPdisconnect(true);
    WiFi.mode(WIFI_STA);
  }
  if (!Serial.available()) { delay(2); return; }
  String cmd = Serial.readStringUntil('\n');
  cmd.trim();

  if (cmd == "PING") {
    Serial.printf("CAM,PONG,%s,%s\n", CAM_ID, myIp.c_str());

  } else if (cmd == "SNAP" || cmd == "IMG") {
    if (!cameraOk) { Serial.printf("CAM,ERR,%s,NO_CAMERA\n", CAM_ID); return; }
    camera_fb_t* fb = grab();                 // first frame can be stale: drop it
    if (fb) release(fb);
    fb = grab();
    if (!fb) { Serial.printf("CAM,ERR,%s,CAPTURE_FAIL\n", CAM_ID); return; }

    if (cmd == "SNAP") {
      uint16_t w = fb->width, h = fb->height;
      release(fb);                               // analysis grabs its own 3 frames
      float prob; int bearing; size_t len;
      const char* verdict = analysePlume(prob, bearing, len);
      Serial.printf("CAM,SNAP,%s,%u,%ux%u,%s,%.2f,%d\n", CAM_ID, len, w, h, verdict, prob, bearing);
      return;
    } else {
      Serial.printf("CAM,IMG,%s,%u\n", CAM_ID, fb->len);
      Serial.write(fb->buf, fb->len);
      Serial.flush();
    }
    release(fb);
  }
}
