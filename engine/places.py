"""地点聚类：把 GPS 相近的照片归到同一个可命名地点。"""
from __future__ import annotations

import math
import sqlite3

from .db import local_stamp
from .gazetteer import nearest_city

PLACE_COLORS = ["#e9b872", "#7fd1b9", "#8ab4f8", "#e58f8f", "#b8a1e3", "#9ccf72"]
# 5 公里内的 GPS 照片归为同一个地点
DEFAULT_RADIUS_M = 5000
CLUSTER_RADIUS_M = DEFAULT_RADIUS_M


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
    # 先按经纬度包围盒筛一遍，再算精确距离。
    # 包围盒要能覆盖库里最大的地点半径（含用户手动设的大半径地点），否则 5km 聚类会漏匹配。
    max_radius = conn.execute(
        "SELECT COALESCE(MAX(radius_m), ?) FROM places WHERE lat IS NOT NULL AND lon IS NOT NULL",
        (CLUSTER_RADIUS_M,),
    ).fetchone()[0]
    span_deg = max(0.05, (float(max_radius) / 111000.0) * 1.1)
    dlat = span_deg
    dlon = span_deg / max(0.15, math.cos(math.radians(lat)))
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


def consolidate_nearby_places(conn: sqlite3.Connection,
                              radius_m: int = CLUSTER_RADIUS_M) -> int:
    """把 radius_m 内的重复地点合并为一个，实现“5km 内算同一地点”。

    规则：
    - 只处理有坐标的地点；无坐标的纯手动命名地点不参与。
    - 参与聚类的地点半径统一提升到 radius_m，保证后续扫描在 5km 内都能匹配到。
    - 按 id 升序贪心分簇：某地点与簇内任一 anchor 距离 <= radius_m 即归入该簇。
    - 每簇选锚点：优先 id 最小的 kind='manual' 手动地点，否则取 id 最小者。
      两个手动地点即使距离 < 5km 也分属不同簇（簇锚点一旦是手动点，不再被并入别的簇），
      尊重用户手动建立的地点。
    - 被合并地点的 photos / folder_places 引用重定向到锚点，再删除旧地点，
      避免 folder_places 的外键级联把文件夹地点规则一起删掉。
    - 返回被删除（合并掉）的地点数量；可安全重复执行。
    """
    rows = conn.execute(
        """SELECT id, name, lat, lon, radius_m, kind FROM places
           WHERE lat IS NOT NULL AND lon IS NOT NULL ORDER BY id"""
    ).fetchall()
    if not rows:
        return 0

    radius_m = max(30, int(radius_m))
    clusters: list[list[sqlite3.Row]] = []
    for row in rows:
        lat, lon = float(row["lat"]), float(row["lon"])
        # 手动地点始终是独立锚点：既不被并入别的簇，也不吞并别的手动地点
        if row["kind"] == "manual":
            clusters.append([row])
            continue
        # 同时靠近手动锚点和自动锚点时，优先归入手动地点（尊重用户命名）
        ordered = sorted(clusters, key=lambda cl: cl[0]["kind"] != "manual")
        for cluster in ordered:
            anchor = cluster[0]
            if haversine_m(lat, lon, float(anchor["lat"]), float(anchor["lon"])) <= radius_m:
                cluster.append(row)
                break
        else:
            clusters.append([row])

    removed = 0
    radius_updated = 0
    for cluster in clusters:
        manual = [item for item in cluster if item["kind"] == "manual"]
        anchor = (manual[0] if manual else cluster[0])
        # 统一半径到 5km，保证后续扫描在范围内都能命中该地点
        if int(anchor["radius_m"]) < radius_m:
            conn.execute("UPDATE places SET radius_m = ? WHERE id = ?", (radius_m, anchor["id"]))
            radius_updated += 1
        for item in cluster:
            if int(item["id"]) == int(anchor["id"]):
                continue
            old_id = int(item["id"])
            conn.execute("UPDATE photos SET place_id = ? WHERE place_id = ?", (anchor["id"], old_id))
            conn.execute(
                "UPDATE folder_places SET place_id = ? WHERE place_id = ?", (anchor["id"], old_id)
            )
            conn.execute("DELETE FROM places WHERE id = ?", (old_id,))
            removed += 1
    if removed or radius_updated:
        conn.commit()
    return removed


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
