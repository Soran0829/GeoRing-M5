from __future__ import annotations

import sys
from pathlib import Path

from fastapi.testclient import TestClient

SERVER_DIR = Path(__file__).resolve().parents[1]
if str(SERVER_DIR) not in sys.path:
    sys.path.insert(0, str(SERVER_DIR))

from app import create_app
from geofence import CircleZone, evaluate_zones, haversine_meters


def test_haversine_and_hysteresis() -> None:
    # Tokyo Station center
    center_lat, center_lon = 35.681236, 139.767125
    zone = CircleZone(
        id=1,
        name="Test Circle",
        lat=center_lat,
        lon=center_lon,
        radius_m=20.0,
        enabled=True,
        created_at=0,
    )

    # Inside (0m)
    ev_in = evaluate_zones(center_lat, center_lon, [zone], currently_in_zone=False, hysteresis_m=3.0)
    assert ev_in.in_zone is True
    assert ev_in.nearest_distance_m == 0.0

    # ~21.5m north (outside radius=20m, but inside radius+hysteresis=23m)
    # 1 deg lat ~= 111,195 m -> 21.5m ~= 0.0001933 deg
    lat_21m = center_lat + 0.0001933
    dist = haversine_meters(center_lat, center_lon, lat_21m, center_lon)
    assert 20.5 < dist < 22.5

    # Not previously in zone -> stays outside
    ev_enter = evaluate_zones(lat_21m, center_lon, [zone], currently_in_zone=False, hysteresis_m=3.0)
    assert ev_enter.in_zone is False

    # Previously in zone -> stays inside because of 3m hysteresis
    ev_stay = evaluate_zones(lat_21m, center_lon, [zone], currently_in_zone=True, hysteresis_m=3.0)
    assert ev_stay.in_zone is True

    # ~30m north -> exits cleanly
    lat_30m = center_lat + 0.00027
    ev_exit = evaluate_zones(lat_30m, center_lon, [zone], currently_in_zone=True, hysteresis_m=3.0)
    assert ev_exit.in_zone is False


def test_end_to_end_rest_and_websockets(tmp_path: Path) -> None:
    app = create_app(db_path=tmp_path / "test_tracker.db")
    client = TestClient(app)

    # 1. Create circular zone via REST
    res = client.post(
        "/api/zones",
        json={
            "name": "危険エリアA",
            "lat": 35.681236,
            "lon": 139.767125,
            "radius_m": 25.0,
            "enabled": True,
        },
    )
    assert res.status_code == 201
    zone_id = res.json()["zone"]["id"]

    # 2. Connect UI & M5Stack WebSockets
    with client.websocket_connect("/ws/ui") as ui_ws:
        snapshot = ui_ws.receive_json()
        assert snapshot["type"] == "snapshot"
        assert len(snapshot["zones"]) == 1

        with client.websocket_connect("/ws/m5") as m5_ws:
            # M5 immediately receives synced zones upon connecting
            initial_zones_msg = m5_ws.receive_json()
            assert initial_zones_msg["type"] == "zones"
            assert initial_zones_msg["zones"][0]["id"] == zone_id

            # UI receives online status update
            device_online = ui_ws.receive_json()
            assert device_online["type"] == "device"
            assert device_online["device"]["connected"] is True

            # M5 sends GPS position inside circular zone
            m5_ws.send_json(
                {
                    "type": "pos",
                    "device_id": "m5-plus2",
                    "fix": True,
                    "lat": 35.681240,
                    "lon": 139.767130,
                    "sats": 8,
                    "hdop": 1.1,
                    "speed_kmh": 3.5,
                    "battery": 92,
                    "uart": "G33/32 9600 OK",
                    "muted": False,
                }
            )

            # M5 gets ack with in_zone = True
            ack = m5_ws.receive_json()
            assert ack["type"] == "ack"
            assert ack["in_zone"] is True

            # UI receives real-time position update
            ui_pos = ui_ws.receive_json()
            assert ui_pos["type"] == "position"
            assert ui_pos["device"]["in_zone"] is True
            assert ui_pos["device"]["nearest_zone_name"] == "危険エリアA"
            assert ui_pos["point"] is not None

            # Trigger remote buzzer test from PC dashboard
            buzz_res = client.post("/api/buzzer/test", json={"freq": 2500, "duration_ms": 300})
            assert buzz_res.status_code == 200
            assert buzz_res.json()["sent"] is True

            buzz_cmd = m5_ws.receive_json()
            assert buzz_cmd["type"] == "buzzer_test"
            assert buzz_cmd["freq"] == 2500

    # 3. Verify CSV export contains logged point
    csv_res = client.get("/api/history.csv")
    assert csv_res.status_code == 200
    assert "危険エリアA" in csv_res.text
    assert "35.6812400" in csv_res.text
