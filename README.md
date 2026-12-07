# M5StickC Plus2 屋外GPS リアルタイム管理＆円形ジオフェンスシステム

Windows PCをローカルサーバーにし、**M5StickC Plus2 + GPSユニット** と Wi-Fi（WebSocket）でリアルタイム通信するシステムです。
PC上の地図で設定した「円形範囲」に入ると、M5StickC Plus2の内蔵ブザーが鳴動します。

---

## フォルダ構成
- `start_server.bat` : ダブルクリックでPCサーバーを起動し、管理画面をブラウザで開きます
- `setup_firewall.bat` : Windowsファイアウォールの TCP 8000 番ポートを許可します（初回のみ管理者実行）
- `server/` : Python (FastAPI) サーバー・Leaflet地図管理画面・仮想M5シミュレーター
- `firmware/M5GpsTracker/` : Arduino IDE で M5StickC Plus2 へ書き込むスケッチ一式

---

## 今日（実機なし）でできる動作確認
1. `start_server.bat` をダブルクリックして管理画面（`http://localhost:8000`）を開く
2. 地図をクリックして「円形範囲」を1つ登録する
3. 左パネルの **「仮想GPS移動テスト」** を押し、地図の円の内側／外側をクリックすると、リアルタイム移動・距離計算・赤色アラートを確認できます
4. さらに実機と同じ WebSocket 経路を試す場合は、別ターミナルで以下を実行：
   ```powershell
   cd server
   .\.venv\Scripts\python.exe simulate_m5.py
   ```

---

## 明日の実機セットアップ手順（パターンA：Windowsモバイルホットスポット）

### 1. Windows PC 側の準備
1. **ファイアウォール許可（初回のみ）**
   - `setup_firewall.bat` を **右クリック →「管理者として実行」**
2. **Windows モバイルホットスポットをONにする**
   - Windows設定 →「ネットワークとインターネット」→「モバイル ホットスポット」
   - **ネットワーク帯域を必ず `2.4 GHz` に設定**（M5StickC Plus2 は 5GHz 非対応）
   - ネットワーク名（SSID）とパスワードをメモしておく
3. **`start_server.bat` をダブルクリック**
   - ブラウザ管理画面の「PCサーバー接続先」に `192.168.137.1:8000 (ホットスポット)` が表示されます。

### 2. Arduino IDE の準備と書き込み
1. **ボード設定**
   - ボードマネージャで `esp32` または `M5Stack` をインストール済みであることを確認
   - ツール → ボード → **`M5StickCPlus2`**（または `M5Stack` → `M5StickCPlus2`）を選択
   - M5StickC Plus2 を USB-C ケーブルでPCへ接続し、ツール → ポート → 認識された `COMx` を選択
2. **必要なライブラリ（ライブラリマネージャで4つ導入）**
   - `M5Unified`（by M5Stack）
   - `TinyGPSPlus`（by Mikal Hart）
   - `WebSockets`（by Markus Sattler）
   - `ArduinoJson`（by Benoit Blanchon / v7）
3. **`config.h` を用意して編集**
   - `firmware/M5GpsTracker/config.example.h` を同フォルダへ `config.h` としてコピー（既存ならそのまま編集）
   - `firmware/M5GpsTracker/M5GpsTracker.ino` を Arduino IDE で開き、`config.h` タブで以下の3行を書き換える：
     ```cpp
     static const char* WIFI_SSID = "ホットスポットのSSID";
     static const char* WIFI_PASS = "ホットスポットのパスワード";
     static const char* SERVER_HOST = "192.168.137.1";
     ```
4. **書き込みボタン（→）をクリックしてアップロード**

### 3. GPSケーブル＆屋外テストのポイント
- **GPSピン自動検出機能**：起動すると、Groveポート（`G33/G32`, `G32/G33`, `9600/115200bps`）および上部ヘッダ候補を5秒ごとに自動スキャンし、NMEAデータを受信できた設定に自動ロックします。
- 画面の `NMEA Chars:` が増えていれば、GPSとの配線・ボーレートは正常です！（室内では衛星を掴めず `GPS:WAIT` のままになりますが、窓際や屋外へ出ると数分以内に `GPS:FIX` になります）
- **M5StickC Plus2 本体のボタン操作**：
  - **正面の大きなM5ボタン (BtnA)**：ブザー ミュート ON/OFF
  - **側面ボタン (BtnB) 短押し**：ブザー鳴動テスト
  - **側面ボタン (BtnB) 長押し 1.5秒**：Wi-Fi / サーバー再接続
