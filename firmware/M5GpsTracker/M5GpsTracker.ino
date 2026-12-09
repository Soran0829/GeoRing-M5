#include <M5Unified.h>
#include <WiFi.h>
#include <WebServer.h>
#include <DNSServer.h>
#include <WebSocketsClient.h>
#include <TinyGPSPlus.h>
#include <ArduinoJson.h>
#include <Preferences.h>
#include <math.h>
#include "config.h"

// ============================================================
// Data Structures
// ============================================================
struct RuntimeConfig {
  String wifiSsid;
  String wifiPass;
  String serverHost;
  uint16_t serverPort;
  bool useTls;
  String apiToken;
  String deviceId;
};

struct CircleZone {
  int id;
  String name;
  double lat;
  double lon;
  double radiusM;
  bool enabled;
  bool exitMode; // false="enter", true="exit" (wander/leave alert)
  bool triggered;
};

struct UartProfile {
  int rxPin;
  int txPin;
  uint32_t baud;
  const char* label;
};

struct BufferedPoint {
  double lat;
  double lon;
  uint8_t sats;
  float hdop;
  float speedKmh;
  uint32_t capturedMs;
};

static const UartProfile UART_PROFILES[] = {
  {33, 32, 115200, "G33/32 115k"},    // M5StickC Plus2 Grove + Unit GPS v1.1 (AT6668)
  {33, 32, 9600,   "G33/32 9600"},    // M5StickC Plus2 Grove + Unit GPS (AT6558)
  {32, 33, 115200, "G32/33 115k"},    // Swapped Grove RX/TX 115200
  {32, 33, 9600,   "G32/33 9600"},    // Swapped Grove RX/TX 9600
  {36, 26, 9600,   "H36/26 9600"},    // Top header fallback A
  {26, 0,  9600,   "H26/00 9600"},    // Top header fallback B
};
static const size_t UART_PROFILE_COUNT = sizeof(UART_PROFILES) / sizeof(UART_PROFILES[0]);

static const int MAX_ZONES = 16;
static const int MAX_OFFLINE_BUFFER = 60;
static const double EARTH_RADIUS_M = 6371000.0;
static const uint8_t DISPLAY_BRIGHTNESS_ON = 180;

// ============================================================
// Globals
// ============================================================
HardwareSerial GPSSerial(2);
TinyGPSPlus gps;
WebSocketsClient webSocket;
Preferences prefs;
M5Canvas canvas(&M5.Display);
WebServer portalServer(80);
DNSServer dnsServer;

RuntimeConfig rcfg;
bool setupPortalMode = false;

CircleZone zones[MAX_ZONES];
int zoneCount = 0;
double hysteresisM = 3.0;

BufferedPoint offlineBuffer[MAX_OFFLINE_BUFFER];
int offlineHead = 0;
int offlineCount = 0;
uint32_t lastOfflineCaptureMs = 0;
bool pendingBatchFlush = false;

bool wsConnected = false;
bool inZone = false;
bool triggeredExitMode = false;
bool buzzerMuted = false;
String nearestZoneName = "";
double nearestDistanceM = -1.0;

// IMU Fall/Impact SOS & Power-Save state
bool imuReady = false;
bool sosActive = false;
float sosPeakG = 0.0f;
bool impactPending = false;
uint32_t impactAtMs = 0;
uint32_t stillStartMs = 0;
float pendingPeakG = 0.0f;
uint32_t lastImuPollMs = 0;
uint32_t lastMotionMs = 0;
bool powerSaveMode = false;
uint32_t lastActivityMs = 0;
bool screenAsleep = false;

// GPS UART auto-detection state
size_t currentProfileIdx = 0;
bool uartLocked = false;
uint32_t lastProfileSwitchMs = 0;
uint32_t validNmeaCharsOnProfile = 0;
bool sawDollarOnProfile = false;
String activeUartLabel = "";

// Timers & Button state
uint32_t lastSendMs = 0;
uint32_t lastUiMs = 0;
uint32_t lastBeepMs = 0;
uint32_t lastWifiCheckMs = 0;
uint32_t wifiDisconnectedSinceMs = 0;
bool beepToneToggle = false;
bool btnALongHandled = false;
bool btnBLongHandled = false;

// ============================================================
// Runtime Config Storage (NVS Preferences)
// ============================================================
void loadRuntimeConfig() {
  prefs.begin("m5cfg", true);
  rcfg.wifiSsid   = prefs.getString("ssid", WIFI_SSID);
  rcfg.wifiPass   = prefs.getString("pass", WIFI_PASS);
  rcfg.serverHost = prefs.getString("host", SERVER_HOST);
  rcfg.serverPort = prefs.getUShort("port", SERVER_PORT);
  rcfg.useTls     = prefs.getBool("tls", SERVER_USE_TLS);
  rcfg.apiToken   = prefs.getString("token", SERVER_API_TOKEN);
  rcfg.deviceId   = prefs.getString("devid", DEVICE_ID);
  prefs.end();
}

void saveRuntimeConfig() {
  prefs.begin("m5cfg", false);
  prefs.putString("ssid", rcfg.wifiSsid);
  prefs.putString("pass", rcfg.wifiPass);
  prefs.putString("host", rcfg.serverHost);
  prefs.putUShort("port", rcfg.serverPort);
  prefs.putBool("tls", rcfg.useTls);
  prefs.putString("token", rcfg.apiToken);
  prefs.putString("devid", rcfg.deviceId);
  prefs.end();
}

void resetRuntimeConfigToDefault() {
  prefs.begin("m5cfg", false);
  prefs.clear();
  prefs.end();
  loadRuntimeConfig();
}

// ============================================================
// Screen Wake / Sleep Helpers
// ============================================================
void wakeScreen() {
  lastActivityMs = millis();
  if (screenAsleep) {
    screenAsleep = false;
    M5.Display.setBrightness(DISPLAY_BRIGHTNESS_ON);
  }
}

void updateScreenPower() {
  if (setupPortalMode || inZone || sosActive) {
    wakeScreen();
    return;
  }
  if (!screenAsleep && (millis() - lastActivityMs >= SCREEN_SLEEP_MS)) {
    screenAsleep = true;
    M5.Display.setBrightness(0);
  }
}

// ============================================================
// HTML Escaping & SoftAP Setup Portal (No PC Required!)
// ============================================================
String htmlEscape(const String& in) {
  String out;
  out.reserve(in.length() + 8);
  for (size_t i = 0; i < in.length(); i++) {
    char c = in[i];
    if (c == '&') out += "&amp;";
    else if (c == '<') out += "&lt;";
    else if (c == '>') out += "&gt;";
    else if (c == '"') out += "&quot;";
    else out += c;
  }
  return out;
}

String buildSetupPortalHtml(const String& statusMsg) {
  String html =
    "<!DOCTYPE html><html lang='ja'><head><meta charset='UTF-8'>"
    "<meta name='viewport' content='width=device-width,initial-scale=1'>"
    "<title>GeoRing-M5 Setup</title>"
    "<style>"
    "body{font-family:sans-serif;background:#f3f4f6;color:#111827;margin:0;padding:16px;}"
    ".card{max-width:440px;margin:0 auto;background:#fff;border-radius:14px;padding:18px;box-shadow:0 4px 16px rgba(0,0,0,.08);}"
    "h1{font-size:18px;margin:0 0 6px;}p{font-size:12px;color:#6b7280;margin:0 0 14px;}"
    "label{display:block;font-size:12px;font-weight:700;margin:10px 0 4px;}"
    "input[type=text],input[type=password],input[type=number]{width:100%;box-sizing:border-box;padding:9px;border:1px solid #d1d5db;border-radius:8px;font-size:14px;}"
    ".chk{display:flex;align-items:center;gap:8px;margin-top:12px;font-size:13px;}"
    ".btn{width:100%;margin-top:14px;padding:11px;border:none;border-radius:10px;background:#2563eb;color:#fff;font-size:14px;font-weight:700;cursor:pointer;}"
    ".btn-sub{background:#e5e7eb;color:#111827;margin-top:8px;}"
    ".ok{background:#dcfce7;color:#166534;padding:10px;border-radius:8px;margin-bottom:10px;font-size:13px;}"
    "</style></head><body><div class='card'>"
    "<h1>GeoRing-M5 設定ポータル</h1>"
    "<p>PC不要でWi-Fi・遠隔サーバー設定を変更できます。保存すると自動再起動します。</p>";

  if (statusMsg.length() > 0) {
    html += "<div class='ok'>" + htmlEscape(statusMsg) + "</div>";
  }

  html +=
    "<form method='POST' action='/save'>"
    "<label>Wi-Fi SSID (2.4GHz)</label>"
    "<input type='text' name='ssid' value='" + htmlEscape(rcfg.wifiSsid) + "' required>"
    "<label>Wi-Fi パスワード</label>"
    "<input type='password' name='pass' value='" + htmlEscape(rcfg.wifiPass) + "'>"
    "<label>サーバーホスト (IP または xxxx.trycloudflare.com)</label>"
    "<input type='text' name='host' value='" + htmlEscape(rcfg.serverHost) + "' required>"
    "<label>サーバーポート (ローカル=8000 / 公開TLS=443)</label>"
    "<input type='number' name='port' value='" + String(rcfg.serverPort) + "' required>"
    "<label class='chk'><input type='checkbox' name='tls' value='1'" + String(rcfg.useTls ? " checked" : "") + "> TLS (wss://) を有効にする（Cloudflare/Render等）</label>"
    "<label>APIトークン（ローカル時は空欄でOK）</label>"
    "<input type='text' name='token' value='" + htmlEscape(rcfg.apiToken) + "'>"
    "<label>デバイスID</label>"
    "<input type='text' name='devid' value='" + htmlEscape(rcfg.deviceId) + "' required>"
    "<button class='btn' type='submit'>保存して再起動</button>"
    "</form>"
    "<form method='POST' action='/reset'>"
    "<button class='btn btn-sub' type='submit'>初期設定 (config.h) に戻す</button>"
    "</form>"
    "</div></body></html>";
  return html;
}

void renderSetupPortalScreen() {
  canvas.fillSprite(BLACK);
  canvas.fillRect(0, 0, 240, 28, TFT_BLUE);
  canvas.setTextColor(WHITE, TFT_BLUE);
  canvas.setTextSize(1);
  canvas.setCursor(8, 9);
  canvas.print("SETUP PORTAL (Wi-Fi AP)");

  canvas.setTextColor(WHITE, BLACK);
  canvas.setCursor(8, 38);
  canvas.print("1. Connect phone to Wi-Fi:");
  canvas.setTextColor(CYAN, BLACK);
  canvas.setTextSize(2);
  canvas.setCursor(8, 52);
  canvas.print(SETUP_AP_SSID);

  canvas.setTextSize(1);
  canvas.setTextColor(WHITE, BLACK);
  canvas.setCursor(8, 78);
  canvas.print("2. Open in browser:");
  canvas.setTextColor(YELLOW, BLACK);
  canvas.setCursor(8, 92);
  canvas.print("http://192.168.4.1");

  canvas.drawFastHLine(0, 114, 240, DARKGREY);
  canvas.setTextColor(LIGHTGREY, BLACK);
  canvas.setCursor(8, 120);
  canvas.print("[B] Exit & Reboot");
  canvas.pushSprite(0, 0);
}

void enterSetupPortal() {
  if (setupPortalMode) return;
  setupPortalMode = true;
  wakeScreen();
  webSocket.disconnect();
  WiFi.disconnect(true);
  delay(100);

  WiFi.mode(WIFI_AP);
  WiFi.softAP(SETUP_AP_SSID);
  IPAddress apIp = WiFi.softAPIP();
  dnsServer.start(53, "*", apIp);

  portalServer.on("/", HTTP_GET, []() {
    portalServer.send(200, "text/html; charset=utf-8", buildSetupPortalHtml(""));
  });

  portalServer.on("/save", HTTP_POST, []() {
    if (portalServer.hasArg("ssid"))  rcfg.wifiSsid = portalServer.arg("ssid");
    if (portalServer.hasArg("pass"))  rcfg.wifiPass = portalServer.arg("pass");
    if (portalServer.hasArg("host"))  rcfg.serverHost = portalServer.arg("host");
    if (portalServer.hasArg("port"))  rcfg.serverPort = (uint16_t)portalServer.arg("port").toInt();
    rcfg.useTls = portalServer.hasArg("tls");
    rcfg.apiToken = portalServer.hasArg("token") ? portalServer.arg("token") : "";
    if (portalServer.hasArg("devid") && portalServer.arg("devid").length() > 0) {
      rcfg.deviceId = portalServer.arg("devid");
    }
    rcfg.wifiSsid.trim();
    rcfg.serverHost.trim();
    rcfg.apiToken.trim();
    rcfg.deviceId.trim();
    saveRuntimeConfig();

    portalServer.send(200, "text/html; charset=utf-8",
                      buildSetupPortalHtml("設定を保存しました！3秒後に再起動します..."));
    delay(1200);
    ESP.restart();
  });

  portalServer.on("/reset", HTTP_POST, []() {
    resetRuntimeConfigToDefault();
    portalServer.send(200, "text/html; charset=utf-8",
                      buildSetupPortalHtml("初期設定へ戻しました。再起動します..."));
    delay(1000);
    ESP.restart();
  });

  portalServer.onNotFound([]() {
    portalServer.sendHeader("Location", "http://192.168.4.1/", true);
    portalServer.send(302, "text/plain", "");
  });

  portalServer.begin();
  M5.Speaker.tone(2800, 120);
  renderSetupPortalScreen();
  Serial.printf("[PORTAL] AP '%s' started at http://%s\n", SETUP_AP_SSID, apIp.toString().c_str());
}

// ============================================================
// Math: Haversine Distance (meters)
// ============================================================
double haversineMeters(double lat1, double lon1, double lat2, double lon2) {
  const double toRad = M_PI / 180.0;
  double phi1 = lat1 * toRad;
  double phi2 = lat2 * toRad;
  double dPhi = (lat2 - lat1) * toRad;
  double dLon = (lon2 - lon1) * toRad;

  double a = sin(dPhi * 0.5) * sin(dPhi * 0.5) +
             cos(phi1) * cos(phi2) * sin(dLon * 0.5) * sin(dLon * 0.5);
  double c = 2.0 * atan2(sqrt(a), sqrt(max(0.0, 1.0 - a)));
  return EARTH_RADIUS_M * c;
}

// ============================================================
// Zone Storage (NVS Preferences) & Enter/Exit Evaluation
// ============================================================
bool applyZonesFromJson(const String& jsonStr, bool saveToNvs) {
  JsonDocument doc;
  DeserializationError err = deserializeJson(doc, jsonStr);
  if (err) {
    Serial.printf("[JSON] parse error: %s\n", err.c_str());
    return false;
  }

  if (doc["hysteresis_m"].is<double>()) {
    hysteresisM = doc["hysteresis_m"].as<double>();
  }

  JsonArray arr = doc["zones"].as<JsonArray>();
  if (arr.isNull()) {
    return false;
  }

  zoneCount = 0;
  for (JsonObject z : arr) {
    if (zoneCount >= MAX_ZONES) break;
    zones[zoneCount].id = z["id"] | (zoneCount + 1);
    zones[zoneCount].name = z["name"] | "Zone";
    zones[zoneCount].lat = z["lat"] | 0.0;
    zones[zoneCount].lon = z["lon"] | 0.0;
    zones[zoneCount].radiusM = z["radius_m"] | 20.0;
    zones[zoneCount].enabled = z["enabled"] | true;
    const char* modeStr = z["mode"] | "enter";
    zones[zoneCount].exitMode = (strcmp(modeStr, "exit") == 0);
    zones[zoneCount].triggered = false;
    zoneCount++;
  }

  Serial.printf("[ZONES] Loaded %d circular zones (hysteresis=%.1fm)\n", zoneCount, hysteresisM);

  if (saveToNvs) {
    prefs.begin("m5gps", false);
    prefs.putString("zones_json", jsonStr);
    prefs.end();
  }
  return true;
}

void loadCachedZones() {
  prefs.begin("m5gps", true);
  String cached = prefs.getString("zones_json", "");
  prefs.end();
  if (cached.length() > 0) {
    applyZonesFromJson(cached, false);
  }
}

void evaluateGeofence(double lat, double lon) {
  bool anyEnabled = false;
  bool matchedAny = false;
  bool matchedExit = false;
  double bestTriggerDist = 1e18;
  String bestTriggerName = "";

  double bestMargin = 1e18;
  double bestDist = -1.0;
  String bestName = "";

  for (int i = 0; i < zoneCount; i++) {
    if (!zones[i].enabled) {
      zones[i].triggered = false;
      continue;
    }
    anyEnabled = true;

    double dist = haversineMeters(lat, lon, zones[i].lat, zones[i].lon);
    bool wasTriggered = zones[i].triggered;
    bool nowTriggered = false;
    double margin = 0.0;

    if (zones[i].exitMode) {
      double clearThreshold = max(0.0, zones[i].radiusM - hysteresisM);
      nowTriggered = dist > (wasTriggered ? clearThreshold : zones[i].radiusM);
      margin = fabs(dist - zones[i].radiusM);
    } else {
      double threshold = zones[i].radiusM + (wasTriggered ? hysteresisM : 0.0);
      nowTriggered = dist <= threshold;
      margin = dist - zones[i].radiusM;
    }

    zones[i].triggered = nowTriggered;

    if (nowTriggered) {
      matchedAny = true;
      if (dist < bestTriggerDist) {
        bestTriggerDist = dist;
        bestTriggerName = zones[i].name;
        matchedExit = zones[i].exitMode;
      }
    }

    if (margin < bestMargin) {
      bestMargin = margin;
      bestDist = dist;
      bestName = zones[i].name;
    }
  }

  if (!anyEnabled) {
    inZone = false;
    triggeredExitMode = false;
    nearestDistanceM = -1.0;
    nearestZoneName = "";
  } else if (matchedAny) {
    inZone = true;
    triggeredExitMode = matchedExit;
    nearestDistanceM = bestTriggerDist;
    nearestZoneName = bestTriggerName;
  } else {
    inZone = false;
    triggeredExitMode = false;
    nearestDistanceM = bestDist;
    nearestZoneName = bestName;
  }
}

// ============================================================
// GPS UART Initialization & Auto-Probe
// ============================================================
void startGpsUart(int rxPin, int txPin, uint32_t baud, const char* label) {
  GPSSerial.end();
  delay(20);
  GPSSerial.begin(baud, SERIAL_8N1, rxPin, txPin);
  validNmeaCharsOnProfile = 0;
  sawDollarOnProfile = false;
  lastProfileSwitchMs = millis();
  activeUartLabel = label;
  Serial.printf("[GPS] Trying UART %s (RX=%d TX=%d %lu bps)\n", label, rxPin, txPin, (unsigned long)baud);
}

void pollGps() {
  while (GPSSerial.available() > 0) {
    char c = (char)GPSSerial.read();
    if (c == '$') {
      sawDollarOnProfile = true;
    }
    if (sawDollarOnProfile && ((c >= 32 && c <= 126) || c == '\r' || c == '\n')) {
      validNmeaCharsOnProfile++;
    }
    if (gps.encode(c)) {
      if (!uartLocked) {
        uartLocked = true;
        activeUartLabel = String(UART_PROFILES[currentProfileIdx].label) + " OK";
        Serial.printf("[GPS] Locked UART: %s\n", activeUartLabel.c_str());
      }
    }
  }

  if (GPS_AUTO_DETECT && !uartLocked) {
    if (validNmeaCharsOnProfile >= 80 && gps.sentencesWithFix() + gps.passedChecksum() >= 1) {
      uartLocked = true;
      activeUartLabel = String(UART_PROFILES[currentProfileIdx].label) + " OK";
      Serial.printf("[GPS] Locked UART by checksum: %s\n", activeUartLabel.c_str());
      return;
    }

    if (millis() - lastProfileSwitchMs >= 5000) {
      currentProfileIdx = (currentProfileIdx + 1) % UART_PROFILE_COUNT;
      const auto& p = UART_PROFILES[currentProfileIdx];
      startGpsUart(p.rxPin, p.txPin, p.baud, p.label);
    }
  }
}

bool hasReliableFix() {
  if (!gps.location.isValid() || gps.location.age() > 5000) {
    return false;
  }
  int sats = gps.satellites.isValid() ? (int)gps.satellites.value() : 0;
  double hdop = gps.hdop.isValid() ? gps.hdop.hdop() : 99.9;
  return (sats >= MIN_FIX_SATS) && (hdop <= MAX_VALID_HDOP);
}

// ============================================================
// Built-in 6-Axis IMU: Fall/Impact SOS & Motion Power-Save
// ============================================================
void sendSosToServer(bool active, const char* reason) {
  if (!wsConnected) return;
  JsonDocument doc;
  doc["type"] = "sos";
  doc["device_id"] = rcfg.deviceId;
  doc["active"] = active;
  doc["reason"] = reason;
  doc["peak_g"] = sosPeakG;
  if (hasReliableFix()) {
    doc["lat"] = gps.location.lat();
    doc["lon"] = gps.location.lng();
  }
  String out;
  serializeJson(doc, out);
  webSocket.sendTXT(out);
}

void pollImu() {
  if (!imuReady) return;
  uint32_t now = millis();
  if (now - lastImuPollMs < 50) return; // 20 Hz
  lastImuPollMs = now;

  float ax = 0.0f, ay = 0.0f, az = 0.0f;
  M5.Imu.getAccelData(&ax, &ay, &az);
  float mag = sqrtf(ax * ax + ay * ay + az * az);
  float devFrom1G = fabsf(mag - 1.0f);

  // Motion tracking for intelligent power-save
  if (devFrom1G > 0.14f) {
    lastMotionMs = now;
    powerSaveMode = false;
  } else if (!inZone && !sosActive && (now - lastMotionMs >= 15000)) {
    powerSaveMode = true;
  }

  // Two-stage Fall / Strong Impact SOS detection
  if (!ENABLE_FALL_SOS || sosActive) return;

  if (mag >= FALL_IMPACT_G) {
    if (!impactPending || mag > pendingPeakG) {
      pendingPeakG = mag;
    }
    impactPending = true;
    impactAtMs = now;
    stillStartMs = 0;
    Serial.printf("[IMU] Impact spike detected: %.2f G\n", mag);
    return;
  }

  if (impactPending) {
    uint32_t sinceImpact = now - impactAtMs;
    if (sinceImpact > 6000) {
      // Recovered / moved normally -> cancel pending impact
      impactPending = false;
      stillStartMs = 0;
      return;
    }

    if (sinceImpact >= 1200) {
      if (devFrom1G < 0.28f) {
        if (stillStartMs == 0) {
          stillStartMs = now;
        } else if (now - stillStartMs >= 2000) {
          // Confirmed: strong impact followed by 2 seconds of stillness!
          impactPending = false;
          sosActive = true;
          sosPeakG = pendingPeakG;
          wakeScreen();
          Serial.printf("[SOS] FALL CONFIRMED! peak=%.2f G\n", sosPeakG);
          sendSosToServer(true, "fall");
        }
      } else {
        // Still moving significantly after impact
        stillStartMs = 0;
      }
    }
  }
}

// ============================================================
// WebSocket Events, Offline Buffer & Telemetry
// ============================================================
void handleServerMessage(const String& payload) {
  JsonDocument doc;
  if (deserializeJson(doc, payload)) {
    return;
  }

  const char* type = doc["type"] | "";
  if (strcmp(type, "zones") == 0) {
    if (applyZonesFromJson(payload, true)) {
      if (hasReliableFix()) {
        evaluateGeofence(gps.location.lat(), gps.location.lng());
      }
      if (!buzzerMuted) {
        M5.Speaker.tone(1800, 80);
      }
    }
  } else if (strcmp(type, "buzzer_test") == 0) {
    int freq = doc["freq"] | 4000;
    int dur = doc["duration_ms"] | 400;
    M5.Speaker.tone(freq, dur);
  } else if (strcmp(type, "mute") == 0) {
    buzzerMuted = doc["muted"] | false;
    if (buzzerMuted) {
      M5.Speaker.stop();
    }
  } else if (strcmp(type, "sos_clear") == 0) {
    sosActive = false;
    impactPending = false;
    M5.Speaker.stop();
    wakeScreen();
  }
}

void pushOfflinePoint(double lat, double lon, int sats, double hdop, double speedKmh) {
  int idx = (offlineHead + offlineCount) % MAX_OFFLINE_BUFFER;
  if (offlineCount == MAX_OFFLINE_BUFFER) {
    offlineHead = (offlineHead + 1) % MAX_OFFLINE_BUFFER;
  } else {
    offlineCount++;
  }
  offlineBuffer[idx].lat = lat;
  offlineBuffer[idx].lon = lon;
  offlineBuffer[idx].sats = (uint8_t)min(max(sats, 0), 255);
  offlineBuffer[idx].hdop = (float)hdop;
  offlineBuffer[idx].speedKmh = (float)speedKmh;
  offlineBuffer[idx].capturedMs = millis();
}

void flushOfflineBatchIfNeeded() {
  if (!wsConnected || !pendingBatchFlush || offlineCount <= 0) {
    pendingBatchFlush = false;
    return;
  }

  JsonDocument doc;
  doc["type"] = "pos_batch";
  doc["device_id"] = rcfg.deviceId;
  JsonArray pts = doc["points"].to<JsonArray>();

  uint32_t nowMs = millis();
  int take = min(offlineCount, 15);
  for (int i = 0; i < take; i++) {
    const auto& p = offlineBuffer[(offlineHead + i) % MAX_OFFLINE_BUFFER];
    JsonObject obj = pts.add<JsonObject>();
    obj["lat"] = p.lat;
    obj["lon"] = p.lon;
    obj["sats"] = p.sats;
    obj["hdop"] = p.hdop;
    obj["speed_kmh"] = p.speedKmh;
    obj["age_ms"] = nowMs - p.capturedMs;
  }

  String out;
  serializeJson(doc, out);
  webSocket.sendTXT(out);

  offlineHead = (offlineHead + take) % MAX_OFFLINE_BUFFER;
  offlineCount -= take;
  if (offlineCount <= 0) {
    offlineCount = 0;
    pendingBatchFlush = false;
  }
}

String buildWebSocketPath() {
  String path = String(SERVER_WS_PATH) + "?device_id=" + rcfg.deviceId;
  if (rcfg.apiToken.length() > 0) {
    path += "&token=" + rcfg.apiToken;
  }
  return path;
}

void connectWebSocket() {
  String path = buildWebSocketPath();
  if (rcfg.useTls) {
    webSocket.beginSSL(rcfg.serverHost.c_str(), rcfg.serverPort, path.c_str());
  } else {
    webSocket.begin(rcfg.serverHost.c_str(), rcfg.serverPort, path.c_str());
  }
}

void onWebSocketEvent(WStype_t type, uint8_t* payload, size_t length) {
  switch (type) {
    case WStype_CONNECTED:
      wsConnected = true;
      Serial.println("[WS] Connected to server");
      webSocket.sendTXT("{\"type\":\"request_zones\"}");
      if (offlineCount > 0) {
        pendingBatchFlush = true;
      }
      if (sosActive) {
        sendSosToServer(true, "fall");
      }
      break;
    case WStype_DISCONNECTED:
      wsConnected = false;
      Serial.println("[WS] Disconnected");
      break;
    case WStype_TEXT: {
      String msg((const char*)payload, length);
      handleServerMessage(msg);
      break;
    }
    default:
      break;
  }
}

void sendPositionToServer() {
  if (!wsConnected) return;

  JsonDocument doc;
  doc["type"] = "pos";
  doc["device_id"] = rcfg.deviceId;

  bool fix = hasReliableFix();
  doc["fix"] = fix;
  if (fix) {
    doc["lat"] = gps.location.lat();
    doc["lon"] = gps.location.lng();
  }
  doc["sats"] = gps.satellites.isValid() ? (int)gps.satellites.value() : 0;
  doc["hdop"] = gps.hdop.isValid() ? gps.hdop.hdop() : 99.9;
  doc["speed_kmh"] = gps.speed.isValid() ? gps.speed.kmph() : 0.0;
  doc["in_zone"] = inZone;
  doc["muted"] = buzzerMuted;
  doc["power_save"] = powerSaveMode;
  doc["sos_active"] = sosActive;
  doc["battery"] = M5.Power.getBatteryLevel();
  doc["uart"] = activeUartLabel;

  String out;
  serializeJson(doc, out);
  webSocket.sendTXT(out);
}

// ============================================================
// Wi-Fi Connection Helper
// ============================================================
void ensureWiFiConnected() {
  if (WiFi.status() == WL_CONNECTED) {
    wifiDisconnectedSinceMs = 0;
    return;
  }
  uint32_t now = millis();
  if (wifiDisconnectedSinceMs == 0) {
    wifiDisconnectedSinceMs = now;
  }

  if (now - lastWifiCheckMs >= 6000) {
    lastWifiCheckMs = now;
    Serial.printf("[WiFi] Connecting to %s ...\n", rcfg.wifiSsid.c_str());
    WiFi.mode(WIFI_STA);
    WiFi.begin(rcfg.wifiSsid.c_str(), rcfg.wifiPass.c_str());
  }
}

// ============================================================
// Display HUD (M5StickC Plus2: 240 x 135 landscape)
// ============================================================
void renderDisplay() {
  if (screenAsleep) return;
  canvas.fillSprite(BLACK);

  // Header bar (26px)
  uint16_t headerColor = (sosActive || inZone) ? RED : (wsConnected ? TFT_DARKGREEN : TFT_NAVY);
  canvas.fillRect(0, 0, 240, 26, headerColor);
  canvas.setTextColor(WHITE, headerColor);
  canvas.setTextSize(1);
  canvas.setCursor(6, 8);

  if (sosActive) {
    canvas.print("!! SOS: FALL DETECT !!");
  } else if (inZone) {
    if (triggeredExitMode) {
      canvas.print(buzzerMuted ? "OUT OF ZONE [MUTE]" : "!! OUT OF ZONE !!");
    } else {
      canvas.print(buzzerMuted ? "IN ZONE! [MUTE]" : "!! IN ZONE !!");
    }
  } else if (wsConnected) {
    canvas.print(powerSaveMode ? "WS:OK  ECO(5s)" : "WS:OK  MONITOR");
  } else if (WiFi.status() == WL_CONNECTED) {
    canvas.print("WiFi:OK  WS:WAIT");
  } else {
    canvas.print("WiFi:CONNECTING");
  }

  int bat = M5.Power.getBatteryLevel();
  canvas.setCursor(184, 8);
  canvas.printf("BAT:%3d%%", bat);

  // Body info
  canvas.setCursor(6, 33);
  int sats = gps.satellites.isValid() ? (int)gps.satellites.value() : 0;
  if (hasReliableFix()) {
    canvas.setTextColor(GREEN, BLACK);
    canvas.printf("GPS:FIX  Sats:%d  Z:%d", sats, zoneCount);
  } else {
    canvas.setTextColor(YELLOW, BLACK);
    canvas.printf("GPS:WAIT Sats:%d  Z:%d", sats, zoneCount);
  }

  canvas.setTextColor(LIGHTGREY, BLACK);
  canvas.setCursor(6, 51);
  if (sosActive) {
    canvas.setTextColor(RED, BLACK);
    canvas.printf("Impact Peak: %.1f G", sosPeakG);
    canvas.setCursor(6, 67);
    canvas.setTextColor(WHITE, BLACK);
    canvas.print("Press [A] to Cancel SOS");
  } else if (hasReliableFix()) {
    canvas.printf("Lat: %.6f", gps.location.lat());
    canvas.setCursor(6, 67);
    canvas.printf("Lon: %.6f", gps.location.lng());
  } else {
    canvas.printf("UART: %s", activeUartLabel.c_str());
    canvas.setCursor(6, 67);
    canvas.printf("NMEA Chars: %lu", (unsigned long)gps.charsProcessed());
  }

  // Distance to nearest circular zone
  canvas.setCursor(6, 86);
  if (nearestDistanceM >= 0.0 && hasReliableFix()) {
    canvas.setTextColor(inZone ? RED : CYAN, BLACK);
    canvas.setTextSize(2);
    canvas.printf("%.1fm", nearestDistanceM);
    canvas.setTextSize(1);
    canvas.setTextColor(WHITE, BLACK);
    canvas.setCursor(110, 92);
    String shortName = nearestZoneName.substring(0, 14);
    canvas.print(shortName);
  } else {
    canvas.setTextColor(DARKGREY, BLACK);
    canvas.print("Dist: -- m (Wait Fix/Zone)");
  }

  // Footer button legend
  canvas.drawFastHLine(0, 114, 240, DARKGREY);
  canvas.setTextColor(LIGHTGREY, BLACK);
  canvas.setTextSize(1);
  canvas.setCursor(6, 120);
  if (sosActive) {
    canvas.print("[A]Cancel SOS   [B]Beep");
  } else {
    canvas.printf("[A]%s/AP  [B]Test/Re", buzzerMuted ? "Unm" : "Mut");
  }

  canvas.pushSprite(0, 0);
}

// ============================================================
// Setup & Main Loop
// ============================================================
void setup() {
  auto cfg = M5.config();
  M5.begin(cfg);

  Serial.begin(115200);
  M5.Display.setRotation(3); // Landscape 240x135
  M5.Display.setBrightness(DISPLAY_BRIGHTNESS_ON);
  M5.Speaker.setVolume(SPEAKER_VOLUME);

  imuReady = M5.Imu.isEnabled();
  Serial.printf("[IMU] ready=%d\n", imuReady ? 1 : 0);

  canvas.createSprite(240, 135);
  canvas.setTextWrap(false);

  loadRuntimeConfig();
  loadCachedZones();

  lastActivityMs = millis();
  lastMotionMs = millis();

  // Hold BtnA while booting -> immediately launch Wi-Fi Setup Portal
  M5.update();
  if (M5.BtnA.isPressed()) {
    enterSetupPortal();
    return;
  }

  if (GPS_AUTO_DETECT) {
    currentProfileIdx = 0;
    const auto& p = UART_PROFILES[0];
    startGpsUart(p.rxPin, p.txPin, p.baud, p.label);
  } else {
    uartLocked = true;
    startGpsUart(MANUAL_GPS_RX_PIN, MANUAL_GPS_TX_PIN, MANUAL_GPS_BAUD, "MANUAL");
  }

  WiFi.mode(WIFI_STA);
  WiFi.begin(rcfg.wifiSsid.c_str(), rcfg.wifiPass.c_str());

  connectWebSocket();
  webSocket.onEvent(onWebSocketEvent);
  webSocket.setReconnectInterval(3000);
  webSocket.enableHeartbeat(15000, 3000, 2);

  M5.Speaker.tone(4000, 120);
  renderDisplay();
}

void loop() {
  M5.update();

  // Setup Portal Mode (SoftAP + HTTP config form)
  if (setupPortalMode) {
    dnsServer.processNextRequest();
    portalServer.handleClient();
    if (M5.BtnB.wasPressed()) {
      M5.Speaker.tone(2000, 100);
      delay(200);
      ESP.restart();
    }
    return;
  }

  pollGps();
  pollImu();
  ensureWiFiConnected();
  webSocket.loop();

  // BtnA: Long press (2.5s) -> Wi-Fi Setup Portal | Short press -> Cancel SOS or Toggle Mute
  if (M5.BtnA.pressedFor(2500) && !btnALongHandled) {
    btnALongHandled = true;
    enterSetupPortal();
    return;
  }
  if (M5.BtnA.wasReleased()) {
    bool wokeOnly = screenAsleep;
    wakeScreen();
    if (!btnALongHandled && !wokeOnly) {
      if (sosActive) {
        sosActive = false;
        impactPending = false;
        M5.Speaker.stop();
        sendSosToServer(false, "user_cancel");
      } else {
        buzzerMuted = !buzzerMuted;
        if (buzzerMuted) {
          M5.Speaker.stop();
        } else {
          M5.Speaker.tone(1800, 80);
        }
        sendPositionToServer();
      }
      renderDisplay();
    }
    btnALongHandled = false;
  }

  // BtnB: Long press (1.5s) -> Force Wi-Fi/WS Reconnect | Short press -> 4000Hz Buzzer Test
  if (M5.BtnB.pressedFor(1500) && !btnBLongHandled) {
    btnBLongHandled = true;
    wakeScreen();
    M5.Speaker.tone(1200, 150);
    WiFi.disconnect();
    WiFi.begin(rcfg.wifiSsid.c_str(), rcfg.wifiPass.c_str());
    webSocket.disconnect();
    connectWebSocket();
  }
  if (M5.BtnB.wasReleased()) {
    bool wokeOnly = screenAsleep;
    wakeScreen();
    if (!btnBLongHandled && !wokeOnly) {
      M5.Speaker.tone(4000, 350);
    }
    btnBLongHandled = false;
  }

  // Evaluate circular geofence whenever GPS fix is reliable
  if (hasReliableFix()) {
    evaluateGeofence(gps.location.lat(), gps.location.lng());
  } else {
    inZone = false;
    triggeredExitMode = false;
  }

  // High-SPL buzzer alert patterns (SOS siren takes priority over zone alert)
  uint32_t now = millis();
  if (sosActive) {
    if (now - lastBeepMs >= 320) {
      lastBeepMs = now;
      beepToneToggle = !beepToneToggle;
      M5.Speaker.tone(beepToneToggle ? 4200 : 3000, 220);
    }
  } else if (inZone && !buzzerMuted) {
    if (now - lastBeepMs >= 550) {
      lastBeepMs = now;
      beepToneToggle = !beepToneToggle;
      M5.Speaker.tone(beepToneToggle ? 4000 : 3400, 260);
    }
  }

  // Periodic telemetry to server (1s moving / 5s idle power-save / ring-buffer offline)
  uint32_t effectiveSendInterval = powerSaveMode ? IDLE_SEND_INTERVAL_MS : SEND_INTERVAL_MS;
  if (now - lastSendMs >= effectiveSendInterval) {
    lastSendMs = now;
    if (wsConnected) {
      flushOfflineBatchIfNeeded();
      sendPositionToServer();
    } else if (hasReliableFix() && (now - lastOfflineCaptureMs >= 3000)) {
      lastOfflineCaptureMs = now;
      pushOfflinePoint(
          gps.location.lat(),
          gps.location.lng(),
          gps.satellites.isValid() ? (int)gps.satellites.value() : 0,
          gps.hdop.isValid() ? gps.hdop.hdop() : 99.9,
          gps.speed.isValid() ? gps.speed.kmph() : 0.0);
    }
  }

  updateScreenPower();

  // Refresh LCD every 250ms while awake
  if (!screenAsleep && (now - lastUiMs >= 250)) {
    lastUiMs = now;
    renderDisplay();
  }
}
