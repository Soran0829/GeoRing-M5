"""
実機なしで WebSocket (/ws/m5) 通信・円形範囲侵入・ブザーコマンド受信をテストできる
仮想 M5StickC Plus2 シミュレーター。

使い方:
  1. start_server.bat でサーバーを起動
  2. ブラウザ管理画面で円形エリアを1つ以上登録
  3. python simulate_m5.py を実行
"""
from __future__ import annotations

import asyncio
import json
import math
import sys
import websockets

WS_URL = "ws://127.0.0.1:8000/ws/m5"


async def run_simulator(ws_url: str) -> None:
    print(f"[SIM] Connecting to {ws_url} ...")
    async with websockets.connect(ws_url) as ws:
        print("[SIM] Connected! Waiting for zones...")
        zones: list[dict] = []
        muted = False

        async def receiver() -> None:
            nonlocal zones, muted
            async for raw in ws:
                msg = json.loads(raw)
                t = msg.get("type")
                if t == "zones":
                    zones = msg.get("zones", [])
                    print(f"[SIM <- SERVER] Synced {len(zones)} zone(s): {[z['name'] for z in zones]}")
                elif t == "buzzer_test":
                    print(f"[SIM <- SERVER] *** BUZZER TEST! freq={msg.get('freq')}Hz dur={msg.get('duration_ms')}ms ***")
                elif t == "mute":
                    muted = bool(msg.get("muted", False))
                    print(f"[SIM <- SERVER] Mute set to: {muted}")
                elif t == "ack":
                    if msg.get("in_zone") and not muted:
                        print(f"[SIM] !!! IN ZONE (dist={msg.get('nearest_distance_m')}m) -> BEEP! !!!")

        recv_task = asyncio.create_task(receiver())
        angle = 0.0
        try:
            while True:
                # Walk back and forth around first zone (or Tokyo Station fallback)
                if zones:
                    base_lat = zones[0]["lat"]
                    base_lon = zones[0]["lon"]
                    radius_deg = (zones[0]["radius_m"] * 1.6) / 111_320.0
                else:
                    base_lat = 35.681236
                    base_lon = 139.767125
                    radius_deg = 30.0 / 111_320.0

                lat = base_lat + math.sin(angle) * radius_deg
                lon = base_lon + math.cos(angle) * radius_deg * 0.6
                angle += 0.25

                payload = {
                    "type": "pos",
                    "device_id": "m5-plus2-sim",
                    "fix": True,
                    "lat": round(lat, 7),
                    "lon": round(lon, 7),
                    "sats": 9,
                    "hdop": 0.9,
                    "speed_kmh": 4.5,
                    "battery": 88,
                    "uart": "G33/32 9600 OK",
                    "muted": muted,
                }
                await ws.send(json.dumps(payload))
                await asyncio.sleep(1.0)
        finally:
            recv_task.cancel()


if __name__ == "__main__":
    url = sys.argv[1] if len(sys.argv) > 1 else WS_URL
    try:
        asyncio.run(run_simulator(url))
    except KeyboardInterrupt:
        print("\n[SIM] Stopped.")
