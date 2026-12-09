#pragma once

// ============================================================
// このファイルを "config.h" にコピーしてから書き換えてください
// （config.h は .gitignore 対象のため GitHub に公開されません）
// ============================================================

// 1. Wi-Fi 接続設定（パターンA: Windowsモバイルホットスポット 2.4GHz）
//    ※M5StickC Plus2は 2.4GHz帯のみ対応（5GHz帯は接続不可）
static const char* WIFI_SSID = "YOUR_HOTSPOT_SSID";
static const char* WIFI_PASS = "YOUR_HOTSPOT_PASSWORD";

// 2. PC / クラウドサーバー接続先
//    ・ローカルホットスポット時: SERVER_HOST = "192.168.137.1", SERVER_PORT = 8000, SERVER_USE_TLS = false
//    ・遠隔公開(Cloudflare Tunnel / Render等): SERVER_HOST = "xxxx.trycloudflare.com", SERVER_PORT = 443, SERVER_USE_TLS = true
static const char* SERVER_HOST = "192.168.137.1";
static const uint16_t SERVER_PORT = 8000;
static const char* SERVER_WS_PATH = "/ws/m5";
static const bool SERVER_USE_TLS = false;
static const char* SERVER_API_TOKEN = ""; // 遠隔公開時はサーバーの GEORING_API_TOKEN を設定

// デバイス識別名
static const char* DEVICE_ID = "m5-plus2";

// 3. GPS UART 設定
//    GPS_AUTO_DETECT = true の場合、Grove端子(G33/G32)や9600/115200bpsを
//    自動スキャンして NMEA 受信できる組み合わせに自動ロックします。
static const bool GPS_AUTO_DETECT = true;
static const int MANUAL_GPS_RX_PIN = 33;
static const int MANUAL_GPS_TX_PIN = 32;
static const uint32_t MANUAL_GPS_BAUD = 9600;

// 4. 動作パラメータ（省電力・転倒SOS含む）
static const uint32_t SEND_INTERVAL_MS = 1000;      // 移動時の座標送信間隔 (ms)
static const uint32_t IDLE_SEND_INTERVAL_MS = 5000; // 静止時の省電力送信間隔 (ms)
static const uint32_t SCREEN_SLEEP_MS = 30000;      // 無操作時の画面自動消灯 (ms)
static const uint8_t SPEAKER_VOLUME = 255;          // ブザー音量 (0〜255、255=最大)
static const int MIN_FIX_SATS = 3;
static const double MAX_VALID_HDOP = 10.0;
static const bool ENABLE_FALL_SOS = true;           // 内蔵6軸IMUによる転倒・強衝撃SOS検知
static const float FALL_IMPACT_G = 2.8f;            // 衝撃検知しきい値 (G)
static const char* SETUP_AP_SSID = "GeoRing-Setup"; // スマホ設定ポータル用AP名
