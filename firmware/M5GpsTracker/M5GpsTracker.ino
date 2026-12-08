#include <M5Unified.h>
#include <WiFi.h>
#include <WebSocketsClient.h>
#include <TinyGPSPlus.h>
#include <ArduinoJson.h>
#include <Preferences.h>
#include <math.h>
#include "config.h"

// ============================================================
// Data Structures
// ============================================================
struct CircleZone {
  int id;
  String name;
  double lat;
  double lon;
  double radiusM;
  bool enabled;
};

struct UartProfile {
  int rxPin;
  int txPin;
  uint32_t baud;
  const char* label;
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

struct BufferedPoint {
  double lat;
  double lon;
  uint8_t sats;
  float hdop;
  float speedKmh;
  uint32_t capturedMs;
};

static const int MAX_ZONES = 16;
static const int MAX_OFFLINE_BUFFER = 60;
static const double EARTH_RADIUS_M = 6371000.0;

// ============================================================
// Globals
// ============================================================
HardwareSerial GPSSerial(2);
TinyGPSPlus gps;
WebSocketsClient webSocket;
Preferences prefs;
M5Canvas canvas(&M5.Display);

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
bool buzzerMuted = false;
String nearestZoneName = "";
double nearestDistanceM = -1.0;

// GPS UART auto-detection state
size_t currentProfileIdx = 0;
bool uartLocked = false;
uint32_t lastProfileSwitchMs = 0;
uint32_t validNmeaCharsOnProfile = 0;
bool sawDollarOnProfile = false;
String activeUartLabel = "";

// Timers
uint32_t lastSendMs = 0;
uint32_t lastUiMs = 0;
uint32_t lastBeepMs = 0;
uint32_t lastWifiCheckMs = 0;
bool beepToneToggle = false;
bool btnBLongHandled = false;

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
// Zone Storage (NVS Preferences) & Evaluation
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
  double bestMargin = 1e18;
  double bestDist = -1.0;
  String bestName = "";

  for (int i = 0; i < zoneCount; i++) {
    if (!zones[i].enabled) continue;
    anyEnabled = true;

    double dist = haversineMeters(lat, lon, zones[i].lat, zones[i].lon);
    double margin = dist - zones[i].radiusM;
    if (margin < bestMargin) {
      bestMargin = margin;
      bestDist = dist;
      bestName = zones[i].name;
    }

    double threshold = zones[i].radiusM + (inZone ? hysteresisM : 0.0);
    if (dist <= threshold) {
      matchedAny = true;
    }
  }

  if (!anyEnabled) {
    inZone = false;
    nearestDistanceM = -1.0;
    nearestZoneName = "";
  } else {
    inZone = matchedAny;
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
// WebSocket Events & Telemetry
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
  doc["device_id"] = DEVICE_ID;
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
  String path = String(SERVER_WS_PATH) + "?device_id=" + String(DEVICE_ID);
  if (strlen(SERVER_API_TOKEN) > 0) {
    path += "&token=" + String(SERVER_API_TOKEN);
  }
  return path;
}

void connectWebSocket() {
  String path = buildWebSocketPath();
  if (SERVER_USE_TLS) {
    webSocket.beginSSL(SERVER_HOST, SERVER_PORT, path.c_str());
  } else {
    webSocket.begin(SERVER_HOST, SERVER_PORT, path.c_str());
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
  doc["device_id"] = DEVICE_ID;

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
  if (WiFi.status() == WL_CONNECTED) return;
  if (millis() - lastWifiCheckMs < 6000) return;
  lastWifiCheckMs = millis();

  Serial.printf("[WiFi] Connecting to %s ...\n", WIFI_SSID);
  WiFi.mode(WIFI_STA);
  WiFi.begin(WIFI_SSID, WIFI_PASS);
}

// ============================================================
// Display HUD (M5StickC Plus2: 240 x 135 landscape)
// ============================================================
void renderDisplay() {
  canvas.fillSprite(BLACK);

  // Header bar (26px)
  uint16_t headerColor = inZone ? RED : (wsConnected ? TFT_DARKGREEN : TFT_NAVY);
  canvas.fillRect(0, 0, 240, 26, headerColor);
  canvas.setTextColor(WHITE, headerColor);
  canvas.setTextSize(1);
  canvas.setCursor(6, 8);

  if (inZone) {
    canvas.print(buzzerMuted ? "IN ZONE! [MUTE]" : "!! IN ZONE !!");
  } else if (wsConnected) {
    canvas.print("WS:OK  MONITOR");
  } else if (WiFi.status() == WL_CONNECTED) {
    canvas.print("WiFi:OK  WS:WAIT");
  } else {
    canvas.print("WiFi:CONNECTING");
  }

  int bat = M5.Power.getBatteryLevel();
  canvas.setCursor(184, 8);
  canvas.printf("BAT:%3d%%", bat);

  // Body info
  canvas.setTextColor(WHITE, BLACK);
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
  if (hasReliableFix()) {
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
  canvas.printf("[A]%s  [B]Test/Reconn", buzzerMuted ? "Unmute" : "Mute  ");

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
  M5.Speaker.setVolume(SPEAKER_VOLUME);

  canvas.createSprite(240, 135);
  canvas.setTextWrap(false);

  loadCachedZones();

  if (GPS_AUTO_DETECT) {
    currentProfileIdx = 0;
    const auto& p = UART_PROFILES[0];
    startGpsUart(p.rxPin, p.txPin, p.baud, p.label);
  } else {
    uartLocked = true;
    startGpsUart(MANUAL_GPS_RX_PIN, MANUAL_GPS_TX_PIN, MANUAL_GPS_BAUD, "MANUAL");
  }

  WiFi.mode(WIFI_STA);
  WiFi.begin(WIFI_SSID, WIFI_PASS);

  connectWebSocket();
  webSocket.onEvent(onWebSocketEvent);
  webSocket.setReconnectInterval(3000);
  webSocket.enableHeartbeat(15000, 3000, 2);

  M5.Speaker.tone(4000, 120);
  renderDisplay();
}

void loop() {
  M5.update();
  pollGps();
  ensureWiFiConnected();
  webSocket.loop();

  // Physical buttons
  if (M5.BtnA.wasPressed()) {
    buzzerMuted = !buzzerMuted;
    if (buzzerMuted) {
      M5.Speaker.stop();
    } else {
      M5.Speaker.tone(1800, 80);
    }
    sendPositionToServer();
    renderDisplay();
  }

  if (M5.BtnB.pressedFor(1500) && !btnBLongHandled) {
    btnBLongHandled = true;
    M5.Speaker.tone(1200, 150);
    WiFi.disconnect();
    WiFi.begin(WIFI_SSID, WIFI_PASS);
    webSocket.disconnect();
    connectWebSocket();
  }
  if (M5.BtnB.wasReleased()) {
    if (!btnBLongHandled) {
      // Short press: buzzer test at resonant 4000Hz
      M5.Speaker.tone(4000, 350);
    }
    btnBLongHandled = false;
  }

  // Evaluate circular geofence whenever GPS fix is reliable
  if (hasReliableFix()) {
    evaluateGeofence(gps.location.lat(), gps.location.lng());
  } else {
    inZone = false;
  }

  // High-SPL buzzer alert pattern (4000Hz / 3400Hz resonant frequencies)
  uint32_t now = millis();
  if (inZone && !buzzerMuted) {
    if (now - lastBeepMs >= 550) {
      lastBeepMs = now;
      beepToneToggle = !beepToneToggle;
      M5.Speaker.tone(beepToneToggle ? 4000 : 3400, 260);
    }
  }

  // Periodic telemetry to server (or ring-buffer while offline)
  if (now - lastSendMs >= SEND_INTERVAL_MS) {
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

  // Refresh LCD every 250ms
  if (now - lastUiMs >= 250) {
    lastUiMs = now;
    renderDisplay();
  }
}
