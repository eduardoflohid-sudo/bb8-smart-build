// BB-8 AI head firmware v2: Seeed XIAO ESP32S3 Sense
// Camera (eye) + always-on PDM microphone (ears) + MAX98357A speaker (voice)
// + optional WS2812 mood LED behind the small eye.
//
// Board: XIAO_ESP32S3, esp32 core 3.x, Tools > PSRAM: "OPI PSRAM"
//
// v2: the mic and speaker run in background tasks, so the camera keeps
// answering while BB-8 listens or talks. Follow-me needs that.
//
// Endpoints (all return quickly):
//   GET  /capture?size=vga|qvga  -> JPEG (qvga = fast, for follow-me)
//   GET  /audio?ms=3000          -> WAV of the LAST ms of sound (16 kHz mono)
//   POST /play  (file=WAV)       -> queue a 16 kHz mono 16-bit WAV (409 if busy)
//   GET  /beep?type=happy        -> happy | sad | alert | thinking | curious | sleepy
//   GET  /led?r=0&g=80&b=255     -> mood LED colour (if fitted)
//   GET  /status                 -> JSON health info

#include <WiFi.h>
#include <WebServer.h>
#include "esp_camera.h"
#include "ESP_I2S.h"

// ---------- EDIT THESE ----------
const char* WIFI_SSID = "YOUR_WIFI_NAME";
const char* WIFI_PASS = "YOUR_WIFI_PASSWORD";
#define MOOD_LED_PIN 1      // D0 to the WS2812's DIN. Set to -1 if you didn't fit one.
#define MIC_GAIN 4          // raise if Whisper misses quiet speech, lower if it clips
// --------------------------------

#define SPK_BCLK 2   // D1
#define SPK_LRC  3   // D2
#define SPK_DIN  4   // D3
#define MIC_CLK  42  // built-in PDM mic on the Sense board
#define MIC_DATA 41

#define SAMPLE_RATE 16000
#define RING_SECONDS 6

WebServer server(80);
I2SClass mic;
I2SClass spk;

// ---------- Camera ----------
framesize_t curSize = FRAMESIZE_VGA;

bool initCamera() {
  camera_config_t c = {};
  c.ledc_channel = LEDC_CHANNEL_0;
  c.ledc_timer = LEDC_TIMER_0;
  c.pin_d0 = 15; c.pin_d1 = 17; c.pin_d2 = 18; c.pin_d3 = 16;
  c.pin_d4 = 14; c.pin_d5 = 12; c.pin_d6 = 11; c.pin_d7 = 48;
  c.pin_xclk = 10; c.pin_pclk = 13; c.pin_vsync = 38; c.pin_href = 47;
  c.pin_sccb_sda = 40; c.pin_sccb_scl = 39;
  c.pin_pwdn = -1; c.pin_reset = -1;
  c.xclk_freq_hz = 20000000;
  c.pixel_format = PIXFORMAT_JPEG;
  c.frame_size = curSize;
  c.jpeg_quality = 12;
  c.fb_count = 2;
  c.fb_location = CAMERA_FB_IN_PSRAM;
  c.grab_mode = CAMERA_GRAB_LATEST;
  return esp_camera_init(&c) == ESP_OK;
}

// ---------- Always-on microphone (ring buffer of the last few seconds) ----------
static int16_t* ring = nullptr;
static const size_t RING_N = SAMPLE_RATE * RING_SECONDS;
static volatile size_t ringPos = 0;               // total samples ever written
portMUX_TYPE ringMux = portMUX_INITIALIZER_UNLOCKED;

void micTask(void*) {
  static int16_t buf[512];
  for (;;) {
    size_t n = mic.readBytes((char*)buf, sizeof(buf)) / 2;
    size_t p = ringPos;
    for (size_t i = 0; i < n; i++) {
      int32_t v = (int32_t)buf[i] * MIC_GAIN;
      if (v > 32767) v = 32767; else if (v < -32768) v = -32768;
      ring[(p + i) % RING_N] = (int16_t)v;
    }
    portENTER_CRITICAL(&ringMux); ringPos = p + n; portEXIT_CRITICAL(&ringMux);
  }
}

void wavHeader(uint8_t* h, uint32_t dataBytes) {
  uint32_t v; uint16_t s;
  memcpy(h, "RIFF", 4); v = 36 + dataBytes; memcpy(h + 4, &v, 4);
  memcpy(h + 8, "WAVEfmt ", 8); v = 16; memcpy(h + 16, &v, 4);
  s = 1; memcpy(h + 20, &s, 2);                    // PCM
  s = 1; memcpy(h + 22, &s, 2);                    // mono
  v = SAMPLE_RATE; memcpy(h + 24, &v, 4);
  v = SAMPLE_RATE * 2; memcpy(h + 28, &v, 4);
  s = 2; memcpy(h + 32, &s, 2);
  s = 16; memcpy(h + 34, &s, 2);
  memcpy(h + 36, "data", 4); memcpy(h + 40, &dataBytes, 4);
}

// ---------- Speaker (background task with a queue) ----------
struct SpkJob { uint8_t kind; char name[12]; };     // kind 0 = beep, 1 = wav
QueueHandle_t spkQ;
static uint8_t* playBuf = nullptr;
static size_t playLen = 0;
static const size_t PLAY_MAX = 1500 * 1024;         // ~45 s of 16 kHz audio
static volatile bool wavBusy = false;
static volatile bool speaking = false;
static bool uploadRejected = false;

void tone16(float f0, float f1, int ms, float vol = 0.35f) {
  const int n = SAMPLE_RATE * ms / 1000;
  static int16_t buf[256];
  float phase = 0;
  int i = 0;
  while (i < n) {
    int chunk = min(256, n - i);
    for (int k = 0; k < chunk; k++, i++) {
      float t = (float)i / n;
      phase += 2.0f * PI * (f0 + (f1 - f0) * t) / SAMPLE_RATE;
      float env = min(1.0f, min(t * 20.0f, (1.0f - t) * 20.0f));
      buf[k] = (int16_t)(sinf(phase) * 32767 * vol * env);
    }
    spk.write((uint8_t*)buf, chunk * sizeof(int16_t));
  }
}
void silence(int ms) { tone16(0, 0, ms, 0); }

void beep(const char* type) {
  if (!strcmp(type, "happy")) {
    tone16(900, 1800, 90); silence(40); tone16(1400, 2400, 70); silence(30); tone16(2000, 2600, 120);
  } else if (!strcmp(type, "sad")) {
    tone16(1200, 500, 350); silence(60); tone16(700, 350, 300);
  } else if (!strcmp(type, "alert")) {
    for (int i = 0; i < 3; i++) { tone16(2200, 2200, 70); silence(50); }
  } else if (!strcmp(type, "curious")) {
    tone16(600, 1500, 260); silence(70); tone16(1700, 2300, 90);
  } else if (!strcmp(type, "sleepy")) {
    tone16(900, 400, 600, 0.25f); silence(150); tone16(600, 250, 800, 0.18f);
  } else { // thinking
    for (int i = 0; i < 4; i++) { tone16(1000 + random(1200), 900 + random(1500), 60); silence(35); }
  }
}

void spkTask(void*) {
  SpkJob j;
  for (;;) {
    if (xQueueReceive(spkQ, &j, portMAX_DELAY) == pdTRUE) {
      speaking = true;
      if (j.kind == 1) { spk.playWAV(playBuf, playLen); wavBusy = false; }
      else beep(j.name);
      speaking = false;
    }
  }
}

// ---------- HTTP handlers ----------
void handleCapture() {
  framesize_t want = server.arg("size") == "qvga" ? FRAMESIZE_QVGA : FRAMESIZE_VGA;
  if (want != curSize) {
    sensor_t* s = esp_camera_sensor_get();
    s->set_framesize(s, want);
    curSize = want;
    delay(60);
    camera_fb_t* f = esp_camera_fb_get(); if (f) esp_camera_fb_return(f);
  }
  camera_fb_t* fb;
  if (want == FRAMESIZE_VGA) {                       // still photo: drop a possibly stale frame
    fb = esp_camera_fb_get(); if (fb) esp_camera_fb_return(fb);
  }
  fb = esp_camera_fb_get();
  if (!fb) { server.send(500, "text/plain", "camera error"); return; }
  server.send_P(200, "image/jpeg", (const char*)fb->buf, fb->len);
  esp_camera_fb_return(fb);
}

void handleAudio() {
  int ms = server.hasArg("ms") ? server.arg("ms").toInt() : 3000;
  ms = constrain(ms, 200, RING_SECONDS * 1000 - 200);
  size_t n = (size_t)ms * SAMPLE_RATE / 1000;
  size_t end;
  portENTER_CRITICAL(&ringMux); end = ringPos; portEXIT_CRITICAL(&ringMux);
  if (end < n) n = end;
  uint8_t* out = (uint8_t*)ps_malloc(44 + n * 2);
  if (!out) { server.send(500, "text/plain", "no memory"); return; }
  wavHeader(out, n * 2);
  int16_t* samples = (int16_t*)(out + 44);
  size_t start = end - n;
  for (size_t i = 0; i < n; i++) samples[i] = ring[(start + i) % RING_N];
  server.setContentLength(44 + n * 2);
  server.send(200, "audio/wav", "");
  server.sendContent((const char*)out, 44 + n * 2);
  free(out);
}

void handlePlayUpload() {
  HTTPUpload& up = server.upload();
  if (up.status == UPLOAD_FILE_START) {
    uploadRejected = wavBusy;
    if (!uploadRejected) playLen = 0;
  } else if (up.status == UPLOAD_FILE_WRITE && !uploadRejected) {
    size_t n = min(up.currentSize, PLAY_MAX - playLen);
    memcpy(playBuf + playLen, up.buf, n);
    playLen += n;
  }
}
void handlePlayDone() {
  if (uploadRejected) { server.send(409, "text/plain", "busy"); return; }
  if (playLen < 44) { server.send(400, "text/plain", "no wav"); return; }
  wavBusy = true;
  SpkJob j = {1, ""};
  xQueueSend(spkQ, &j, 0);
  server.send(200, "text/plain", "queued");
}

void handleBeep() {
  SpkJob j = {0, ""};
  strlcpy(j.name, server.hasArg("type") ? server.arg("type").c_str() : "happy", sizeof(j.name));
  bool ok = xQueueSend(spkQ, &j, 0) == pdTRUE;       // drop it if 4 sounds are already waiting
  server.send(ok ? 200 : 429, "text/plain", ok ? "ok" : "queue full");
}

void handleLed() {
#if MOOD_LED_PIN >= 0
  rgbLedWrite(MOOD_LED_PIN, server.arg("r").toInt(), server.arg("g").toInt(), server.arg("b").toInt());
#endif
  server.send(200, "text/plain", "ok");
}

void handleStatus() {
  char js[160];
  snprintf(js, sizeof(js), "{\"ok\":true,\"speaking\":%s,\"rssi\":%d,\"psram_free\":%u,\"uptime_s\":%lu}",
           speaking ? "true" : "false", WiFi.RSSI(), (unsigned)ESP.getFreePsram(), millis() / 1000);
  server.send(200, "application/json", js);
}

void setup() {
  Serial.begin(115200);
  delay(500);

  ring = (int16_t*)ps_calloc(RING_N, sizeof(int16_t));
  playBuf = (uint8_t*)ps_malloc(PLAY_MAX);
  spkQ = xQueueCreate(4, sizeof(SpkJob));

  // The mic must start FIRST: on the ESP32-S3 only I2S port 0 can do PDM,
  // and whichever I2S starts first takes port 0.
  mic.setPinsPdmRx(MIC_CLK, MIC_DATA);
  if (!mic.begin(I2S_MODE_PDM_RX, SAMPLE_RATE, I2S_DATA_BIT_WIDTH_16BIT, I2S_SLOT_MODE_MONO))
    Serial.println("Mic init failed");

  spk.setPins(SPK_BCLK, SPK_LRC, SPK_DIN);
  if (!spk.begin(I2S_MODE_STD, SAMPLE_RATE, I2S_DATA_BIT_WIDTH_16BIT, I2S_SLOT_MODE_MONO))
    Serial.println("Speaker init failed");

  if (!initCamera()) Serial.println("Camera init failed (check OPI PSRAM + ribbon)");

#if MOOD_LED_PIN >= 0
  rgbLedWrite(MOOD_LED_PIN, 0, 0, 40);
#endif

  xTaskCreatePinnedToCore(micTask, "mic", 4096, nullptr, 5, nullptr, 0);
  xTaskCreatePinnedToCore(spkTask, "spk", 6144, nullptr, 4, nullptr, 0);

  WiFi.mode(WIFI_STA);
  WiFi.setSleep(false);
  WiFi.begin(WIFI_SSID, WIFI_PASS);
  Serial.print("Connecting to Wi-Fi");
  while (WiFi.status() != WL_CONNECTED) { delay(400); Serial.print("."); }
  Serial.printf("\nBB-8 head ready at http://%s\n", WiFi.localIP().toString().c_str());

  server.on("/capture", HTTP_GET, handleCapture);
  server.on("/audio", HTTP_GET, handleAudio);
  server.on("/play", HTTP_POST, handlePlayDone, handlePlayUpload);
  server.on("/beep", HTTP_GET, handleBeep);
  server.on("/led", HTTP_GET, handleLed);
  server.on("/status", HTTP_GET, handleStatus);
  server.begin();

  SpkJob hello = {0, "happy"};
  xQueueSend(spkQ, &hello, 0);
}

void loop() {
  server.handleClient();
  delay(1);
}
