"""地点聚类：把 GPS 相近的照片归到同一个可命名地点。"""
from __future__ import annotations

import math
import sqlite3

from .db import local_stamp
from .gazetteer import nearest_city

PLACE_COLORS = ["#e9b872", "#7fd1b9", "#8ab4f8", "#e58f8f", "#b8a1e3", "#9ccf72"]
DEFAULT_RADIUS_M = 300


def haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    radius = 6371000.0
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlambda = math.radians(lon2 - lon1)
    a = math.sin(dphi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlambda / 2) ** 2
    return 2 * radius * math.asin(min(1.0, math.sqrt(a)))


def _unique_name(conn: sqlite3.Connection, base: str, exclude_id: int | None = None) -> str:
    def exists(name: str) -> bool:
        if exclude_id is None:
            row = conn.execute("SELECT 1 FROM places WHERE name = ?", (name,)).fetchone()
        else:
            row = conn.execute(
                "SELECT 1 FROM places WHERE name = ? AND id <> ?", (name, exclude_id)
            ).fetchone()
        return row is not None

    if not exists(base):
        return base
    index = 2
    while exists(f"{base} · {index}"):
        index += 1
    return f"{base} · {index}"


def create_place(
    conn: sqlite3.Connection,
    name: str,
    lat: float | None = None,
    lon: float | None = None,
    radius_m: int = DEFAULT_RADIUS_M,
    kind: str = "manual",
) -> int:
    color = PLACE_COLORS[int(conn.execute("SELECT COUNT(*) FROM places").fetchone()[0]) % len(PLACE_COLORS)]
    name = _unique_name(conn, name.strip()) if name.strip() else _auto_place_name(conn)
    cur = conn.execute(
        "INSERT INTO places (name, lat, lon, radius_m, kind, color, created_at) VALUES (?,?,?,?,?,?,?)",
        (name, lat, lon, max(30, min(100000, int(radius_m))), kind, color, local_stamp()),
    )
    return int(cur.lastrowid)


def _auto_place_name(conn: sqlite3.Connection) -> str:
    count = int(conn.execute("SELECT COUNT(*) FROM places").fetchone()[0])
    for index in range(count + 1, count + 200):
        name = f"地点 {index:02d}"
        if not conn.execute("SELECT 1 FROM places WHERE name = ?", (name,)).fetchone():
            return name
    return f"地点 {count + 1:02d}"


def assign_place(conn: sqlite3.Connection, lat: float, lon: float) -> int:
    """返回照片应归属的地点 id；没有匹配就创建一个自动聚类。"""
    # 先按经纬度包围盒筛一遍，再算精确距离
    dlat = 0.02
    dlon = 0.02 / max(0.15, math.cos(math.radians(lat)))
    rows = conn.execute(
        """SELECT id, lat, lon, radius_m FROM places
           WHERE lat IS NOT NULL AND lon IS NOT NULL
             AND lat BETWEEN ? AND ? AND lon BETWEEN ? AND ?""",
        (lat - dlat, lat + dlat, lon - dlon, lon + dlon),
    ).fetchall()
    best_id = None
    best_distance = None
    for row in rows:
        distance = haversine_m(lat, lon, float(row["lat"]), float(row["lon"]))
        if distance <= int(row["radius_m"]) and (best_distance is None or distance < best_distance):
            best_id = int(row["id"])
            best_distance = distance
    if best_id is not None:
        return best_id
    city = nearest_city(lat, lon)
    if city:
        return create_place(
            conn,
            name=city,
            lat=round(lat, 6),
            lon=round(lon, 6),
            radius_m=DEFAULT_RADIUS_M,
            kind="gazetteer",
        )
    return create_place(
        conn,
        name=_auto_place_name(conn),
        lat=round(lat, 6),
        lon=round(lon, 6),
        radius_m=DEFAULT_RADIUS_M,
        kind="auto",
    )


def migrate_auto_place_names(conn: sqlite3.Connection) -> int:
    """把旧库里“地点 01”这类聚类按城市词典补上可读名称。"""
    changed = 0
    rows = conn.execute(
        "SELECT id, name, lat, lon FROM places WHERE lat IS NOT NULL AND lon IS NOT NULL"
    ).fetchall()
    for row in rows:
        city = nearest_city(float(row["lat"]), float(row["lon"]))
        if not city:
            continue
        if row["name"] == city or str(row["name"]).startswith(f"{city} · "):
            continue
        if not (str(row["name"]).startswith("地点 ") or row["name"] is None):
            continue
        name = _unique_name(conn, city, exclude_id=int(row["id"]))
        conn.execute(
            "UPDATE places SET name = ?, kind = 'gazetteer' WHERE id = ?", (name, int(row["id"]))
        )
        changed += 1
    if changed:
        conn.commit()
    return changed
