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

    ev_in = evaluate_zones(center_lat, center_lon, [zone], currently_in_zone=False, hysteresis_m=3.0)
    assert ev_in.in_zone is True
    assert ev_in.nearest_distance_m == 0.0

    lat_21m = center_lat + 0.0001933
    dist = haversine_meters(center_lat, center_lon, lat_21m, center_lon)
    assert 20.5 < dist < 22.5

    ev_enter = evaluate_zones(lat_21m, center_lon, [zone], currently_in_zone=False, hysteresis_m=3.0)
    assert ev_enter.in_zone is False

    ev_stay = evaluate_zones(lat_21m, center_lon, [zone], currently_in_zone=True, hysteresis_m=3.0)
    assert ev_stay.in_zone is True

    lat_30m = center_lat + 0.00027
    ev_exit = evaluate_zones(lat_30m, center_lon, [zone], currently_in_zone=True, hysteresis_m=3.0)
    assert ev_exit.in_zone is False


def test_end_to_end_rest_and_websockets(tmp_path: Path) -> None:
    app = create_app(db_path=tmp_path / "test_tracker.db", api_token="")
    client = TestClient(app)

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

    with client.websocket_connect("/ws/ui") as ui_ws:
        snapshot = ui_ws.receive_json()
        assert snapshot["type"] == "snapshot"
        assert len(snapshot["zones"]) == 1

        with client.websocket_connect("/ws/m5") as m5_ws:
            initial_zones_msg = m5_ws.receive_json()
            assert initial_zones_msg["type"] == "zones"
            assert initial_zones_msg["zones"][0]["id"] == zone_id

            device_online = ui_ws.receive_json()
            assert device_online["type"] == "device"
            assert device_online["device"]["connected"] is True

            # Enter circular zone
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
                    "uart": "G33/32 115k OK",
                    "muted": False,
                }
            )

            ack = m5_ws.receive_json()
            assert ack["type"] == "ack"
            assert ack["in_zone"] is True

            ui_pos = ui_ws.receive_json()
            assert ui_pos["type"] == "position"
            assert ui_pos["device"]["in_zone"] is True
            assert ui_pos["device"]["nearest_zone_name"] == "危険エリアA"

            # Zone alert event broadcast for smartphone notification
            alert = ui_ws.receive_json()
            assert alert["type"] == "zone_alert"
            assert alert["event"] == "enter"
            assert alert["zone_name"] == "危険エリアA"

            # Offline batch sync test
            m5_ws.send_json(
                {
                    "type": "pos_batch",
                    "device_id": "m5-plus2",
                    "points": [
                        {"lat": 35.681000, "lon": 139.767000, "sats": 9, "hdop": 1.0, "speed_kmh": 3.0, "age_ms": 5000},
                        {"lat": 35.681100, "lon": 139.767050, "sats": 9, "hdop": 1.0, "speed_kmh": 3.2, "age_ms": 2000},
                    ],
                }
            )
            batch_ack = m5_ws.receive_json()
            assert batch_ack["type"] == "batch_ack"
            assert batch_ack["saved"] == 2
            _snapshot_after_batch = ui_ws.receive_json()

            # Trigger remote buzzer test
            buzz_res = client.post("/api/buzzer/test", json={"freq": 4000, "duration_ms": 300})
            assert buzz_res.status_code == 200
            assert buzz_res.json()["sent"] is True

            buzz_cmd = m5_ws.receive_json()
            assert buzz_cmd["type"] == "buzzer_test"
            assert buzz_cmd["freq"] == 4000

    csv_res = client.get("/api/history.csv")
    assert csv_res.status_code == 200
    assert "危険エリアA" in csv_res.text
    assert "35.6812400" in csv_res.text


def test_token_authentication_for_remote_mode(tmp_path: Path) -> None:
    secret = "test-secret-token-999"
    app = create_app(db_path=tmp_path / "auth_tracker.db", api_token=secret)
    client = TestClient(app)

    # /health stays open for cloud health checks
    health = client.get("/health")
    assert health.status_code == 200
    assert health.json()["auth_required"] is True

    # REST API rejects missing / wrong token
    assert client.get("/api/status").status_code == 401
    assert client.get("/api/status", headers={"Authorization": "Bearer wrong"}).status_code == 401

    # REST API accepts valid Bearer token
    ok = client.get("/api/status", headers={"Authorization": f"Bearer {secret}"})
    assert ok.status_code == 200
    assert ok.json()["auth_required"] is True

    # WebSocket rejects unauthorized connection (4401)
    rejected = False
    try:
        with client.websocket_connect("/ws/ui?token=wrong") as ws:
            ws.receive_json()
    except Exception:
        rejected = True
    assert rejected is True

    # WebSocket succeeds with valid token
    with client.websocket_connect(f"/ws/ui?token={secret}") as ws:
        snap = ws.receive_json()
        assert snap["type"] == "snapshot"
        assert snap["auth_required"] is True


def test_exit_mode_geofence_and_imu_sos_alerts(tmp_path: Path) -> None:
    app = create_app(db_path=tmp_path / "exit_sos.db", api_token="")
    client = TestClient(app)

    # Create an EXIT (safe-zone / wander) circular fence of 20m radius
    res = client.post(
        "/api/zones",
        json={
            "name": "安全圏テスト",
            "lat": 35.681236,
            "lon": 139.767125,
            "radius_m": 20.0,
            "enabled": True,
            "mode": "exit",
        },
    )
    assert res.status_code == 201
    assert res.json()["zone"]["mode"] == "exit"

    with client.websocket_connect("/ws/ui") as ui_ws:
        _ = ui_ws.receive_json()  # snapshot
        with client.websocket_connect("/ws/m5") as m5_ws:
            _ = m5_ws.receive_json()  # initial zones
            _ = ui_ws.receive_json()  # device online

            # Inside safe zone -> no alert
            m5_ws.send_json(
                {
                    "type": "pos",
                    "device_id": "m5-plus2",
                    "fix": True,
                    "lat": 35.681236,
                    "lon": 139.767125,
                    "sats": 10,
                    "hdop": 1.0,
                    "power_save": True,
                }
            )
            ack_in = m5_ws.receive_json()
            assert ack_in["in_zone"] is False
            pos_in = ui_ws.receive_json()
            assert pos_in["device"]["power_save"] is True

            # Move 35m north (outside safe zone) -> EXIT BREACH alert!
            m5_ws.send_json(
                {
                    "type": "pos",
                    "device_id": "m5-plus2",
                    "fix": True,
                    "lat": 35.681550,
                    "lon": 139.767125,
                    "sats": 10,
                    "hdop": 1.0,
                    "power_save": False,
                }
            )
            ack_out = m5_ws.receive_json()
            assert ack_out["in_zone"] is True
            pos_out = ui_ws.receive_json()
            assert pos_out["device"]["triggered_mode"] == "exit"
            exit_alert = ui_ws.receive_json()
            assert exit_alert["type"] == "zone_alert"
            assert exit_alert["event"] == "exit_breach"

            # M5 triggers IMU Fall SOS
            m5_ws.send_json(
                {
                    "type": "sos",
                    "device_id": "m5-plus2",
                    "active": True,
                    "reason": "fall",
                    "peak_g": 3.7,
                }
            )
            sos_ack = m5_ws.receive_json()
            assert sos_ack["type"] == "sos_ack"
            assert sos_ack["active"] is True
            _dev_sos = ui_ws.receive_json()
            sos_msg = ui_ws.receive_json()
            assert sos_msg["type"] == "sos_alert"
            assert sos_msg["active"] is True
            assert sos_msg["peak_g"] == 3.7

            # Clear SOS remotely from PC/Android
            clr = client.post("/api/sos/clear", json={})
            assert clr.status_code == 200
            m5_clr = m5_ws.receive_json()
            assert m5_clr["type"] == "sos_clear"
            _ui_sos_clr = ui_ws.receive_json()
            _ui_dev_clr = ui_ws.receive_json()
