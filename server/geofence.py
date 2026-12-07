from __future__ import annotations

import math
import sqlite3
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Optional

EARTH_RADIUS_M = 6_371_000.0
DEFAULT_HYSTERESIS_M = 3.0


def haversine_meters(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great-circle distance in meters between two WGS84 coordinates."""
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    d_phi = math.radians(lat2 - lat1)
    d_lambda = math.radians(lon2 - lon1)

    a = (
        math.sin(d_phi / 2.0) ** 2
        + math.cos(phi1) * math.cos(phi2) * (math.sin(d_lambda / 2.0) ** 2)
    )
    c = 2.0 * math.atan2(math.sqrt(a), math.sqrt(max(0.0, 1.0 - a)))
    return EARTH_RADIUS_M * c


@dataclass
class CircleZone:
    id: int
    name: str
    lat: float
    lon: float
    radius_m: float
    enabled: bool
    created_at: int

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class GeofenceEvaluation:
    in_zone: bool
    nearest_zone_id: Optional[int]
    nearest_zone_name: Optional[str]
    nearest_distance_m: Optional[float]
    matched_zone_ids: list[int]


def evaluate_zones(
    lat: float,
    lon: float,
    zones: list[CircleZone],
    currently_in_zone: bool = False,
    hysteresis_m: float = DEFAULT_HYSTERESIS_M,
) -> GeofenceEvaluation:
    """
    Evaluate whether (lat, lon) is inside any enabled circular zone.
    Uses hysteresis to prevent rapid buzzer chatter near the circle boundary:
    - Enter when distance <= radius_m
    - Exit only when distance >= radius_m + hysteresis_m
    """
    enabled_zones = [z for z in zones if z.enabled]
    if not enabled_zones:
        return GeofenceEvaluation(
            in_zone=False,
            nearest_zone_id=None,
            nearest_zone_name=None,
            nearest_distance_m=None,
            matched_zone_ids=[],
        )

    nearest_zone: Optional[CircleZone] = None
    nearest_margin = float("inf")
    nearest_dist = float("inf")
    matched_ids: list[int] = []

    for zone in enabled_zones:
        dist = haversine_meters(lat, lon, zone.lat, zone.lon)
        margin = dist - zone.radius_m
        if margin < nearest_margin:
            nearest_margin = margin
            nearest_zone = zone
            nearest_dist = dist

        threshold = zone.radius_m + (hysteresis_m if currently_in_zone else 0.0)
        if dist <= threshold:
            matched_ids.append(zone.id)

    return GeofenceEvaluation(
        in_zone=len(matched_ids) > 0,
        nearest_zone_id=nearest_zone.id if nearest_zone else None,
        nearest_zone_name=nearest_zone.name if nearest_zone else None,
        nearest_distance_m=round(nearest_dist, 2) if nearest_zone else None,
        matched_zone_ids=matched_ids,
    )


class TrackerStore:
    """Lightweight SQLite store for circular geofence zones and GPS track history."""

    def __init__(self, db_path: Path):
        db_path.parent.mkdir(parents=True, exist_ok=True)
        self.db_path = db_path
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS zones (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT NOT NULL,
                    lat REAL NOT NULL,
                    lon REAL NOT NULL,
                    radius_m REAL NOT NULL,
                    enabled INTEGER NOT NULL DEFAULT 1,
                    created_at INTEGER NOT NULL
                );

                CREATE TABLE IF NOT EXISTS track_points (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    device_id TEXT NOT NULL,
                    lat REAL NOT NULL,
                    lon REAL NOT NULL,
                    sats INTEGER NOT NULL DEFAULT 0,
                    hdop REAL NOT NULL DEFAULT 99.9,
                    speed_kmh REAL NOT NULL DEFAULT 0.0,
                    in_zone INTEGER NOT NULL DEFAULT 0,
                    nearest_zone_name TEXT NULL,
                    nearest_distance_m REAL NULL,
                    recorded_at INTEGER NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_track_recorded_at
                    ON track_points(recorded_at DESC);
                """
            )

    def list_zones(self) -> list[CircleZone]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT id, name, lat, lon, radius_m, enabled, created_at FROM zones ORDER BY id ASC"
            ).fetchall()
        return [
            CircleZone(
                id=int(r["id"]),
                name=str(r["name"]),
                lat=float(r["lat"]),
                lon=float(r["lon"]),
                radius_m=float(r["radius_m"]),
                enabled=bool(r["enabled"]),
                created_at=int(r["created_at"]),
            )
            for r in rows
        ]

    def create_zone(
        self, name: str, lat: float, lon: float, radius_m: float, enabled: bool = True
    ) -> CircleZone:
        now = int(time.time() * 1000)
        with self._connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO zones (name, lat, lon, radius_m, enabled, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (name.strip(), lat, lon, radius_m, 1 if enabled else 0, now),
            )
            zone_id = int(cur.lastrowid)
        return CircleZone(
            id=zone_id,
            name=name.strip(),
            lat=lat,
            lon=lon,
            radius_m=radius_m,
            enabled=enabled,
            created_at=now,
        )

    def update_zone(
        self,
        zone_id: int,
        name: Optional[str] = None,
        lat: Optional[float] = None,
        lon: Optional[float] = None,
        radius_m: Optional[float] = None,
        enabled: Optional[bool] = None,
    ) -> Optional[CircleZone]:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT id, name, lat, lon, radius_m, enabled, created_at FROM zones WHERE id = ?",
                (zone_id,),
            ).fetchone()
            if row is None:
                return None

            new_name = name.strip() if name is not None else str(row["name"])
            new_lat = float(lat) if lat is not None else float(row["lat"])
            new_lon = float(lon) if lon is not None else float(row["lon"])
            new_radius = float(radius_m) if radius_m is not None else float(row["radius_m"])
            new_enabled = bool(enabled) if enabled is not None else bool(row["enabled"])

            conn.execute(
                """
                UPDATE zones
                SET name = ?, lat = ?, lon = ?, radius_m = ?, enabled = ?
                WHERE id = ?
                """,
                (new_name, new_lat, new_lon, new_radius, 1 if new_enabled else 0, zone_id),
            )
            return CircleZone(
                id=zone_id,
                name=new_name,
                lat=new_lat,
                lon=new_lon,
                radius_m=new_radius,
                enabled=new_enabled,
                created_at=int(row["created_at"]),
            )

    def delete_zone(self, zone_id: int) -> bool:
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM zones WHERE id = ?", (zone_id,))
            return cur.rowcount > 0

    def add_track_point(
        self,
        device_id: str,
        lat: float,
        lon: float,
        sats: int,
        hdop: float,
        speed_kmh: float,
        in_zone: bool,
        nearest_zone_name: Optional[str],
        nearest_distance_m: Optional[float],
        recorded_at: Optional[int] = None,
    ) -> dict:
        ts = recorded_at if recorded_at is not None else int(time.time() * 1000)
        with self._connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO track_points (
                    device_id, lat, lon, sats, hdop, speed_kmh,
                    in_zone, nearest_zone_name, nearest_distance_m, recorded_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    device_id,
                    lat,
                    lon,
                    sats,
                    hdop,
                    speed_kmh,
                    1 if in_zone else 0,
                    nearest_zone_name,
                    nearest_distance_m,
                    ts,
                ),
            )
            point_id = int(cur.lastrowid)

        return {
            "id": point_id,
            "device_id": device_id,
            "lat": lat,
            "lon": lon,
            "sats": sats,
            "hdop": hdop,
            "speed_kmh": speed_kmh,
            "in_zone": in_zone,
            "nearest_zone_name": nearest_zone_name,
            "nearest_distance_m": nearest_distance_m,
            "recorded_at": ts,
        }

    def list_track_points(self, limit: int = 500) -> list[dict]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT id, device_id, lat, lon, sats, hdop, speed_kmh,
                       in_zone, nearest_zone_name, nearest_distance_m, recorded_at
                FROM track_points
                ORDER BY recorded_at DESC, id DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()

        points = [
            {
                "id": int(r["id"]),
                "device_id": str(r["device_id"]),
                "lat": float(r["lat"]),
                "lon": float(r["lon"]),
                "sats": int(r["sats"]),
                "hdop": float(r["hdop"]),
                "speed_kmh": float(r["speed_kmh"]),
                "in_zone": bool(r["in_zone"]),
                "nearest_zone_name": r["nearest_zone_name"],
                "nearest_distance_m": r["nearest_distance_m"],
                "recorded_at": int(r["recorded_at"]),
            }
            for r in rows
        ]
        points.reverse()
        return points

    def clear_track_points(self) -> int:
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM track_points")
            return cur.rowcount
