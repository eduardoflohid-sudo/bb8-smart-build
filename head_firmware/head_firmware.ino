// BB-8 AI head firmware: Seeed XIAO ESP32S3 Sense
// Camera (eye) + PDM microphone (ears) + MAX98357A speaker (voice / beeps)
// Board: XIAO_ESP32S3, esp32 core 3.x, Tools > PSRAM: "OPI PSRAM"
//
// Endpoints:
//   GET  /capture            -> JPEG photo
//   GET  /record?sec=3       -> WAV, 16 kHz mono 16-bit
//   POST /play  (file=WAV)   -> plays a 16 kHz mono 16-bit WAV
//   GET  /beep?type=happy    -> happy | sad | alert | thinking

#include <WiFi.h>
#include <WebServer.h>
#include "esp_camera.h"
#include "ESP_I2S.h"

// ---------- EDIT THESE ----------
const char* WIFI_SSID = "YOUR_WIFI_NAME";
const char* WIFI_PASS = "YOUR_WIFI_PASSWORD";
// --------------------------------

// Speaker (MAX98357A) pins
#define SPK_BCLK 2   // D1
#define SPK_LRC  3   // D2
#define SPK_DIN  4   // D3
// Built-in PDM mic on XIAO ESP32S3 Sense
#define MIC_CLK  42
#define MIC_DATA 41

#define SAMPLE_RATE 16000

WebServer server(80);
I2SClass mic;
I2SClass spk;

// ---------- Camera (XIAO ESP32S3 Sense pinout) ----------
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
  c.frame_size = FRAMESIZE_VGA;      // 640x480: plenty for the AI, small to send
  c.jpeg_quality = 12;
  c.fb_count = 2;
  c.fb_location = CAMERA_FB_IN_PSRAM;
  c.grab_mode = CAMERA_GRAB_LATEST;
  return esp_camera_init(&c) == ESP_OK;
}

// ---------- Sound effects ----------
void tone16(float freqStart, float freqEnd, int ms, float vol = 0.35f) {
  const int n = SAMPLE_RATE * ms / 1000;
  static int16_t buf[256];
  float phase = 0;
  int i = 0;
  while (i < n) {
    int chunk = min(256, n - i);
    for (int k = 0; k < chunk; k++, i++) {
      float t = (float)i / n;
      float f = freqStart + (freqEnd - freqStart) * t;   // frequency sweep = "chirp"
      phase += 2.0f * PI * f / SAMPLE_RATE;
      float env = min(1.0f, min(t * 20.0f, (1.0f - t) * 20.0f)); // soft edges, no clicks
      buf[k] = (int16_t)(sinf(phase) * 32767 * vol * env);
    }
    spk.write((uint8_t*)buf, chunk * sizeof(int16_t));
  }
}
void silence(int ms) { tone16(0, 0, ms, 0); }

void beep(const String& type) {
  if (type == "happy") {
    tone16(900, 1800, 90); silence(40); tone16(1400, 2400, 70); silence(30); tone16(2000, 2600, 120);
  } else if (type == "sad") {
    tone16(1200, 500, 350); silence(60); tone16(700, 350, 300);
  } else if (type == "alert") {
    for (int i = 0; i < 3; i++) { tone16(2200, 2200, 70); silence(50); }
  } else { // thinking
    for (int i = 0; i < 4; i++) { tone16(1000 + random(1200), 900 + random(1500), 60); silence(35); }
  }
}

// ---------- HTTP handlers ----------
void handleCapture() {
  camera_fb_t* fb = esp_camera_fb_get();          // discard possibly stale frame
  if (fb) esp_camera_fb_return(fb);
  fb = esp_camera_fb_get();
  if (!fb) { server.send(500, "text/plain", "camera error"); return; }
  server.send_P(200, "image/jpeg", (const char*)fb->buf, fb->len);
  esp_camera_fb_return(fb);
}

void handleRecord() {
  int sec = server.hasArg("sec") ? server.arg("sec").toInt() : 3;
  sec = constrain(sec, 1, 10);
  size_t size = 0;
  uint8_t* wav = mic.recordWAV(sec, &size);
  if (!wav) { server.send(500, "text/plain", "mic error"); return; }
  server.setContentLength(size);
  server.send(200, "audio/wav", "");
  server.sendContent((const char*)wav, size);
  free(wav);
}

// /play receives a multipart upload into PSRAM, then plays it
static uint8_t* playBuf = nullptr;
static size_t playLen = 0;
static const size_t PLAY_MAX = 1500 * 1024;     // ~45 s of 16 kHz audio

void handlePlayUpload() {
  HTTPUpload& up = server.upload();
  if (up.status == UPLOAD_FILE_START) {
    if (!playBuf) playBuf = (uint8_t*)ps_malloc(PLAY_MAX);
    playLen = 0;
  } else if (up.status == UPLOAD_FILE_WRITE && playBuf) {
    size_t n = min(up.currentSize, PLAY_MAX - playLen);
    memcpy(playBuf + playLen, up.buf, n);
    playLen += n;
  }
}
void handlePlayDone() {
  if (!playBuf || playLen < 44) { server.send(400, "text/plain", "no wav"); return; }
  server.send(200, "text/plain", "playing");
  spk.playWAV(playBuf, playLen);
}

void handleBeep() {
  String t = server.hasArg("type") ? server.arg("type") : "happy";
  server.send(200, "text/plain", "beep " + t);
  beep(t);
}

void setup() {
  Serial.begin(115200);
  delay(500);

  spk.setPins(SPK_BCLK, SPK_LRC, SPK_DIN);
  if (!spk.begin(I2S_MODE_STD, SAMPLE_RATE, I2S_DATA_BIT_WIDTH_16BIT, I2S_SLOT_MODE_MONO))
    Serial.println("Speaker init failed");

  mic.setPinsPdmRx(MIC_CLK, MIC_DATA);
  if (!mic.begin(I2S_MODE_PDM_RX, SAMPLE_RATE, I2S_DATA_BIT_WIDTH_16BIT, I2S_SLOT_MODE_MONO))
    Serial.println("Mic init failed");

  if (!initCamera()) Serial.println("Camera init failed (check OPI PSRAM + ribbon)");

  WiFi.mode(WIFI_STA);
  WiFi.setSleep(false);
  WiFi.begin(WIFI_SSID, WIFI_PASS);
  Serial.print("Connecting to Wi-Fi");
  while (WiFi.status() != WL_CONNECTED) { delay(400); Serial.print("."); }
  Serial.printf("\nBB-8 head ready at http://%s\n", WiFi.localIP().toString().c_str());

  server.on("/capture", HTTP_GET, handleCapture);
  server.on("/record", HTTP_GET, handleRecord);
  server.on("/play", HTTP_POST, handlePlayDone, handlePlayUpload);
  server.on("/beep", HTTP_GET, handleBeep);
  server.begin();

  beep("happy");   // "I'm alive!"
}

void loop() {
  server.handleClient();
}
