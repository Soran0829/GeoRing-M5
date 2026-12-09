from __future__ import annotations

import csv
import io
import json
import os
import secrets
import socket
import time
from datetime import datetime
from pathlib import Path
from typing import Optional

from fastapi import Depends, FastAPI, HTTPException, Query, Request, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, PlainTextResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from geofence import (
    DEFAULT_HYSTERESIS_M,
    TrackerStore,
    evaluate_zones,
    normalize_zone_mode,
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
    mode: str = "enter"  # "enter" | "exit"


class ZoneUpdateRequest(BaseModel):
    name: Optional[str] = Field(default=None, min_length=1, max_length=60)
    lat: Optional[float] = Field(default=None, ge=-90.0, le=90.0)
    lon: Optional[float] = Field(default=None, ge=-180.0, le=180.0)
    radius_m: Optional[float] = Field(default=None, ge=1.0, le=50000.0)
    enabled: Optional[bool] = None
    mode: Optional[str] = None


class BuzzerTestRequest(BaseModel):
    freq: int = Field(default=4000, ge=200, le=6000)
    duration_ms: int = Field(default=400, ge=50, le=3000)
    device_id: Optional[str] = None


class MuteRequest(BaseModel):
    muted: bool
    device_id: Optional[str] = None


class SosAckRequest(BaseModel):
    device_id: Optional[str] = None


class SimulatePositionRequest(BaseModel):
    lat: float = Field(..., ge=-90.0, le=90.0)
    lon: float = Field(..., ge=-180.0, le=180.0)
    sats: int = Field(default=9, ge=0, le=50)
    hdop: float = Field(default=0.9, ge=0.0, le=99.9)
    speed_kmh: float = Field(default=4.2, ge=0.0, le=300.0)
    device_id: str = "sim-m5"


class SimulateSosRequest(BaseModel):
    reason: str = "fall"
    peak_g: float = 3.6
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


def _make_default_device(device_id: str = "m5-plus2") -> dict:
    return {
        "connected": False,
        "device_id": device_id,
        "fix": False,
        "lat": None,
        "lon": None,
        "sats": 0,
        "hdop": 99.9,
        "speed_kmh": 0.0,
        "battery": None,
        "uart": None,
        "muted": False,
        "power_save": False,
        "sos_active": False,
        "sos_reason": None,
        "sos_peak_g": None,
        "in_zone": False,
        "triggered_mode": None,
        "nearest_zone_id": None,
        "nearest_zone_name": None,
        "nearest_distance_m": None,
        "matched_zone_ids": [],
        "last_seen_at": None,
        "simulated": False,
    }


class ConnectionHub:
    def __init__(self, store: TrackerStore, api_token: Optional[str] = None):
        self.store = store
        self.api_token = api_token.strip() if api_token and api_token.strip() else None
        self.public_url: Optional[str] = None
        self.m5_sockets: dict[str, WebSocket] = {}
        self.ui_sockets: set[WebSocket] = set()
        self.devices: dict[str, dict] = {"m5-plus2": _make_default_device("m5-plus2")}
        self.primary_device_id: str = "m5-plus2"

    @property
    def device_state(self) -> dict:
        return self.devices.setdefault(
            self.primary_device_id, _make_default_device(self.primary_device_id)
        )

    def get_or_create_device(self, device_id: str) -> dict:
        did = device_id.strip() or "m5-plus2"
        if did not in self.devices:
            self.devices[did] = _make_default_device(did)
        self.primary_device_id = did
        return self.devices[did]

    def verify_token(self, provided: Optional[str]) -> bool:
        if not self.api_token:
            return True
        if not provided:
            return False
        return secrets.compare_digest(provided.strip(), self.api_token)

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
            "auth_required": self.api_token is not None,
            "public_url": self.public_url or os.environ.get("GEORING_PUBLIC_URL"),
            "server_ips": detect_local_ips(),
            "hysteresis_m": DEFAULT_HYSTERESIS_M,
            "device": self.device_state,
            "devices": list(self.devices.values()),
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

    async def send_to_m5(self, payload: dict, device_id: Optional[str] = None) -> bool:
        targets: list[tuple[str, WebSocket]]
        if device_id and device_id in self.m5_sockets:
            targets = [(device_id, self.m5_sockets[device_id])]
        else:
            targets = list(self.m5_sockets.items())

        if not targets:
            return False

        text = json.dumps(payload, ensure_ascii=False)
        any_sent = False
        stale_ids: list[str] = []

        for did, ws in targets:
            try:
                await ws.send_text(text)
                any_sent = True
            except Exception:
                stale_ids.append(did)

        for did in stale_ids:
            self.m5_sockets.pop(did, None)
            if did in self.devices:
                self.devices[did]["connected"] = False
        if stale_ids:
            await self.broadcast_ui(
                {
                    "type": "device",
                    "device": self.device_state,
                    "devices": list(self.devices.values()),
                }
            )
        return any_sent

    async def sync_zones_everywhere(self) -> None:
        zones_payload = self.build_zones_payload()
        await self.send_to_m5(zones_payload)
        await self.broadcast_ui(zones_payload)

        zones = self.store.list_zones()
        changed = False
        for dev in self.devices.values():
            lat = dev.get("lat")
            lon = dev.get("lon")
            if lat is not None and lon is not None and dev.get("fix"):
                prev_matched = set(dev.get("matched_zone_ids") or [])
                ev = evaluate_zones(
                    lat=lat,
                    lon=lon,
                    zones=zones,
                    currently_in_zone=bool(dev.get("in_zone", False)),
                    currently_matched_ids=prev_matched,
                )
                dev["in_zone"] = ev.in_zone
                dev["triggered_mode"] = ev.triggered_mode
                dev["nearest_zone_id"] = ev.nearest_zone_id
                dev["nearest_zone_name"] = ev.nearest_zone_name
                dev["nearest_distance_m"] = ev.nearest_distance_m
                dev["matched_zone_ids"] = ev.matched_zone_ids
                changed = True

        if changed:
            await self.broadcast_ui(
                {
                    "type": "device",
                    "device": self.device_state,
                    "devices": list(self.devices.values()),
                }
            )

    async def handle_position_update(self, data: dict, simulated: bool = False) -> dict:
        now = int(time.time() * 1000)
        device_id = str(data.get("device_id") or self.primary_device_id or "m5-plus2")
        dev = self.get_or_create_device(device_id)
        prev_in_zone = bool(dev.get("in_zone", False))
        prev_matched = set(dev.get("matched_zone_ids") or [])
        prev_zone_name = dev.get("nearest_zone_name")
        prev_mode = dev.get("triggered_mode")

        fix = bool(data.get("fix", True))
        sats = int(data.get("sats", 0) or 0)
        hdop = float(data.get("hdop", 99.9) if data.get("hdop") is not None else 99.9)
        speed_kmh = float(data.get("speed_kmh", 0.0) or 0.0)

        dev["fix"] = fix
        dev["sats"] = sats
        dev["hdop"] = round(hdop, 2)
        dev["speed_kmh"] = round(speed_kmh, 2)
        dev["last_seen_at"] = now
        dev["simulated"] = simulated

        if "battery" in data and data["battery"] is not None:
            dev["battery"] = int(data["battery"])
        if "uart" in data and data["uart"] is not None:
            dev["uart"] = str(data["uart"])
        if "muted" in data and data["muted"] is not None:
            dev["muted"] = bool(data["muted"])
        if "power_save" in data and data["power_save"] is not None:
            dev["power_save"] = bool(data["power_save"])
        if "sos_active" in data and data["sos_active"] is not None:
            dev["sos_active"] = bool(data["sos_active"])
            if not dev["sos_active"]:
                dev["sos_reason"] = None
                dev["sos_peak_g"] = None

        recorded_point: Optional[dict] = None
        alert_event: Optional[dict] = None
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
                currently_in_zone=prev_in_zone,
                currently_matched_ids=prev_matched,
            )

            dev["lat"] = lat_f
            dev["lon"] = lon_f
            dev["in_zone"] = ev.in_zone
            dev["triggered_mode"] = ev.triggered_mode
            dev["nearest_zone_id"] = ev.nearest_zone_id
            dev["nearest_zone_name"] = ev.nearest_zone_name
            dev["nearest_distance_m"] = ev.nearest_distance_m
            dev["matched_zone_ids"] = ev.matched_zone_ids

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

            if not prev_in_zone and ev.in_zone:
                alert_event = {
                    "type": "zone_alert",
                    "event": "exit_breach" if ev.triggered_mode == "exit" else "enter",
                    "mode": ev.triggered_mode or "enter",
                    "device_id": device_id,
                    "zone_id": ev.nearest_zone_id,
                    "zone_name": ev.nearest_zone_name or "エリア",
                    "distance_m": ev.nearest_distance_m,
                    "lat": lat_f,
                    "lon": lon_f,
                    "timestamp": now,
                }
            elif prev_in_zone and not ev.in_zone:
                alert_event = {
                    "type": "zone_alert",
                    "event": "cleared",
                    "mode": prev_mode or "enter",
                    "device_id": device_id,
                    "zone_id": ev.nearest_zone_id,
                    "zone_name": prev_zone_name or ev.nearest_zone_name or "エリア",
                    "distance_m": ev.nearest_distance_m,
                    "lat": lat_f,
                    "lon": lon_f,
                    "timestamp": now,
                }

        await self.broadcast_ui(
            {
                "type": "position",
                "device": dev,
                "devices": list(self.devices.values()),
                "point": recorded_point,
            }
        )

        if alert_event is not None:
            await self.broadcast_ui(alert_event)

        return dev

    async def handle_sos_event(self, data: dict) -> dict:
        now = int(time.time() * 1000)
        device_id = str(data.get("device_id") or self.primary_device_id or "m5-plus2")
        dev = self.get_or_create_device(device_id)

        active = bool(data.get("active", True))
        reason = str(data.get("reason") or "fall")
        peak_g = float(data.get("peak_g", 0.0) or 0.0)
        lat = data.get("lat") if data.get("lat") is not None else dev.get("lat")
        lon = data.get("lon") if data.get("lon") is not None else dev.get("lon")

        dev["sos_active"] = active
        dev["sos_reason"] = reason if active else None
        dev["sos_peak_g"] = round(peak_g, 2) if active else None
        dev["last_seen_at"] = now

        if active:
            self.store.record_sos_event(
                device_id=device_id,
                reason=reason,
                peak_g=peak_g,
                lat=float(lat) if lat is not None else None,
                lon=float(lon) if lon is not None else None,
                recorded_at=now,
            )

        payload = {
            "type": "sos_alert",
            "active": active,
            "device_id": device_id,
            "reason": reason,
            "peak_g": round(peak_g, 2),
            "lat": lat,
            "lon": lon,
            "timestamp": now,
        }
        await self.broadcast_ui(
            {
                "type": "device",
                "device": dev,
                "devices": list(self.devices.values()),
            }
        )
        await self.broadcast_ui(payload)
        return payload

    async def handle_batch_points(self, data: dict) -> int:
        device_id = str(data.get("device_id") or self.primary_device_id or "m5-plus2")
        points = data.get("points") or []
        if not isinstance(points, list):
            return 0

        zones = self.store.list_zones()
        saved = 0
        now_ms = int(time.time() * 1000)
        for item in points[:200]:
            if not isinstance(item, dict):
                continue
            lat = item.get("lat")
            lon = item.get("lon")
            if lat is None or lon is None:
                continue
            lat_f = float(lat)
            lon_f = float(lon)
            ev = evaluate_zones(lat=lat_f, lon=lon_f, zones=zones, currently_in_zone=False)
            age_ms = int(item.get("age_ms", 0) or 0)
            recorded_at = max(0, now_ms - max(0, age_ms))
            self.store.add_track_point(
                device_id=device_id,
                lat=lat_f,
                lon=lon_f,
                sats=int(item.get("sats", 0) or 0),
                hdop=float(item.get("hdop", 99.9) or 99.9),
                speed_kmh=float(item.get("speed_kmh", 0.0) or 0.0),
                in_zone=ev.in_zone,
                nearest_zone_name=ev.nearest_zone_name,
                nearest_distance_m=ev.nearest_distance_m,
                recorded_at=recorded_at,
            )
            saved += 1

        if saved > 0:
            await self.broadcast_ui(self.build_snapshot())
        return saved


def _extract_request_token(request: Request, token_query: Optional[str]) -> Optional[str]:
    if token_query:
        return token_query
    auth = request.headers.get("authorization") or ""
    if auth.lower().startswith("bearer "):
        return auth[7:].strip()
    return None


def _extract_ws_token(websocket: WebSocket) -> Optional[str]:
    token_q = websocket.query_params.get("token")
    if token_q:
        return token_q
    auth = websocket.headers.get("authorization") or ""
    if auth.lower().startswith("bearer "):
        return auth[7:].strip()
    return None


def create_app(
    db_path: Optional[Path] = None,
    api_token: Optional[str] = None,
) -> FastAPI:
    resolved_token = api_token if api_token is not None else os.environ.get("GEORING_API_TOKEN")
    store = TrackerStore(db_path or DEFAULT_DB_PATH)
    hub = ConnectionHub(store, api_token=resolved_token)

    app = FastAPI(title="GeoRing-M5 GPS Geofence Server")
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=False,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.state.store = store
    app.state.hub = hub

    if STATIC_DIR.exists():
        app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

    def require_auth(
        request: Request,
        token: Optional[str] = Query(default=None),
    ) -> None:
        provided = _extract_request_token(request, token)
        if not hub.verify_token(provided):
            raise HTTPException(status_code=401, detail="Invalid or missing API token")

    @app.get("/")
    async def root_page():
        index_file = STATIC_DIR / "index.html"
        if not index_file.exists():
            return PlainTextResponse("static/index.html not found", status_code=404)
        return FileResponse(str(index_file))

    @app.get("/health")
    async def health():
        return {
            "ok": True,
            "auth_required": hub.api_token is not None,
            "connected_devices": len(hub.m5_sockets),
        }

    @app.get("/api/status", dependencies=[Depends(require_auth)])
    async def get_status():
        return {
            "auth_required": hub.api_token is not None,
            "server_ips": detect_local_ips(),
            "device": hub.device_state,
            "devices": list(hub.devices.values()),
            "zone_count": len(store.list_zones()),
        }

    @app.get("/api/zones", dependencies=[Depends(require_auth)])
    async def list_zones():
        return {"zones": [z.to_dict() for z in store.list_zones()]}

    @app.post("/api/zones", status_code=201, dependencies=[Depends(require_auth)])
    async def create_zone(req: ZoneCreateRequest):
        zone = store.create_zone(
            name=req.name,
            lat=req.lat,
            lon=req.lon,
            radius_m=req.radius_m,
            enabled=req.enabled,
            mode=normalize_zone_mode(req.mode),
        )
        await hub.sync_zones_everywhere()
        return {"zone": zone.to_dict()}

    @app.put("/api/zones/{zone_id}", dependencies=[Depends(require_auth)])
    async def update_zone(zone_id: int, req: ZoneUpdateRequest):
        zone = store.update_zone(
            zone_id=zone_id,
            name=req.name,
            lat=req.lat,
            lon=req.lon,
            radius_m=req.radius_m,
            enabled=req.enabled,
            mode=req.mode,
        )
        if zone is None:
            raise HTTPException(status_code=404, detail="Zone not found")
        await hub.sync_zones_everywhere()
        return {"zone": zone.to_dict()}

    @app.delete("/api/zones/{zone_id}", dependencies=[Depends(require_auth)])
    async def delete_zone(zone_id: int):
        deleted = store.delete_zone(zone_id)
        if not deleted:
            raise HTTPException(status_code=404, detail="Zone not found")
        await hub.sync_zones_everywhere()
        return {"deleted": True, "id": zone_id}

    @app.post("/api/buzzer/test", dependencies=[Depends(require_auth)])
    async def trigger_buzzer_test(req: BuzzerTestRequest):
        sent = await hub.send_to_m5(
            {
                "type": "buzzer_test",
                "freq": req.freq,
                "duration_ms": req.duration_ms,
            },
            device_id=req.device_id,
        )
        return {"sent": sent, "m5_connected": len(hub.m5_sockets) > 0}

    @app.post("/api/buzzer/mute", dependencies=[Depends(require_auth)])
    async def set_buzzer_mute(req: MuteRequest):
        target_id = req.device_id or hub.primary_device_id
        dev = hub.get_or_create_device(target_id)
        dev["muted"] = req.muted
        sent = await hub.send_to_m5({"type": "mute", "muted": req.muted}, device_id=req.device_id)
        await hub.broadcast_ui(
            {
                "type": "device",
                "device": hub.device_state,
                "devices": list(hub.devices.values()),
            }
        )
        return {"sent": sent, "muted": req.muted}

    @app.post("/api/sos/clear", dependencies=[Depends(require_auth)])
    async def clear_sos(req: SosAckRequest):
        target_id = req.device_id or hub.primary_device_id
        dev = hub.get_or_create_device(target_id)
        dev["sos_active"] = False
        dev["sos_reason"] = None
        dev["sos_peak_g"] = None
        sent = await hub.send_to_m5({"type": "sos_clear"}, device_id=req.device_id)
        await hub.broadcast_ui(
            {
                "type": "sos_alert",
                "active": False,
                "device_id": target_id,
                "reason": "cleared",
                "peak_g": 0.0,
                "lat": dev.get("lat"),
                "lon": dev.get("lon"),
                "timestamp": int(time.time() * 1000),
            }
        )
        await hub.broadcast_ui(
            {
                "type": "device",
                "device": hub.device_state,
                "devices": list(hub.devices.values()),
            }
        )
        return {"cleared": True, "sent": sent}

    @app.post("/api/simulate/position", dependencies=[Depends(require_auth)])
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

    @app.post("/api/simulate/sos", dependencies=[Depends(require_auth)])
    async def simulate_sos(req: SimulateSosRequest):
        payload = await hub.handle_sos_event(
            {
                "device_id": req.device_id,
                "active": True,
                "reason": req.reason,
                "peak_g": req.peak_g,
            }
        )
        return {"sos": payload}

    @app.get("/api/history", dependencies=[Depends(require_auth)])
    async def get_history(limit: int = 500):
        return {"history": store.list_track_points(limit=min(max(limit, 1), 5000))}

    @app.delete("/api/history", dependencies=[Depends(require_auth)])
    async def clear_history():
        removed = store.clear_track_points()
        await hub.broadcast_ui({"type": "history_cleared"})
        return {"cleared": removed}

    @app.get("/api/history.csv", dependencies=[Depends(require_auth)])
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
        if not hub.verify_token(_extract_ws_token(websocket)):
            await websocket.close(code=4401, reason="Unauthorized")
            return

        await websocket.accept()
        device_id = websocket.query_params.get("device_id") or "m5-plus2"
        hub.m5_sockets[device_id] = websocket
        dev = hub.get_or_create_device(device_id)
        dev["connected"] = True
        dev["simulated"] = False
        dev["last_seen_at"] = int(time.time() * 1000)

        await hub.send_to_m5(hub.build_zones_payload(), device_id=device_id)
        await hub.broadcast_ui(
            {
                "type": "device",
                "device": hub.device_state,
                "devices": list(hub.devices.values()),
            }
        )

        try:
            while True:
                raw = await websocket.receive_text()
                try:
                    msg = json.loads(raw)
                except json.JSONDecodeError:
                    continue

                msg_type = msg.get("type")
                if msg_type == "pos":
                    reported_id = str(msg.get("device_id") or device_id)
                    if reported_id != device_id:
                        hub.m5_sockets.pop(device_id, None)
                        device_id = reported_id
                        hub.m5_sockets[device_id] = websocket
                        hub.get_or_create_device(device_id)["connected"] = True

                    state = await hub.handle_position_update(msg, simulated=False)
                    await hub.send_to_m5(
                        {
                            "type": "ack",
                            "in_zone": state["in_zone"],
                            "nearest_distance_m": state["nearest_distance_m"],
                        },
                        device_id=device_id,
                    )
                elif msg_type == "sos":
                    msg.setdefault("device_id", device_id)
                    sos_res = await hub.handle_sos_event(msg)
                    await hub.send_to_m5(
                        {"type": "sos_ack", "active": sos_res["active"]},
                        device_id=device_id,
                    )
                elif msg_type == "pos_batch":
                    saved = await hub.handle_batch_points(msg)
                    await hub.send_to_m5(
                        {"type": "batch_ack", "saved": saved},
                        device_id=device_id,
                    )
                elif msg_type == "request_zones":
                    await hub.send_to_m5(hub.build_zones_payload(), device_id=device_id)
                elif msg_type == "ping":
                    hub.get_or_create_device(device_id)["last_seen_at"] = int(time.time() * 1000)
                    await hub.send_to_m5({"type": "pong"}, device_id=device_id)
        except WebSocketDisconnect:
            pass
        finally:
            if hub.m5_sockets.get(device_id) is websocket:
                hub.m5_sockets.pop(device_id, None)
                if device_id in hub.devices:
                    hub.devices[device_id]["connected"] = False
                await hub.broadcast_ui(
                    {
                        "type": "device",
                        "device": hub.device_state,
                        "devices": list(hub.devices.values()),
                    }
                )

    @app.websocket("/ws/ui")
    async def ws_ui_endpoint(websocket: WebSocket):
        if not hub.verify_token(_extract_ws_token(websocket)):
            await websocket.close(code=4401, reason="Unauthorized")
            return

        await websocket.accept()
        hub.ui_sockets.add(websocket)
        try:
            await websocket.send_text(json.dumps(hub.build_snapshot(), ensure_ascii=False))
            while True:
                await websocket.receive_text()
        except WebSocketDisconnect:
            pass
        finally:
            hub.ui_sockets.discard(websocket)

    return app


app = create_app()
