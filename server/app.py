from __future__ import annotations

import csv
import io
import json
import socket
import time
from datetime import datetime
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, PlainTextResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from geofence import (
    DEFAULT_HYSTERESIS_M,
    TrackerStore,
    evaluate_zones,
)

BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"
DEFAULT_DB_PATH = BASE_DIR / "data" / "tracker.db"


class ZoneCreateRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=60)
    lat: float = Field(..., ge=-90.0, le=90.0)
    lon: float = Field(..., ge=-180.0, le=180.0)
    radius_m: float = Field(..., ge=1.0, le=50000.0)
    enabled: bool = True


class ZoneUpdateRequest(BaseModel):
    name: Optional[str] = Field(default=None, min_length=1, max_length=60)
    lat: Optional[float] = Field(default=None, ge=-90.0, le=90.0)
    lon: Optional[float] = Field(default=None, ge=-180.0, le=180.0)
    radius_m: Optional[float] = Field(default=None, ge=1.0, le=50000.0)
    enabled: Optional[bool] = None


class BuzzerTestRequest(BaseModel):
    freq: int = Field(default=2400, ge=200, le=6000)
    duration_ms: int = Field(default=400, ge=50, le=3000)


class MuteRequest(BaseModel):
    muted: bool


class SimulatePositionRequest(BaseModel):
    lat: float = Field(..., ge=-90.0, le=90.0)
    lon: float = Field(..., ge=-180.0, le=180.0)
    sats: int = Field(default=9, ge=0, le=50)
    hdop: float = Field(default=0.9, ge=0.0, le=99.9)
    speed_kmh: float = Field(default=4.2, ge=0.0, le=300.0)
    device_id: str = "sim-m5"


def detect_local_ips() -> list[str]:
    ips: set[str] = set()
    try:
        hostname = socket.gethostname()
        for info in socket.getaddrinfo(hostname, None, socket.AF_INET):
            ip = info[4][0]
            if not ip.startswith("127."):
                ips.add(ip)
    except OSError:
        pass

    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("8.8.8.8", 80))
            ip = s.getsockname()[0]
            if not ip.startswith("127."):
                ips.add(ip)
    except OSError:
        pass

    ordered = sorted(ips, key=lambda x: (0 if x == "192.168.137.1" else 1, x))
    return ordered


class ConnectionHub:
    def __init__(self, store: TrackerStore):
        self.store = store
        self.m5_socket: Optional[WebSocket] = None
        self.ui_sockets: set[WebSocket] = set()
        self.device_state: dict = {
            "connected": False,
            "device_id": "m5-plus2",
            "fix": False,
            "lat": None,
            "lon": None,
            "sats": 0,
            "hdop": 99.9,
            "speed_kmh": 0.0,
            "battery": None,
            "uart": None,
            "muted": False,
            "in_zone": False,
            "nearest_zone_id": None,
            "nearest_zone_name": None,
            "nearest_distance_m": None,
            "matched_zone_ids": [],
            "last_seen_at": None,
            "simulated": False,
        }

    def build_zones_payload(self) -> dict:
        zones = self.store.list_zones()
        return {
            "type": "zones",
            "hysteresis_m": DEFAULT_HYSTERESIS_M,
            "zones": [z.to_dict() for z in zones],
        }

    def build_snapshot(self) -> dict:
        return {
            "type": "snapshot",
            "server_ips": detect_local_ips(),
            "hysteresis_m": DEFAULT_HYSTERESIS_M,
            "device": self.device_state,
            "zones": [z.to_dict() for z in self.store.list_zones()],
            "history": self.store.list_track_points(limit=500),
        }

    async def broadcast_ui(self, payload: dict) -> None:
        if not self.ui_sockets:
            return
        text = json.dumps(payload, ensure_ascii=False)
        stale: list[WebSocket] = []
        for ws in list(self.ui_sockets):
            try:
                await ws.send_text(text)
            except Exception:
                stale.append(ws)
        for ws in stale:
            self.ui_sockets.discard(ws)

    async def send_to_m5(self, payload: dict) -> bool:
        if self.m5_socket is None:
            return False
        try:
            await self.m5_socket.send_text(json.dumps(payload, ensure_ascii=False))
            return True
        except Exception:
            self.m5_socket = None
            self.device_state["connected"] = False
            await self.broadcast_ui({"type": "device", "device": self.device_state})
            return False

    async def sync_zones_everywhere(self) -> None:
        zones_payload = self.build_zones_payload()
        await self.send_to_m5(zones_payload)
        await self.broadcast_ui(zones_payload)

        # Re-evaluate current device position immediately when zones change
        lat = self.device_state.get("lat")
        lon = self.device_state.get("lon")
        if lat is not None and lon is not None and self.device_state.get("fix"):
            zones = self.store.list_zones()
            ev = evaluate_zones(
                lat=lat,
                lon=lon,
                zones=zones,
                currently_in_zone=bool(self.device_state.get("in_zone", False)),
            )
            self.device_state["in_zone"] = ev.in_zone
            self.device_state["nearest_zone_id"] = ev.nearest_zone_id
            self.device_state["nearest_zone_name"] = ev.nearest_zone_name
            self.device_state["nearest_distance_m"] = ev.nearest_distance_m
            self.device_state["matched_zone_ids"] = ev.matched_zone_ids
            await self.broadcast_ui({"type": "device", "device": self.device_state})

    async def handle_position_update(self, data: dict, simulated: bool = False) -> dict:
        now = int(time.time() * 1000)
        device_id = str(data.get("device_id") or "m5-plus2")
        fix = bool(data.get("fix", True))
        sats = int(data.get("sats", 0) or 0)
        hdop = float(data.get("hdop", 99.9) if data.get("hdop") is not None else 99.9)
        speed_kmh = float(data.get("speed_kmh", 0.0) or 0.0)

        self.device_state["device_id"] = device_id
        self.device_state["fix"] = fix
        self.device_state["sats"] = sats
        self.device_state["hdop"] = round(hdop, 2)
        self.device_state["speed_kmh"] = round(speed_kmh, 2)
        self.device_state["last_seen_at"] = now
        self.device_state["simulated"] = simulated

        if "battery" in data and data["battery"] is not None:
            self.device_state["battery"] = int(data["battery"])
        if "uart" in data and data["uart"] is not None:
            self.device_state["uart"] = str(data["uart"])
        if "muted" in data and data["muted"] is not None:
            self.device_state["muted"] = bool(data["muted"])

        recorded_point: Optional[dict] = None
        lat = data.get("lat")
        lon = data.get("lon")

        if fix and lat is not None and lon is not None:
            lat_f = float(lat)
            lon_f = float(lon)
            zones = self.store.list_zones()
            ev = evaluate_zones(
                lat=lat_f,
                lon=lon_f,
                zones=zones,
                currently_in_zone=bool(self.device_state.get("in_zone", False)),
            )

            self.device_state["lat"] = lat_f
            self.device_state["lon"] = lon_f
            self.device_state["in_zone"] = ev.in_zone
            self.device_state["nearest_zone_id"] = ev.nearest_zone_id
            self.device_state["nearest_zone_name"] = ev.nearest_zone_name
            self.device_state["nearest_distance_m"] = ev.nearest_distance_m
            self.device_state["matched_zone_ids"] = ev.matched_zone_ids

            recorded_point = self.store.add_track_point(
                device_id=device_id,
                lat=lat_f,
                lon=lon_f,
                sats=sats,
                hdop=hdop,
                speed_kmh=speed_kmh,
                in_zone=ev.in_zone,
                nearest_zone_name=ev.nearest_zone_name,
                nearest_distance_m=ev.nearest_distance_m,
                recorded_at=now,
            )

        await self.broadcast_ui(
            {
                "type": "position",
                "device": self.device_state,
                "point": recorded_point,
            }
        )
        return self.device_state


def create_app(db_path: Optional[Path] = None) -> FastAPI:
    store = TrackerStore(db_path or DEFAULT_DB_PATH)
    hub = ConnectionHub(store)

    app = FastAPI(title="M5StickC Plus2 GPS Geofence Server")
    app.state.store = store
    app.state.hub = hub

    if STATIC_DIR.exists():
        app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

    @app.get("/")
    async def root_page():
        index_file = STATIC_DIR / "index.html"
        if not index_file.exists():
            return PlainTextResponse("static/index.html not found", status_code=404)
        return FileResponse(str(index_file))

    @app.get("/api/status")
    async def get_status():
        return {
            "server_ips": detect_local_ips(),
            "device": hub.device_state,
            "zone_count": len(store.list_zones()),
        }

    @app.get("/api/zones")
    async def list_zones():
        return {"zones": [z.to_dict() for z in store.list_zones()]}

    @app.post("/api/zones", status_code=201)
    async def create_zone(req: ZoneCreateRequest):
        zone = store.create_zone(
            name=req.name,
            lat=req.lat,
            lon=req.lon,
            radius_m=req.radius_m,
            enabled=req.enabled,
        )
        await hub.sync_zones_everywhere()
        return {"zone": zone.to_dict()}

    @app.put("/api/zones/{zone_id}")
    async def update_zone(zone_id: int, req: ZoneUpdateRequest):
        zone = store.update_zone(
            zone_id=zone_id,
            name=req.name,
            lat=req.lat,
            lon=req.lon,
            radius_m=req.radius_m,
            enabled=req.enabled,
        )
        if zone is None:
            raise HTTPException(status_code=404, detail="Zone not found")
        await hub.sync_zones_everywhere()
        return {"zone": zone.to_dict()}

    @app.delete("/api/zones/{zone_id}")
    async def delete_zone(zone_id: int):
        deleted = store.delete_zone(zone_id)
        if not deleted:
            raise HTTPException(status_code=404, detail="Zone not found")
        await hub.sync_zones_everywhere()
        return {"deleted": True, "id": zone_id}

    @app.post("/api/buzzer/test")
    async def trigger_buzzer_test(req: BuzzerTestRequest):
        sent = await hub.send_to_m5(
            {
                "type": "buzzer_test",
                "freq": req.freq,
                "duration_ms": req.duration_ms,
            }
        )
        return {"sent": sent, "m5_connected": hub.device_state["connected"]}

    @app.post("/api/buzzer/mute")
    async def set_buzzer_mute(req: MuteRequest):
        hub.device_state["muted"] = req.muted
        sent = await hub.send_to_m5({"type": "mute", "muted": req.muted})
        await hub.broadcast_ui({"type": "device", "device": hub.device_state})
        return {"sent": sent, "muted": req.muted}

    @app.post("/api/simulate/position")
    async def simulate_position(req: SimulatePositionRequest):
        state = await hub.handle_position_update(
            {
                "device_id": req.device_id,
                "fix": True,
                "lat": req.lat,
                "lon": req.lon,
                "sats": req.sats,
                "hdop": req.hdop,
                "speed_kmh": req.speed_kmh,
            },
            simulated=True,
        )
        return {"device": state}

    @app.get("/api/history")
    async def get_history(limit: int = 500):
        return {"history": store.list_track_points(limit=min(max(limit, 1), 5000))}

    @app.delete("/api/history")
    async def clear_history():
        removed = store.clear_track_points()
        await hub.broadcast_ui({"type": "history_cleared"})
        return {"cleared": removed}

    @app.get("/api/history.csv")
    async def export_history_csv():
        points = store.list_track_points(limit=10000)
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(
            [
                "timestamp",
                "device_id",
                "lat",
                "lon",
                "sats",
                "hdop",
                "speed_kmh",
                "in_zone",
                "nearest_zone_name",
                "nearest_distance_m",
            ]
        )
        for p in points:
            dt_str = datetime.fromtimestamp(p["recorded_at"] / 1000.0).strftime(
                "%Y-%m-%d %H:%M:%S"
            )
            writer.writerow(
                [
                    dt_str,
                    p["device_id"],
                    f"{p['lat']:.7f}",
                    f"{p['lon']:.7f}",
                    p["sats"],
                    p["hdop"],
                    p["speed_kmh"],
                    "YES" if p["in_zone"] else "NO",
                    p["nearest_zone_name"] or "",
                    p["nearest_distance_m"] if p["nearest_distance_m"] is not None else "",
                ]
            )

        csv_bytes = ("\ufeff" + buf.getvalue()).encode("utf-8")
        return Response(
            content=csv_bytes,
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": 'attachment; filename="gps_history.csv"'},
        )

    @app.websocket("/ws/m5")
    async def ws_m5_endpoint(websocket: WebSocket):
        await websocket.accept()
        hub.m5_socket = websocket
        hub.device_state["connected"] = True
        hub.device_state["simulated"] = False
        hub.device_state["last_seen_at"] = int(time.time() * 1000)

        # Immediately sync circular zones to M5Stack upon connection
        await hub.send_to_m5(hub.build_zones_payload())
        await hub.broadcast_ui({"type": "device", "device": hub.device_state})

        try:
            while True:
                raw = await websocket.receive_text()
                try:
                    msg = json.loads(raw)
                except json.JSONDecodeError:
                    continue

                msg_type = msg.get("type")
                if msg_type == "pos":
                    state = await hub.handle_position_update(msg, simulated=False)
                    # Send lightweight server ack with authoritative zone status
                    await hub.send_to_m5(
                        {
                            "type": "ack",
                            "in_zone": state["in_zone"],
                            "nearest_distance_m": state["nearest_distance_m"],
                        }
                    )
                elif msg_type == "request_zones":
                    await hub.send_to_m5(hub.build_zones_payload())
                elif msg_type == "ping":
                    hub.device_state["last_seen_at"] = int(time.time() * 1000)
                    await hub.send_to_m5({"type": "pong"})
        except WebSocketDisconnect:
            pass
        finally:
            if hub.m5_socket is websocket:
                hub.m5_socket = None
                hub.device_state["connected"] = False
                await hub.broadcast_ui({"type": "device", "device": hub.device_state})

    @app.websocket("/ws/ui")
    async def ws_ui_endpoint(websocket: WebSocket):
        await websocket.accept()
        hub.ui_sockets.add(websocket)
        try:
            await websocket.send_text(json.dumps(hub.build_snapshot(), ensure_ascii=False))
            while True:
                # Keep connection alive; accept client pings
                await websocket.receive_text()
        except WebSocketDisconnect:
            pass
        finally:
            hub.ui_sockets.discard(websocket)

    return app


app = create_app()
