# GeoRing-M5

**M5StickC Plus2 + GPSユニット** と **Windows PCローカルサーバー** を Wi-Fi（WebSocket）でリアルタイム連携させ、地図上に設定した**円形エリア（ジオフェンス）**へ侵入した際に内蔵ブザーで警告する屋外GPS位置管理システムです。

---

## 主な機能
- **リアルタイム位置管理**：PCブラウザ（OSM / 国土地理院標準・航空写真 / Esri）および Android アプリ（完全無料 `osmdroid`）で現在位置・軌跡をリアルタイム表示
- **円形ジオフェンス（侵入 / 離脱の両対応）**：エリアごとに「円の中に入ったら鳴る（侵入警告）」または「円の外に出たら鳴る（離脱・迷子防止警告）」を選択可能
- **PC不要のスマホ設定ポータル（`GeoRing-Setup`）**：M5本体の正面ボタン（BtnA）長押し 2.5秒（または押しながら起動）で Wi-Fi AP モードになり、スマホブラウザ（`http://192.168.4.1`）から Wi-Fi / サーバーURL / トークンを書き換えて NVS 保存可能
- **QRコード一発接続**：PC管理画面の「スマホ連携QRコードを表示」を Android アプリのカメラで読むだけで URL＋APIトークンを自動設定
- **内蔵6軸IMUによる転倒・強衝撃SOS検知**：強い衝撃（2.8G以上）＋静止を検知すると M5 が緊急サイレン鳴動し、PC＆スマホへ高優先度 SOS アラートを即時通知（BtnA またはアプリから解除可）
- **インテリジェント省電力モード**：無操作30秒で画面自動消灯（ボタン／アラートで即復帰）＋ IMU 静止判定で送信間隔を 1秒 → 5秒へ自動省電力化
- **ハイブリッド判定＆高音圧ブザー**：PC側だけでなく M5 本体でも Haversine 距離計算＋3mヒステリシス判定を実行し、通信断でも 4000Hz/3400Hz（音量最大）で確実に鳴動
- **GPS UART 自動検出＆オフライン同期**：Grove接続の配線・ボーレートを自動検出、通信断中は最大60点をリングバッファ保存して再接続時に一括送信

---

## 動作確認済み環境
- **マイコン**：M5StickC Plus2（ESP32-PICO-V3-02）
- **GPS**：M5Stack Unit GPS v1.1（AT6668 / Grove接続 G33・G32 / 115200bps）※ AT6558 (9600bps) にも自動対応
- **サーバーPC**：Windows 10 / 11 + Python 3.10+
- **書き込み環境**：Arduino IDE 2.x

---

## フォルダ構成
```text
GeoRing-M5/
├── start_server.bat              # ダブルクリックでPCサーバー起動＆管理画面を開く
├── setup_firewall.bat            # Windowsファイアウォール TCP 8000 許可（初回のみ管理者実行）
├── server/                       # FastAPI + WebSocket サーバー ＆ Leaflet 地図UI
│   ├── app.py                    # REST API / WebSocket (/ws/m5, /ws/ui)
│   ├── geofence.py               # Haversine距離計算・ヒステリシス判定・SQLite保存
│   ├── launch.py                 # 起動ランチャー（起動待機後にブラウザを自動オープン）
│   ├── simulate_m5.py            # 実機なしテスト用の仮想M5クライアント
│   └── static/                   # 管理画面 (index.html / style.css / app.js)
└── firmware/
    └── M5GpsTracker/
        ├── M5GpsTracker.ino      # M5StickC Plus2 本体スケッチ
        └── config.example.h      # Wi-Fi / サーバー設定テンプレート（コピーして config.h を作成）
```

---

## How to Use（使い方）

### 1. 初回セットアップ

#### Step 1: Windows PC 側の準備
1. **ファイアウォール許可（初回のみ）**
   - `setup_firewall.bat` を **右クリック →「管理者として実行」** し、TCP 8000 番ポートを許可します。
2. **Windows モバイルホットスポットを ON にする**
   - Windows設定 →「ネットワークとインターネット」→「モバイル ホットスポット」を ON にします。
   - **ネットワーク帯域を必ず `2.4 GHz` に設定**してください（ESP32 / M5StickC Plus2 は 5GHz 非対応）。
   - 途中で切れないよう、**「省電力（デバイス未接続時に自動オフ）」は OFF** 推奨です。
   - 表示されている **SSID** と **パスワード** を控えておきます。

#### Step 2: M5StickC Plus2 へのファームウェア書き込み（初回のみ）
1. Arduino IDE でボードパッケージ `M5Stack`（または `esp32`）を導入し、ボードに **`M5StickCPlus2`** を選択します。
2. ライブラリマネージャから以下 4 つをインストールします：
   - `M5Unified`（by M5Stack）
   - `TinyGPSPlus`（by Mikal Hart）
   - `WebSockets`（by Markus Sattler）
   - `ArduinoJson`（v7 / by Benoit Blanchon）
3. `firmware/M5GpsTracker/config.example.h` を同フォルダに **`config.h`** としてコピーし、Wi-Fi 情報を編集します：
   ```cpp
   static const char* WIFI_SSID = "ホットスポットのSSID";
   static const char* WIFI_PASS = "ホットスポットのパスワード";
   static const char* SERVER_HOST = "192.168.137.1"; // Windowsモバイルホットスポットの標準IP
   ```
   > `config.h` は `.gitignore` 対象のため、Git に誤って公開されません。
4. M5StickC Plus2 を USB-C で PC に接続し、ポート（`COMx`）を選んで書き込みます。

---

### 2. 日常の使い方（2回目以降）
1. Windows の **モバイルホットスポット（2.4GHz）を ON** にします。
2. **`start_server.bat`** をダブルクリックします（初回は Python 仮想環境と依存ライブラリを自動導入し、起動完了後にブラウザで `http://127.0.0.1:8000` が自動で開きます）。
3. M5StickC Plus2 の電源を入れます（USB-C を外したバッテリー駆動時は、電源ボタン約2秒長押しで起動／約6秒長押しで終了）。
4. 管理画面の右上が **「M5 オンライン」** になったら準備完了です！

---

### 3. 管理画面での操作
- **円形エリアの登録**：
  1. 「地図クリックで円を配置」が選択された状態で、地図上の中心にしたい場所をクリック
  2. エリア名と半径スライダー（5m〜500m）を調整
  3. **「＋ この円形範囲を登録してM5へ同期」** を押すと、即座に M5 へ送信されます（確認音が鳴ります）
- **地図レイヤー切替**：地図右上のレイヤーアイコンから「標準地図 (OSM)」「地理院地図 (標準)」「地理院 航空写真 (日本)」「Esri 航空写真」を切り替えられます。
- **遠隔テスト**：左パネルの「ブザーテスト鳴動」「M5ミュート」で無線疎通を確認できます。
- **ログ保存**：**「GPS履歴をCSVダウンロード」** から Excel で開ける UTF-8 BOM 形式の CSV を取得できます。

---

### 4. M5StickC Plus2 本体の画面表示とボタン操作
- **画面上部ステータスバー**：
  - 緑：`WS:OK MONITOR`（PCサーバー接続中・範囲外）
  - 赤：`!! IN ZONE !!`（円形エリア内に侵入中・ブザー鳴動）
  - 紺：`WiFi:CONNECTING` / `WS:WAIT`（接続待ち）
- **物理ボタン**：
  - **正面の大きな M5 ボタン（BtnA）短押し**：SOS発報中は **SOS解除** ／ 通常時は **ブザー ミュート ON / OFF**
  - **正面の大きな M5 ボタン（BtnA）長押し（2.5秒）または押しながら起動**：**スマホ設定ポータル（AP: `GeoRing-Setup` / `http://192.168.4.1`）を起動**
  - **側面ボタン（BtnB）短押し**：ブザー鳴動テスト（4000Hz）
  - **側面ボタン（BtnB）長押し（1.5秒）**：Wi-Fi / WebSocket 強制再接続

---

### 5. 実機なしでの動作確認（シミュレーター）
- **ブラウザ内テスト**：管理画面で「仮想GPS移動テスト」モードに切り替え、地図をクリックすると仮想 M5 が移動し、円の内外判定や赤色アラートを確認できます。
- **WebSocket シミュレーター**：サーバー起動中に別ターミナルで以下を実行すると、実機と同じ `/ws/m5` 経路で自動周回テストができます：
  ```powershell
  cd server
  .\.venv\Scripts\python.exe simulate_m5.py
  ```

---

### 6. トラブルシューティング
- **「M5 未接続」のまま変わらない**：
  - モバイルホットスポットが **2.4GHz** で ON になっているか確認してください。
  - `setup_firewall.bat` を管理者として実行済みか確認してください。
  - 管理画面「PCサーバー接続先」の IP と `config.h` の `SERVER_HOST` が一致しているか確認してください。
- **GPS が `GPS:WAIT` のまま測位しない**：
  - 画面の `UART: G33/32 115k OK` や `NMEA Chars:` が増えていれば配線は正常です。室内では衛星信号が届きにくいため、**窓際または空が開けた屋外**へ出して 1〜2 分ほど待ってください。

---

### セキュリティ上の注意
本サーバーはローカル／モバイルホットスポットでの個人利用を前提としており、認証なし・HTTP/WS で `0.0.0.0:8000` を待ち受けます。公共 Wi-Fi など不特定多数が利用するネットワーク上では起動しないでください。

---

## 遠隔監視モード ＆ Androidスマホアプリ（案3・完全無料）

PC と離れた場所から M5StickC Plus2 を監視・操作するための機能をすべて **0円・クレカ登録不要** で組み込んでいます。

### 構成要素
- **サーバー認証＆通知イベント**（`server/app.py`）：環境変数 `GEORING_API_TOKEN` による Bearer/Query トークン認証、複数デバイス管理、侵入/退出イベント（`zone_alert`）、オフライン一括同期（`pos_batch`）
- **無料HTTPS公開ランチャー**（`start_public_tunnel.bat` / `server/launch_public.py`）：`cloudflared`（Cloudflare Quick Tunnel・アカウント不要・無料）と連携し、トークン自動生成＋`https://` / `wss://` URL を即時発行
- **無料クラウド用設定**（`Dockerfile` / `render.yaml`）：Render Free 等へデプロイ可能
- **M5StickC Plus2 ファームウェア**：`SERVER_USE_TLS = true`（`wss://`）＋ `SERVER_API_TOKEN`＋通信断時のオフライン座標リングバッファ（最大60点）に対応
- **Androidスマホアプリ**（`android-app/`）：Kotlin + Jetpack Compose + **完全無料地図 `osmdroid`（OSM / 地理院地図）** + OkHttp WebSocket + バックグラウンド監視＆侵入アラート通知（Foreground Service、Firebase不要）

### 遠隔モードの起動手順（Cloudflare Quick Tunnel・0円）
1. （初回のみ）PowerShell で無料の `cloudflared` を導入：
   ```powershell
   winget install Cloudflare.cloudflared
   ```
2. `start_public_tunnel.bat` をダブルクリックすると、APIトークンと `https://xxxx.trycloudflare.com` URL、さらに M5 の `config.h` へ貼る設定値が自動表示されます。
3. Android アプリ右上の設定アイコンから **サーバーURL** と **APIトークン** を入力して保存し、通知アイコンを ON にすれば、離れた場所から地図監視・円形エリア編集・遠隔ブザー・侵入通知が使えます。
