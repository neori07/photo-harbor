"""光屿 · 本地照片库

一个完全离线的本地 Web 应用：扫描照片文件夹，按时间 / GPS 地点 /
关键词组织照片，并支持手动打标签、批量标记和搜索。

运行：python app.py
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import mimetypes
import os
import re
import socket
import subprocess
import sys
import threading
import traceback
import urllib.parse
import webbrowser
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from engine.ai_job import AIJob, AIJobBusy
from engine.db import connect, init_db, local_stamp, row_to_dict
from engine.folder_places import apply_to_folder, set_rule, subfolder_overview
from engine.groups import update_content_groups
from engine.keywords import normalize_tag, prune_artifact_tags
from engine.metadata import IMAGE_EXTENSIONS
from engine.places import consolidate_nearby_places, create_place, migrate_auto_place_names
from engine.scanner import SKIP_DIRS, ScanBusy, Scanner
from engine.settings import load_settings, save_settings
from engine.tags import attach_tag, upsert_tag
from engine.vision_model import check_service, model_available

APP_DIR = Path(__file__).resolve().parent
STATIC_DIR = APP_DIR / "static"
DEMO_DIR = APP_DIR / "demo_photos"
VERSION = "1.0.0"


def default_data_dir() -> Path:
    """数据目录：开发时跟随源码；打包成 exe 后默认放在 exe 旁，不可写则退到 LOCALAPPDATA。"""
    if not getattr(sys, "frozen", False):
        return APP_DIR / "data"

    portable = Path(sys.executable).resolve().parent / "data"
    try:
        portable.mkdir(parents=True, exist_ok=True)
        probe = portable / ".write_probe"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
        return portable
    except OSError:
        base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        fallback = Path(base) / "PhotoHarbor" / "data"
        fallback.mkdir(parents=True, exist_ok=True)
        return fallback


class ApiError(Exception):
    def __init__(self, message: str, status: int = 400) -> None:
        super().__init__(message)
        self.message = message
        self.status = status


class AppContext:
    def __init__(self, data_dir: Path) -> None:
        self.data_dir = data_dir.resolve()
        self.thumbs_dir = self.data_dir / "thumbs"
        self.db_path = self.data_dir / "photos.db"
        self.settings_path = self.data_dir / "settings.json"
        self.thumbs_dir.mkdir(parents=True, exist_ok=True)
        init_db(self.db_path)
        conn = connect(self.db_path)
        try:
            # 近邻地点合并、统一聚类半径，再补可读地名
            consolidate_nearby_places(conn)
            migrate_auto_place_names(conn)
            # 清理旧库里由“拷贝/已增强”等编辑痕迹词产生的自动标签（不动手动标签）
            prune_artifact_tags(conn)
        finally:
            conn.close()
        self.ai_job = AIJob(self.db_path, self.settings_path)
        self.scanner = Scanner(
            self.db_path, self.data_dir, self.thumbs_dir,
            on_scan_complete=self._auto_recognize_after_scan,
        )

    def _auto_recognize_after_scan(self, photo_ids: list[int]) -> dict[str, Any]:
        """扫描结束后自动识别新照片。服务不可用/任务占用时安全跳过，不影响扫描结果。"""
        ai = load_settings(self.settings_path)["ai"]
        if not ai.get("auto_recognize", True):
            return {"started": 0, "note": "自动识别已关闭"}
        if self.ai_job.snapshot()["running"]:
            return {"started": 0, "note": "已有识别任务进行中，自动识别已跳过"}
        host = str(ai.get("host") or "http://127.0.0.1:11434")
        model = str(ai.get("model") or "qwen3-vl:4b-instruct")
        status = check_service(host, timeout=3.0)
        if not status["online"]:
            return {"started": 0, "note": "Ollama 未连接，自动识别已跳过"}
        if not model_available(host, model, timeout=3.0):
            return {"started": 0, "note": f"模型「{model}」未就绪，自动识别已跳过"}
        # 与手动识别保持一致的上限，避免一次导入几万张时排队过久
        ids = list(dict.fromkeys(photo_ids))[:2000]
        try:
            self.ai_job.start(ids)
        except AIJobBusy:
            return {"started": 0, "note": "已有识别任务进行中，自动识别已跳过"}
        return {"started": len(ids)}

    def conn(self):
        return connect(self.db_path)

    def demo_path(self) -> Path | None:
        if DEMO_DIR.is_dir() and any(
            p.suffix.lower() in IMAGE_EXTENSIONS for p in DEMO_DIR.iterdir() if p.is_file()
        ):
            return DEMO_DIR
        return None

    def demo_available(self) -> bool:
        return self.demo_path() is not None


# ---------------------------------------------------------------------------
# 查询构造
# ---------------------------------------------------------------------------

SORTS = {
    "taken_desc": "p.taken_at DESC, p.id DESC",
    "taken_asc": "p.taken_at ASC, p.id ASC",
    "added_desc": "p.created_at DESC, p.id DESC",
    "name_asc": "p.filename COLLATE NOCASE ASC, p.id ASC",
    "rating_desc": "p.rating DESC, p.taken_at DESC",
    "size_desc": "p.size DESC",
}


def _escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _like(value: str) -> str:
    return f"%{_escape_like(value)}%"


def _tokenize_query(q: str) -> list[str]:
    return [a or b for a, b in re.findall(r'"([^"]*)"|(\S+)', q)]


def _valid_date(value: str) -> bool:
    try:
        datetime.strptime(value, "%Y-%m-%d")
        return True
    except ValueError:
        return False


def _date_range_for_period(year: str, month: str, day: str) -> tuple[str, str] | None:
    if day and _valid_date(day):
        start = datetime.strptime(day, "%Y-%m-%d")
        return start.strftime("%Y-%m-%dT00:00:00"), (start + timedelta(days=1)).strftime("%Y-%m-%dT00:00:00")
    if month and re.fullmatch(r"\d{4}-\d{2}", month):
        start = datetime.strptime(month + "-01", "%Y-%m-%d")
        end = (start.replace(day=28) + timedelta(days=4)).replace(day=1)
        return start.strftime("%Y-%m-%dT00:00:00"), end.strftime("%Y-%m-%dT00:00:00")
    if year and re.fullmatch(r"\d{4}", year):
        start = datetime(int(year), 1, 1)
        end = datetime(int(year) + 1, 1, 1)
        return start.strftime("%Y-%m-%dT00:00:00"), end.strftime("%Y-%m-%dT00:00:00")
    return None


def build_filters(params: dict[str, Any]) -> tuple[str, list[Any], str]:
    q = str(params.get("q") or "").strip()
    include_missing = bool(re.search(r"(^|\s)is:missing(\s|$)", q, re.IGNORECASE))
    where: list[str] = ["p.missing = ?"]
    args: list[Any] = [1 if include_missing else 0]

    period = _date_range_for_period(
        str(params.get("year") or ""), str(params.get("month") or ""), str(params.get("day") or "")
    )
    if period:
        where.append("p.taken_at >= ? AND p.taken_at < ?")
        args.extend(period)

    if params.get("folder_id"):
        try:
            folder_id = int(params["folder_id"])
        except (TypeError, ValueError):
            raise ApiError("folder_id 无效")
        where.append("p.folder_id = ?")
        args.append(folder_id)

    if str(params.get("favorite") or "") in ("1", "true", "True"):
        where.append("p.favorite = 1")

    if str(params.get("untagged") or "") in ("1", "true", "True"):
        where.append(
            "NOT EXISTS (SELECT 1 FROM photo_tags upt WHERE upt.photo_id = p.id AND upt.source = 'manual')"
        )
    if str(params.get("tagged") or "") in ("1", "true", "True"):
        where.append(
            "EXISTS (SELECT 1 FROM photo_tags tpt WHERE tpt.photo_id = p.id AND tpt.source = 'manual')"
        )
    if str(params.get("no_place") or "") in ("1", "true", "True"):
        where.append("p.place_id IS NULL")
    if str(params.get("grouped") or "") in ("1", "true", "True"):
        where.append("p.content_group_id IS NOT NULL")
    if params.get("group_id"):
        try:
            group_id = int(params["group_id"])
        except (TypeError, ValueError):
            raise ApiError("group_id 无效")
        where.append("p.content_group_id = ?")
        args.append(group_id)
    if params.get("rating_min"):
        try:
            rating = max(1, min(5, int(params["rating_min"])))
        except (TypeError, ValueError):
            raise ApiError("rating_min 无效")
        where.append("p.rating >= ?")
        args.append(rating)

    if params.get("place_id"):
        try:
            place_id = int(params["place_id"])
        except (TypeError, ValueError):
            raise ApiError("place_id 无效")
        where.append("p.place_id = ?")
        args.append(place_id)

    if params.get("camera"):
        where.append("(IFNULL(p.camera_model,'') LIKE ? ESCAPE '\\' OR IFNULL(p.camera_make,'') LIKE ? ESCAPE '\\')")
        args.extend([_like(str(params["camera"])), _like(str(params["camera"]))])

    if params.get("tag"):
        tag_name = normalize_tag(str(params["tag"]))
        if tag_name:
            where.append(
                "EXISTS (SELECT 1 FROM photo_tags fpt JOIN tags ft ON ft.id = fpt.tag_id "
                "WHERE fpt.photo_id = p.id AND ft.name = ? COLLATE NOCASE)"
            )
            args.append(tag_name)

    # 搜索框语法：tag:  place:  camera:  year:  month:  day:  is:fav / untagged / nogps / missing
    for token in _tokenize_query(q) if q else []:
        negative = token.startswith("-") and len(token) > 1
        body = token[1:] if negative else token
        prefix_match = re.match(r"^([a-zA-Z]+):(.*)$", body)
        if prefix_match:
            key, value = prefix_match.group(1).lower(), prefix_match.group(2).strip()
            if key == "tag" and value:
                names = [normalize_tag(v) for v in re.split(r"[,，]", value) if normalize_tag(v)]
                for name in names:
                    clause = (
                        "EXISTS (SELECT 1 FROM photo_tags spt JOIN tags st ON st.id = spt.tag_id "
                        "WHERE spt.photo_id = p.id AND st.name = ? COLLATE NOCASE)"
                    )
                    where.append(("NOT " if negative else "") + clause)
                    args.append(name)
                continue
            if key == "place" and value:
                if value in ("未设置", "无", "none", "null"):
                    where.append("p.place_id IS NULL")
                else:
                    where.append(("NOT " if negative else "") + "IFNULL(pl.name,'') LIKE ? ESCAPE '\\'")
                    args.append(_like(value))
                continue
            if key == "camera" and value:
                where.append(
                    ("NOT " if negative else "")
                    + "(IFNULL(p.camera_model,'') LIKE ? ESCAPE '\\' OR IFNULL(p.camera_make,'') LIKE ? ESCAPE '\\')"
                )
                args.extend([_like(value), _like(value)])
                continue
            if key in ("year", "month", "day") and value:
                token_period = _date_range_for_period(
                    value if key == "year" else "",
                    value if key == "month" else "",
                    value if key == "day" else "",
                )
                if token_period:
                    where.append(("NOT " if negative else "") + "(p.taken_at >= ? AND p.taken_at < ?)")
                    args.extend(token_period)
                continue
            if key == "group" and value:
                try:
                    group_id = int(value)
                except ValueError:
                    continue
                where.append(("NOT " if negative else "") + "p.content_group_id = ?")
                args.append(group_id)
                continue
            if key == "is" and value:
                flag = value.lower()
                if flag in ("grouped", "同组"):
                    where.append("p.content_group_id IS NOT NULL")
                elif flag in ("fav", "favorite", "收藏"):
                    where.append("p.favorite = 1")
                elif flag in ("untagged", "未标记"):
                    where.append(
                        "NOT EXISTS (SELECT 1 FROM photo_tags iupt WHERE iupt.photo_id = p.id AND iupt.source = 'manual')"
                    )
                elif flag in ("tagged", "已标记"):
                    where.append(
                        "EXISTS (SELECT 1 FROM photo_tags itpt WHERE itpt.photo_id = p.id AND itpt.source = 'manual')"
                    )
                elif flag in ("nogps", "无地点"):
                    where.append("p.gps_lat IS NULL")
                elif flag in ("missing", "丢失"):
                    pass  # 已在 include_missing 中处理
                continue

        term = body.strip()
        if not term:
            continue
        like = _like(term)
        clause = (
            "(p.filename LIKE ? ESCAPE '\\' OR p.rel_path LIKE ? ESCAPE '\\' OR p.note LIKE ? ESCAPE '\\' "
            "OR IFNULL(pl.name,'') LIKE ? ESCAPE '\\' OR IFNULL(p.camera_model,'') LIKE ? ESCAPE '\\' "
            "OR IFNULL(p.camera_make,'') LIKE ? ESCAPE '\\' "
            "OR EXISTS (SELECT 1 FROM photo_tags qpt JOIN tags qt ON qt.id = qpt.tag_id "
            "WHERE qpt.photo_id = p.id AND qt.name LIKE ? ESCAPE '\\'))"
        )
        where.append(("NOT " if negative else "") + clause)
        args.extend([like] * 7)

    sort = str(params.get("sort") or "taken_desc")
    order = SORTS.get(sort, SORTS["taken_desc"])
    return " AND ".join(where), args, order


def _tags_for_photos(conn, photo_ids: list[int]) -> dict[int, list[dict[str, Any]]]:
    if not photo_ids:
        return {}
    placeholders = ",".join("?" for _ in photo_ids)
    rows = conn.execute(
        f"""SELECT pt.photo_id, t.name, t.color, pt.source, pt.confidence
            FROM photo_tags pt JOIN tags t ON t.id = pt.tag_id
            WHERE pt.photo_id IN ({placeholders})
            ORDER BY CASE pt.source WHEN 'manual' THEN 0 WHEN 'folder' THEN 1 WHEN 'filename' THEN 2 WHEN 'ai' THEN 3 ELSE 4 END, t.name""",
        photo_ids,
    ).fetchall()
    result: dict[int, list[dict[str, Any]]] = {}
    for row in rows:
        result.setdefault(int(row["photo_id"]), []).append({
            "name": row["name"],
            "color": row["color"],
            "source": row["source"],
            "confidence": row["confidence"],
        })
    return result


def photo_item(row, tags: list[dict[str, Any]]) -> dict[str, Any]:
    thumb = None
    if row["thumb_name"]:
        thumb = f"/thumb/{row['thumb_name']}?v={int(float(row['mtime'] or 0))}"
    group = None
    try:
        group_count = int(row["group_count"] or 0)
        if row["content_group_id"] and group_count > 1:
            group = {"id": int(row["content_group_id"]), "count": group_count}
    except (KeyError, TypeError, ValueError):
        group = None
    return {
        "id": int(row["id"]),
        "filename": row["filename"],
        "rel_path": row["rel_path"],
        "thumb": thumb,
        "file_url": f"/api/photos/{int(row['id'])}/file",
        "taken_at": row["taken_at"],
        "taken_source": row["taken_source"],
        "camera": row["camera_model"] or row["camera_make"] or "",
        "width": row["width"],
        "height": row["height"],
        "size": row["size"],
        "favorite": bool(row["favorite"]),
        "rating": int(row["rating"] or 0),
        "place": (
            {"id": int(row["place_id"]), "name": row["place_name"]}
            if row["place_id"] and row["place_name"] else None
        ),
        "gps": (
            [row["gps_lat"], row["gps_lon"]]
            if row["gps_lat"] is not None and row["gps_lon"] is not None else None
        ),
        "tags": tags,
        "has_manual": any(tag["source"] == "manual" for tag in tags),
        "dominant": row["dominant_color"] or "#22262e",
        "group": group,
    }


PHOTO_SELECT = """
    SELECT p.*, pl.name AS place_name, cg.count AS group_count
    FROM photos p
    LEFT JOIN places pl ON pl.id = p.place_id
    LEFT JOIN content_groups cg ON cg.id = p.content_group_id
"""


def get_photo_detail(conn, photo_id: int) -> dict[str, Any]:
    row = conn.execute(PHOTO_SELECT + " WHERE p.id = ?", (photo_id,)).fetchone()
    if not row:
        raise ApiError("照片不存在", 404)
    folder = conn.execute("SELECT * FROM folders WHERE id = ?", (row["folder_id"],)).fetchone()
    place = None
    if row["place_id"]:
        place_row = conn.execute("SELECT * FROM places WHERE id = ?", (row["place_id"],)).fetchone()
        if place_row:
            place = dict(place_row)
            place["source"] = row["place_source"] if "place_source" in row.keys() else None
    item = photo_item(row, _tags_for_photos(conn, [photo_id]).get(photo_id, []))
    group = item.get("group")
    if group:
        members = conn.execute(
            """SELECT id, filename, width, height, size, thumb_name, mtime, taken_at
               FROM photos WHERE content_group_id = ? AND missing = 0
               ORDER BY (COALESCE(width,0) * COALESCE(height,0)) DESC, id""",
            (group["id"],),
        ).fetchall()
        group["members"] = [{
            "id": int(member["id"]),
            "filename": member["filename"],
            "width": member["width"],
            "height": member["height"],
            "size": member["size"],
            "taken_at": member["taken_at"],
            "thumb": (
                f"/thumb/{member['thumb_name']}?v={int(float(member['mtime'] or 0))}"
                if member["thumb_name"] else None
            ),
            "current": int(member["id"]) == photo_id,
        } for member in members]
        group["count"] = len(members)
        item["group"] = group
    ai_info = row_to_dict(row).get("ai_json") or {}
    if not isinstance(ai_info, dict):
        ai_info = {}
    item.update({
        "path": row["path"],
        "missing": bool(row["missing"]),
        "note": row["note"] or "",
        "exif": row_to_dict(row).get("exif_json") or {},
        "visual": row_to_dict(row).get("visual_json") or {},
        "ai": ai_info,
        "place": place,
        "tags": item["tags"],
        "folder": {"id": row["folder_id"], "name": folder["name"] if folder else "", "path": folder["path"] if folder else ""},
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    })
    return item


# ---------------------------------------------------------------------------
# 统计
# ---------------------------------------------------------------------------

def get_facets(conn) -> dict[str, Any]:
    total = conn.execute("SELECT COUNT(*) FROM photos WHERE missing = 0").fetchone()[0]
    total_all = conn.execute("SELECT COUNT(*) FROM photos").fetchone()[0]
    missing = conn.execute("SELECT COUNT(*) FROM photos WHERE missing = 1").fetchone()[0]
    size = conn.execute("SELECT COALESCE(SUM(size),0) FROM photos WHERE missing = 0").fetchone()[0]
    tagged = conn.execute(
        "SELECT COUNT(DISTINCT p.id) FROM photos p JOIN photo_tags pt ON pt.photo_id = p.id "
        "WHERE p.missing = 0 AND pt.source = 'manual'"
    ).fetchone()[0]
    favorites = conn.execute("SELECT COUNT(*) FROM photos WHERE missing = 0 AND favorite = 1").fetchone()[0]
    no_place = conn.execute("SELECT COUNT(*) FROM photos WHERE missing = 0 AND place_id IS NULL").fetchone()[0]
    grouped = conn.execute(
        "SELECT COUNT(*) FROM photos WHERE missing = 0 AND content_group_id IS NOT NULL"
    ).fetchone()[0]
    groups = conn.execute("SELECT COUNT(*) FROM content_groups WHERE count > 1").fetchone()[0]
    untagged = int(total) - int(tagged)
    date_row = conn.execute(
        "SELECT MIN(taken_at) AS min_date, MAX(taken_at) AS max_date FROM photos WHERE missing = 0"
    ).fetchone()
    folders = conn.execute("SELECT COUNT(*) FROM folders").fetchone()[0]
    places_count = conn.execute(
        "SELECT COUNT(DISTINCT place_id) FROM photos WHERE missing = 0 AND place_id IS NOT NULL"
    ).fetchone()[0]

    years: list[dict[str, Any]] = []
    year_map: dict[str, dict[str, Any]] = {}
    for row in conn.execute(
        """SELECT substr(taken_at,1,4) AS y, substr(taken_at,6,2) AS m, COUNT(*) AS c
           FROM photos WHERE missing = 0 AND taken_at IS NOT NULL AND length(taken_at) >= 7
           GROUP BY y, m ORDER BY y DESC, m DESC"""
    ).fetchall():
        y = str(row["y"])
        if y not in year_map:
            year_map[y] = {"value": y, "count": 0, "months": []}
            years.append(year_map[y])
        year_map[y]["count"] += int(row["c"])
        year_map[y]["months"].append({"value": f"{y}-{row['m']}", "count": int(row["c"])})

    places = []
    for row in conn.execute(
        """SELECT pl.*, COUNT(p.id) AS c FROM places pl
           LEFT JOIN photos p ON p.place_id = pl.id AND p.missing = 0
           GROUP BY pl.id ORDER BY c DESC, pl.name COLLATE NOCASE"""
    ).fetchall():
        places.append({
            "id": int(row["id"]), "name": row["name"], "count": int(row["c"]),
            "lat": row["lat"], "lon": row["lon"], "radius_m": row["radius_m"],
            "kind": row["kind"], "color": row["color"],
        })

    tags = []
    for row in conn.execute(
        """SELECT t.id, t.name, t.color, COUNT(p.id) AS c,
                  SUM(CASE WHEN pt.source = 'manual' AND p.id IS NOT NULL THEN 1 ELSE 0 END) AS manual_c
           FROM tags t
           LEFT JOIN photo_tags pt ON pt.tag_id = t.id
           LEFT JOIN photos p ON p.id = pt.photo_id AND p.missing = 0
           GROUP BY t.id ORDER BY c DESC, t.name COLLATE NOCASE LIMIT 500"""
    ).fetchall():
        tags.append({
            "id": int(row["id"]), "name": row["name"], "color": row["color"],
            "count": int(row["c"]), "manual": int(row["manual_c"] or 0),
        })

    cameras = []
    for row in conn.execute(
        """SELECT COALESCE(NULLIF(camera_model,''), camera_make) AS name, COUNT(*) AS c
           FROM photos WHERE missing = 0 AND COALESCE(NULLIF(camera_model,''), camera_make) <> ''
           GROUP BY name ORDER BY c DESC, name LIMIT 30"""
    ).fetchall():
        cameras.append({"name": row["name"], "count": int(row["c"])})

    return {
        "stats": {
            "photos": int(total),
            "photos_all": int(total_all),
            "missing": int(missing),
            "size": int(size),
            "tagged": int(tagged),
            "untagged": untagged,
            "favorites": int(favorites),
            "no_place": int(no_place),
            "grouped": int(grouped),
            "groups": int(groups),
            "folders": int(folders),
            "places": int(places_count),
            "date_min": date_row["min_date"],
            "date_max": date_row["max_date"],
        },
        "years": years,
        "places": places,
        "tags": tags,
        "cameras": cameras,
    }


def basic_stats(conn) -> dict[str, Any]:
    row = conn.execute(
        "SELECT COUNT(*) AS photos, COALESCE(SUM(size),0) AS size FROM photos WHERE missing = 0"
    ).fetchone()
    tagged = conn.execute(
        "SELECT COUNT(DISTINCT p.id) FROM photos p JOIN photo_tags pt ON pt.photo_id = p.id "
        "WHERE p.missing = 0 AND pt.source = 'manual'"
    ).fetchone()[0]
    places = conn.execute(
        "SELECT COUNT(DISTINCT place_id) FROM photos WHERE missing = 0 AND place_id IS NOT NULL"
    ).fetchone()[0]
    grouped = conn.execute(
        "SELECT COUNT(*) FROM photos WHERE missing = 0 AND content_group_id IS NOT NULL"
    ).fetchone()[0]
    group_count = conn.execute("SELECT COUNT(*) FROM content_groups WHERE count > 1").fetchone()[0]
    date_row = conn.execute(
        "SELECT MIN(taken_at) AS min_date, MAX(taken_at) AS max_date FROM photos WHERE missing = 0"
    ).fetchone()
    return {
        "photos": int(row["photos"]),
        "size": int(row["size"]),
        "tagged": int(tagged),
        "places": int(places),
        "grouped": int(grouped),
        "groups": int(group_count),
        "date_min": date_row["min_date"],
        "date_max": date_row["max_date"],
    }


def get_state(ctx: AppContext, conn) -> dict[str, Any]:
    tag_map: dict[int, list[dict[str, Any]]] = {}
    for row in conn.execute(
        """SELECT ft.folder_id, t.id, t.name, t.color
           FROM folder_tags ft JOIN tags t ON t.id = ft.tag_id
           ORDER BY t.name COLLATE NOCASE"""
    ).fetchall():
        tag_map.setdefault(int(row["folder_id"]), []).append({
            "id": int(row["id"]), "name": row["name"], "color": row["color"],
        })
    folder_place_counts = {
        int(row["folder_id"]): int(row["c"])
        for row in conn.execute(
            "SELECT folder_id, COUNT(*) AS c FROM folder_places GROUP BY folder_id"
        ).fetchall()
    }
    folders = []
    for row in conn.execute("SELECT * FROM folders ORDER BY added_at").fetchall():
        folders.append({
            "id": int(row["id"]), "path": row["path"], "name": row["name"],
            "photo_count": int(row["photo_count"] or 0), "last_scan_at": row["last_scan_at"],
            "tags": tag_map.get(int(row["id"]), []),
            "place_count": folder_place_counts.get(int(row["id"]), 0),
        })
    pictures = Path(os.path.expanduser("~")) / "Pictures"
    ai_settings = load_settings(ctx.settings_path)["ai"]
    ai_status = check_service(str(ai_settings.get("host") or ""), timeout=1.5)
    ai_status["model"] = str(ai_settings.get("model") or "")
    ai_status["model_ready"] = (
        ai_status["online"] and model_available(ai_settings.get("host", ""), ai_settings.get("model", ""), timeout=1.5)
    ) if ai_status["online"] else False
    # 把已保存的设置一并返回，设置弹窗才能真正显示上次保存的值
    ai_status.update({
        "host": str(ai_settings.get("host") or "http://127.0.0.1:11434"),
        "max_tags": ai_settings.get("max_tags", 5),
        "timeout": ai_settings.get("timeout", 180),
        "max_side": ai_settings.get("max_side", 1024),
        "auto_recognize": bool(ai_settings.get("auto_recognize", True)),
    })
    return {
        "app": {"name": "光屿", "en": "Photo Harbor", "version": VERSION},
        "ai": ai_status,
        "folders": folders,
        "stats": basic_stats(conn),
        "scan": ctx.scanner.snapshot(),
        "demo_available": ctx.demo_available(),
        "demo_path": str(ctx.demo_path()) if ctx.demo_available() else None,
        "suggested_path": str(pictures) if pictures.is_dir() else "",
        "data_dir": str(ctx.data_dir),
    }


# ---------------------------------------------------------------------------
# 文件夹与路径
# ---------------------------------------------------------------------------

def normalize_folder_path(raw: str) -> Path:
    text = os.path.expandvars(os.path.expanduser(str(raw or "").strip().strip('"')))
    if not text:
        raise ApiError("请输入文件夹路径")
    path = Path(text)
    try:
        path = path.resolve()
    except OSError as exc:
        raise ApiError(f"路径无效：{exc}") from exc
    if not path.is_dir():
        raise ApiError("文件夹不存在，请检查路径")
    return path


def check_folder_overlap(conn, path: Path, exclude_id: int | None = None,
                         rows: list | None = None) -> None:
    """只拒绝完全重复的路径；父子文件夹允许共存。

    照片归属由扫描器按「路径最具体」决定，因此总文件夹和子文件夹可以同时
    添加而不会重复索引同一张照片。
    """
    if rows is None:
        rows = conn.execute("SELECT id, path FROM folders").fetchall()
    for row in rows:
        if exclude_id is not None and int(row["id"]) == exclude_id:
            continue
        try:
            if Path(row["path"]).resolve() == path:
                raise ApiError("这个文件夹已经添加过了", 409)
        except OSError:
            continue


def _folder_has_images(path: Path) -> bool:
    """目录（含下级）里是否有受支持的图片。"""
    for root, dirs, names in os.walk(path):
        dirs[:] = [d for d in dirs if not d.startswith(".") and d.casefold() not in SKIP_DIRS]
        if any(os.path.splitext(name)[1].lower() in IMAGE_EXTENSIONS for name in names):
            return True
    return False


def split_folder_targets(path: Path) -> list[Path]:
    """含多个照片子文件夹的总文件夹，按一级子文件夹拆成多个照片库条目。

    根目录本身也有照片时额外保留根目录条目，避免这部分照片无法被扫描。
    """
    try:
        entries = sorted(path.iterdir(), key=lambda item: item.name.casefold())
    except OSError:
        return [path]
    children: list[Path] = []
    for entry in entries:
        if (not entry.is_dir() or entry.name.startswith(".")
                or entry.name.casefold() in SKIP_DIRS):
            continue
        if _folder_has_images(entry):
            children.append(entry.resolve())
    if not children:
        return [path]
    has_root_photos = any(
        item.is_file() and os.path.splitext(item.name)[1].lower() in IMAGE_EXTENSIONS
        for item in entries
    )
    return ([path, *children] if has_root_photos else children)


def add_folder(ctx: AppContext, raw_path: str) -> dict[str, Any]:
    path = normalize_folder_path(raw_path)
    targets = split_folder_targets(path)
    conn = ctx.conn()

    def folder_info(row, reused: bool) -> dict[str, Any]:
        return {
            "id": int(row["id"]), "path": row["path"], "name": row["name"],
            "photo_count": int(row["photo_count"] or 0), "reused": reused,
        }

    def result(folders: list[dict[str, Any]]) -> dict[str, Any]:
        # id/path/name 保留旧格式，前端逐文件夹调用仍兼容；ids 供一次扫描全部子文件夹
        first = folders[0]
        return {
            **first,
            "ids": [item["id"] for item in folders],
            "folders": folders,
            "expanded": len(folders) > 1,
        }

    try:
        rows = conn.execute("SELECT * FROM folders").fetchall()

        def same(row, target: Path) -> bool:
            try:
                return Path(row["path"]).resolve() == target
            except OSError:
                return False

        # 之前已经把这个总文件夹的子目录逐个导入过：再次选择总文件夹时直接复用
        if not any(same(row, path) for row in rows) and any(
            Path(row["path"]).resolve().is_relative_to(path) for row in rows
        ):
            matched: list = []
            for target in targets:
                row = next((r for r in rows if same(r, target)), None)
                if row is None:
                    break
                matched.append(row)
            else:
                return result([folder_info(row, True) for row in matched])

        folders: list[dict[str, Any]] = []
        new_targets: list[Path] = []
        for target in targets:
            exact = next((row for row in rows if same(row, target)), None)
            if exact is not None:
                folders.append(folder_info(exact, True))
                continue
            check_folder_overlap(conn, target, rows=rows)
            new_targets.append(target)
        for target in new_targets:
            name = target.name or str(target)
            cur = conn.execute(
                "INSERT INTO folders (path, name, added_at) VALUES (?,?,?)",
                (str(target), name, local_stamp()),
            )
            folders.append({
                "id": int(cur.lastrowid), "path": str(target), "name": name,
                "photo_count": 0, "reused": False,
            })
        order = {target: index for index, target in enumerate(targets)}
        folders.sort(key=lambda item: order.get(Path(item["path"]).resolve(), 999))
        conn.commit()
        return result(folders)
    finally:
        conn.close()


def folder_tag_list(conn, folder_id: int) -> list[dict[str, Any]]:
    return [dict(row) for row in conn.execute(
        """SELECT t.id, t.name, t.color FROM folder_tags ft
           JOIN tags t ON t.id = ft.tag_id WHERE ft.folder_id = ?
           ORDER BY t.name COLLATE NOCASE""",
        (folder_id,),
    ).fetchall()]


def update_folder_tags(ctx: AppContext, folder_id: int, add_tags: list[str],
                       remove_tags: list[str]) -> dict[str, Any]:
    """给整个文件夹设置关键词，并同步到现有照片；新扫描的照片会继承。"""
    conn = ctx.conn()
    try:
        folder = conn.execute("SELECT * FROM folders WHERE id = ?", (folder_id,)).fetchone()
        if not folder:
            raise ApiError("文件夹不存在", 404)
        photo_ids = [int(row["id"]) for row in conn.execute(
            "SELECT id FROM photos WHERE folder_id = ?", (folder_id,)
        ).fetchall()]
        touched: set[int] = set()
        try:
            conn.execute("BEGIN IMMEDIATE")
            for raw in add_tags:
                name = normalize_tag(str(raw))
                if not name:
                    continue
                tag_id = upsert_tag(conn, name)
                conn.execute(
                    "INSERT OR IGNORE INTO folder_tags (folder_id, tag_id, created_at) VALUES (?,?,?)",
                    (folder_id, tag_id, local_stamp()),
                )
                for photo_id in photo_ids:
                    attach_tag(conn, photo_id, tag_id, "folder", 0.8)
                    touched.add(photo_id)
            for raw in remove_tags:
                name = normalize_tag(str(raw))
                if not name:
                    continue
                tag = conn.execute("SELECT id FROM tags WHERE name = ?", (name,)).fetchone()
                if not tag:
                    continue
                conn.execute(
                    "DELETE FROM folder_tags WHERE folder_id = ? AND tag_id = ?",
                    (folder_id, int(tag["id"])),
                )
                if photo_ids:
                    placeholders = ",".join("?" for _ in photo_ids)
                    conn.execute(
                        f"DELETE FROM photo_tags WHERE tag_id = ? AND source = 'folder' "
                        f"AND photo_id IN ({placeholders})",
                        [int(tag["id"]), *photo_ids],
                    )
                    touched.update(photo_ids)
            conn.execute(
                "UPDATE folders SET photo_count = (SELECT COUNT(*) FROM photos "
                "WHERE folder_id = ? AND missing = 0) WHERE id = ?",
                (folder_id, folder_id),
            )
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        tags = folder_tag_list(conn, folder_id)
        return {
            "folder_id": folder_id,
            "tags": tags,
            "updated": len(touched),
        }
    finally:
        conn.close()


def _set_folder_place_handler(ctx: AppContext, folder_id: int, data: dict[str, Any]) -> dict[str, Any]:
    """给子文件夹设置/清除地点规则，并立即重算照片地点。

    两种用法：
    - 单条：`{"rel_dir": "...", "place_id": ...}`
    - 批量：`{"rules": [{"rel_dir": "...", "place_id": ...}, ...]}`
      一次事务内写入多条规则，再统一重算，适合"把多个子文件夹批量标为同一地点"。
    """
    conn = ctx.conn()
    try:
        folder = conn.execute("SELECT * FROM folders WHERE id = ?", (folder_id,)).fetchone()
        if not folder:
            raise ApiError("文件夹不存在", 404)

        def parse_place(value: Any) -> int | None:
            if value in (None, "", "none", "null"):
                return None
            try:
                return int(value)
            except (TypeError, ValueError):
                raise ApiError("place_id 无效")

        raw_rules = data.get("rules")
        if raw_rules is not None:
            if not isinstance(raw_rules, list) or not raw_rules:
                raise ApiError("规则列表为空")
            parsed: list[tuple[str, int | None]] = []
            for item in raw_rules:
                if not isinstance(item, dict) or "place_id" not in item:
                    raise ApiError("批量规则格式错误")
                parsed.append((str(item.get("rel_dir") or ""), parse_place(item.get("place_id"))))
        else:
            if "place_id" not in data:
                raise ApiError("缺少 place_id")
            parsed = [(str(data.get("rel_dir") or ""), parse_place(data.get("place_id")))]

        try:
            conn.execute("BEGIN IMMEDIATE")
            for rel_dir, place_id in parsed:
                set_rule(conn, folder_id, rel_dir, place_id)
            changed = apply_to_folder(conn, folder_id)
            conn.commit()
        except ValueError as exc:
            conn.rollback()
            raise ApiError(str(exc))
        except Exception:
            conn.rollback()
            raise
        return {
            "folder_id": folder_id,
            "rules": [{"rel_dir": d.replace("\\", "/").strip("/"), "place_id": p} for d, p in parsed],
            "updated": changed,
        }
    finally:
        conn.close()


def remove_folder(ctx: AppContext, folder_id: int) -> None:
    conn = ctx.conn()
    try:
        folder = conn.execute("SELECT * FROM folders WHERE id = ?", (folder_id,)).fetchone()
        if not folder:
            raise ApiError("文件夹不存在", 404)
        thumbs = conn.execute(
            "SELECT thumb_name FROM photos WHERE folder_id = ? AND thumb_name IS NOT NULL", (folder_id,)
        ).fetchall()
        conn.execute("DELETE FROM folders WHERE id = ?", (folder_id,))
        conn.execute(
            "DELETE FROM places WHERE id NOT IN (SELECT DISTINCT place_id FROM photos WHERE place_id IS NOT NULL)"
        )
        conn.commit()
        try:
            update_content_groups(conn, ctx.thumbs_dir)
        except Exception:
            pass
        for row in thumbs:
            try:
                (ctx.thumbs_dir / row["thumb_name"]).unlink(missing_ok=True)
            except OSError:
                pass
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# 导出
# ---------------------------------------------------------------------------

def export_rows(conn, params: dict[str, Any]) -> list[dict[str, Any]]:
    where, args, order = build_filters(params)
    rows = conn.execute(
        PHOTO_SELECT + f" WHERE {where} ORDER BY {order} LIMIT 200000", args
    ).fetchall()
    tag_map = _tags_for_photos(conn, [int(r["id"]) for r in rows])
    result = []
    for row in rows:
        try:
            ai_data = json.loads(row["ai_json"] or "{}") or {}
        except (TypeError, ValueError):
            ai_data = {}
        ai_desc = str(ai_data.get("description") or "") if isinstance(ai_data, dict) else ""
        ai_category = str(ai_data.get("category") or "") if isinstance(ai_data, dict) else ""
        result.append({
            "id": int(row["id"]),
            "filename": row["filename"],
            "path": row["path"],
            "rel_path": row["rel_path"],
            "taken_at": row["taken_at"],
            "taken_source": row["taken_source"],
            "place": row["place_name"] or "",
            "tags": "；".join(t["name"] for t in tag_map.get(int(row["id"]), [])),
            "manual_tags": "；".join(
                t["name"] for t in tag_map.get(int(row["id"]), []) if t["source"] == "manual"
            ),
            "ai_tags": "；".join(
                t["name"] for t in tag_map.get(int(row["id"]), []) if t["source"] == "ai"
            ),
            "ai_description": ai_desc,
            "ai_category": ai_category,
            "camera": row["camera_model"] or row["camera_make"] or "",
            "lens": row["lens"] or "",
            "width": row["width"],
            "height": row["height"],
            "size": row["size"],
            "favorite": int(row["favorite"] or 0),
            "rating": int(row["rating"] or 0),
            "note": row["note"] or "",
            "gps_lat": row["gps_lat"],
            "gps_lon": row["gps_lon"],
            "group_id": row["content_group_id"],
            "group_count": row["group_count"] or 1,
        })
    return result


# ---------------------------------------------------------------------------
# HTTP handler
# ---------------------------------------------------------------------------

class Handler(BaseHTTPRequestHandler):
    server_version = "Guangyu/1.0"
    protocol_version = "HTTP/1.1"

    @property
    def ctx(self) -> AppContext:
        return self.server.app_ctx  # type: ignore[attr-defined]

    def log_message(self, fmt: str, *args: Any) -> None:
        if args and str(args[0]).startswith(("4", "5")):
            sys.stderr.write("[%s] %s\n" % (self.log_date_time_string(), fmt % args))

    # -- helpers ---------------------------------------------------------
    def _send_json(self, payload: Any, status: int = 200) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _send_bytes(self, body: bytes, content_type: str, status: int = 200,
                    cache: str = "no-cache", extra: dict[str, str] | None = None) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", cache)
        self.send_header("X-Content-Type-Options", "nosniff")
        if extra:
            for key, value in extra.items():
                self.send_header(key, value)
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _error(self, message: str, status: int = 400) -> None:
        self._send_json({"error": message}, status)

    def _body(self) -> dict[str, Any]:
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            raise ApiError("请求长度无效")
        if length > 4 * 1024 * 1024:
            raise ApiError("请求体过大", 413)
        raw = self.rfile.read(length) if length else b"{}"
        try:
            data = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise ApiError("请求 JSON 格式错误")
        if not isinstance(data, dict):
            raise ApiError("请求体必须是 JSON 对象")
        return data

    def _params(self) -> dict[str, Any]:
        query = urllib.parse.urlparse(self.path).query
        return {key: values[-1] for key, values in urllib.parse.parse_qs(query).items()}

    def _serve_static(self, rel: str) -> None:
        rel = urllib.parse.unquote(rel).lstrip("/")
        if not rel or rel.endswith("/"):
            rel = "index.html"
        target = (STATIC_DIR / rel).resolve()
        try:
            target.relative_to(STATIC_DIR.resolve())
        except ValueError:
            self._error("Not found", 404)
            return
        if not target.is_file():
            self._error("Not found", 404)
            return
        content_type = mimetypes.guess_type(str(target))[0] or "application/octet-stream"
        if target.suffix == ".js":
            content_type = "text/javascript; charset=utf-8"
        elif target.suffix in (".html", ".css", ".svg"):
            content_type += "; charset=utf-8"
        try:
            body = target.read_bytes()
        except OSError:
            self._error("Not found", 404)
            return
        self._send_bytes(body, content_type, cache="no-cache")

    def _serve_thumb(self, name: str) -> None:
        if not re.fullmatch(r"[a-f0-9]{8,32}\.jpg", name):
            self._error("Not found", 404)
            return
        target = self.ctx.thumbs_dir / name
        if not target.is_file():
            self._error("Not found", 404)
            return
        self._send_bytes(
            target.read_bytes(), "image/jpeg", cache="public, max-age=3600",
        )

    def _serve_photo(self, photo_id: int) -> None:
        conn = self.ctx.conn()
        try:
            row = conn.execute("SELECT path, filename FROM photos WHERE id = ?", (photo_id,)).fetchone()
        finally:
            conn.close()
        if not row:
            self._error("照片不存在", 404)
            return
        path = Path(row["path"])
        if not path.is_file():
            self._error("原文件已丢失", 404)
            return
        content_type = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        try:
            size = path.stat().st_size
        except OSError:
            self._error("无法读取文件", 500)
            return
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(size))
        self.send_header("Cache-Control", "private, max-age=60")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        try:
            with path.open("rb") as fh:
                while True:
                    chunk = fh.read(256 * 1024)
                    if not chunk:
                        break
                    self.wfile.write(chunk)
        except (BrokenPipeError, ConnectionResetError):
            pass

    # -- GET -------------------------------------------------------------
    def do_GET(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        try:
            if path in ("/", "/index.html"):
                self._serve_static("index.html")
                return
            if path.startswith("/static/"):
                self._serve_static(path[len("/static/"):])
                return
            if path == "/favicon.svg":
                self._serve_static("favicon.svg")
                return
            if path.startswith("/thumb/"):
                self._serve_thumb(path[len("/thumb/"):])
                return
            if path == "/api/state":
                conn = self.ctx.conn()
                try:
                    self._send_json(get_state(self.ctx, conn))
                finally:
                    conn.close()
                return
            if path == "/api/facets":
                conn = self.ctx.conn()
                try:
                    self._send_json(get_facets(conn))
                finally:
                    conn.close()
                return
            if path == "/api/scan":
                self._send_json(self.ctx.scanner.snapshot())
                return
            if path == "/api/ai/job":
                self._send_json(self.ctx.ai_job.snapshot())
                return
            match = re.fullmatch(r"/api/folders/(\d+)/places", path)
            if match:
                conn = self.ctx.conn()
                try:
                    self._send_json({
                        "folder_id": int(match.group(1)),
                        "items": subfolder_overview(conn, int(match.group(1))),
                    })
                finally:
                    conn.close()
                return
            match = re.fullmatch(r"/api/folders/(\d+)/photo-ids", path)
            if match:
                conn = self.ctx.conn()
                try:
                    ids = [int(r["id"]) for r in conn.execute(
                        "SELECT id FROM photos WHERE folder_id = ? AND missing = 0 ORDER BY id",
                        (int(match.group(1)),),
                    ).fetchall()]
                finally:
                    conn.close()
                self._send_json({"ids": ids})
                return
            if path == "/api/photos":
                self._get_photos()
                return
            match = re.fullmatch(r"/api/photos/(\d+)", path)
            if match:
                conn = self.ctx.conn()
                try:
                    self._send_json(get_photo_detail(conn, int(match.group(1))))
                finally:
                    conn.close()
                return
            match = re.fullmatch(r"/api/photos/(\d+)/file", path)
            if match:
                self._serve_photo(int(match.group(1)))
                return
            if path == "/api/export":
                self._export()
                return
            self._error("Not found", 404)
        except ApiError as exc:
            self._error(exc.message, exc.status)
        except Exception as exc:
            traceback.print_exc()
            self._error(f"服务器错误：{exc}", 500)

    def _get_photos(self) -> None:
        params = self._params()
        where, args, order = build_filters(params)
        try:
            page = max(1, int(params.get("page") or 1))
            page_size = max(12, min(200, int(params.get("page_size") or 60)))
        except ValueError:
            raise ApiError("分页参数无效")
        conn = self.ctx.conn()
        try:
            total = int(conn.execute(
                f"SELECT COUNT(*) FROM photos p LEFT JOIN places pl ON pl.id = p.place_id WHERE {where}",
                args,
            ).fetchone()[0])
            rows = conn.execute(
                PHOTO_SELECT + f" WHERE {where} ORDER BY {order} LIMIT ? OFFSET ?",
                [*args, page_size, (page - 1) * page_size],
            ).fetchall()
            tags = _tags_for_photos(conn, [int(row["id"]) for row in rows])
            items = [photo_item(row, tags.get(int(row["id"]), [])) for row in rows]
        finally:
            conn.close()
        self._send_json({
            "items": items,
            "total": total,
            "page": page,
            "page_size": page_size,
            "has_more": page * page_size < total,
        })

    def _export(self) -> None:
        params = self._params()
        fmt = str(params.get("format") or "csv").lower()
        conn = self.ctx.conn()
        try:
            rows = export_rows(conn, params)
        finally:
            conn.close()
        if fmt == "json":
            body = json.dumps(rows, ensure_ascii=False, indent=2).encode("utf-8")
            self._send_bytes(
                body, "application/json; charset=utf-8", cache="no-store",
                extra={"Content-Disposition": 'attachment; filename="guangyu-export.json"'},
            )
            return
        output = io.StringIO()
        output.write("\ufeff")
        fields = [
            "filename", "path", "rel_path", "taken_at", "taken_source", "place", "tags",
            "manual_tags", "ai_tags", "ai_category", "ai_description",
            "camera", "lens", "width", "height", "size", "favorite",
            "rating", "note", "gps_lat", "gps_lon", "group_id", "group_count",
        ]
        writer = csv.DictWriter(output, fieldnames=fields, extrasaction="ignore", lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
        body = output.getvalue().encode("utf-8")
        self._send_bytes(
            body, "text/csv; charset=utf-8", cache="no-store",
            extra={"Content-Disposition": 'attachment; filename="guangyu-export.csv"'},
        )

    # -- POST ------------------------------------------------------------
    def do_POST(self) -> None:
        path = urllib.parse.urlparse(self.path).path
        try:
            if path == "/api/folders":
                data = self._body()
                self._send_json(add_folder(self.ctx, str(data.get("path") or "")), 201)
                return
            match = re.fullmatch(r"/api/folders/(\d+)/tags", path)
            if match:
                data = self._body()
                add_tags = data.get("add_tags") or []
                remove_tags = data.get("remove_tags") or []
                if not isinstance(add_tags, list) or not isinstance(remove_tags, list):
                    raise ApiError("标签格式错误")
                self._send_json(update_folder_tags(
                    self.ctx, int(match.group(1)), add_tags, remove_tags
                ))
                return
            match = re.fullmatch(r"/api/folders/(\d+)/places", path)
            if match:
                self._set_folder_place(int(match.group(1)))
                return
            if path == "/api/ai/recognize":
                data = self._body()
                ids = data.get("ids") or []
                if not isinstance(ids, list) or not ids:
                    raise ApiError("请选择需要识别的照片")
                try:
                    ids = list(dict.fromkeys(int(v) for v in ids))
                except (TypeError, ValueError):
                    raise ApiError("照片 id 无效")
                if len(ids) > 2000:
                    raise ApiError("一次最多识别 2000 张")
                conn = self.ctx.conn()
                try:
                    placeholders = ",".join("?" for _ in ids)
                    valid = [int(r["id"]) for r in conn.execute(
                        f"SELECT id FROM photos WHERE id IN ({placeholders})", ids
                    ).fetchall()]
                finally:
                    conn.close()
                if not valid:
                    raise ApiError("照片不存在", 404)
                try:
                    status = self.ctx.ai_job.start(valid)
                except AIJobBusy as exc:
                    raise ApiError(str(exc), 409)
                except ValueError as exc:
                    raise ApiError(str(exc))
                self._send_json(status, 202)
                return
            if path == "/api/ai/cancel":
                self._send_json(self.ctx.ai_job.cancel())
                return
            if path == "/api/ai/settings":
                data = self._body()
                allowed = {"host", "model", "timeout", "max_tags", "max_side", "provider", "auto_recognize"}
                patch = {key: data[key] for key in allowed if key in data}
                if "auto_recognize" in patch:
                    raw = patch["auto_recognize"]
                    patch["auto_recognize"] = (
                        raw if isinstance(raw, bool)
                        else str(raw).strip().lower() in ("1", "true", "yes", "on")
                    )
                if "timeout" in patch:
                    patch["timeout"] = max(10, min(600, int(patch["timeout"] or 180)))
                if "max_tags" in patch:
                    patch["max_tags"] = max(1, min(10, int(patch["max_tags"] or 5)))
                if "max_side" in patch:
                    patch["max_side"] = max(256, min(1536, int(patch["max_side"] or 768)))
                saved = save_settings(self.ctx.settings_path, {"ai": patch})
                self._send_json(saved["ai"])
                return
            if path == "/api/scan":
                data = self._body()
                conn = self.ctx.conn()
                try:
                    if data.get("folder_ids"):
                        ids = [int(v) for v in data["folder_ids"]]
                    elif data.get("folder_id"):
                        ids = [int(data["folder_id"])]
                    else:
                        ids = [int(r["id"]) for r in conn.execute("SELECT id FROM folders").fetchall()]
                    if not ids:
                        raise ApiError("还没有添加照片文件夹")
                finally:
                    conn.close()
                try:
                    status = self.ctx.scanner.start(ids)
                except ScanBusy as exc:
                    raise ApiError(str(exc), 409)
                self._send_json(status, 202)
                return
            if path == "/api/scan/cancel":
                self._send_json(self.ctx.scanner.cancel())
                return
            if path == "/api/pick-folder":
                self._send_json({"path": self._pick_folder()})
                return
            if path == "/api/photos/batch":
                self._batch_update()
                return
            match = re.fullmatch(r"/api/photos/(\d+)/open", path)
            if match:
                self._open_photo(int(match.group(1)), reveal=False)
                return
            match = re.fullmatch(r"/api/photos/(\d+)/reveal", path)
            if match:
                self._open_photo(int(match.group(1)), reveal=True)
                return
            if path == "/api/tags":
                data = self._body()
                name = normalize_tag(str(data.get("name") or ""))
                if not name:
                    raise ApiError("标签不能为空")
                conn = self.ctx.conn()
                try:
                    tag_id = upsert_tag(conn, name, data.get("color"))
                    conn.commit()
                    row = conn.execute("SELECT * FROM tags WHERE id = ?", (tag_id,)).fetchone()
                    self._send_json(dict(row), 201)
                finally:
                    conn.close()
                return
            if path == "/api/places":
                self._create_place()
                return
            if path == "/api/places/merge":
                self._merge_places()
                return
            self._error("Not found", 404)
        except ApiError as exc:
            self._error(exc.message, exc.status)
        except Exception as exc:
            traceback.print_exc()
            self._error(f"服务器错误：{exc}", 500)

    def _set_folder_place(self, folder_id: int) -> None:
        data = self._body()
        self._send_json(_set_folder_place_handler(self.ctx, folder_id, data))

    def _pick_folder(self) -> str:
        if getattr(sys, "frozen", False):
            # 打包后 sys.executable 是应用自身，而不是 Python 解释器；系统选择框走桌面窗口 API
            raise ApiError("桌面版请使用「浏览…」按钮选择文件夹")
        code = r"""
import tkinter as tk
from tkinter import filedialog
root = tk.Tk()
root.withdraw()
try:
    root.attributes('-topmost', True)
except Exception:
    pass
root.update()
path = filedialog.askdirectory(parent=root, title='选择照片文件夹', mustexist=True)
print(path or '')
root.destroy()
"""
        try:
            result = subprocess.run(
                [sys.executable, "-c", code],
                capture_output=True, text=True, encoding="utf-8", errors="replace",
                timeout=300, creationflags=0x08000000 if os.name == "nt" else 0,
            )
        except subprocess.TimeoutExpired:
            raise ApiError("选择文件夹超时", 408)
        except Exception as exc:
            raise ApiError(f"无法打开系统文件夹选择框：{exc}")
        selected = (result.stdout or "").strip()
        if result.returncode != 0 and not selected:
            raise ApiError("无法打开系统文件夹选择框，请直接粘贴路径")
        return selected

    def _open_photo(self, photo_id: int, reveal: bool) -> None:
        conn = self.ctx.conn()
        try:
            row = conn.execute("SELECT path FROM photos WHERE id = ?", (photo_id,)).fetchone()
        finally:
            conn.close()
        if not row:
            raise ApiError("照片不存在", 404)
        path = Path(row["path"])
        if not path.exists():
            raise ApiError("原文件已丢失", 404)
        try:
            if reveal:
                subprocess.Popen(["explorer", "/select,", str(path)])
            else:
                os.startfile(str(path))  # type: ignore[attr-defined]
        except Exception as exc:
            raise ApiError(f"无法打开文件：{exc}", 500)
        self._send_json({"ok": True})

    def _batch_update(self) -> None:
        data = self._body()
        ids = data.get("ids") or []
        if not isinstance(ids, list) or not ids:
            raise ApiError("请选择照片")
        try:
            ids = list(dict.fromkeys(int(v) for v in ids))
        except (TypeError, ValueError):
            raise ApiError("照片 id 无效")
        if len(ids) > 5000:
            raise ApiError("一次最多处理 5000 张")
        add_tags = data.get("add_tags") or []
        remove_tags = data.get("remove_tags") or []
        if not isinstance(add_tags, list) or not isinstance(remove_tags, list):
            raise ApiError("标签格式错误")
        place_present = "place_id" in data
        place_id = data.get("place_id")
        conn = self.ctx.conn()
        try:
            placeholders = ",".join("?" for _ in ids)
            existing = conn.execute(
                f"SELECT id FROM photos WHERE id IN ({placeholders})", ids
            ).fetchall()
            valid_ids = [int(r["id"]) for r in existing]
            if not valid_ids:
                raise ApiError("照片不存在", 404)
            if place_present and place_id is not None:
                place_row = conn.execute("SELECT id FROM places WHERE id = ?", (int(place_id),)).fetchone()
                if not place_row:
                    raise ApiError("地点不存在", 404)
            conn.execute("BEGIN IMMEDIATE")
            for raw in add_tags:
                name = normalize_tag(str(raw))
                if not name:
                    continue
                tag_id = upsert_tag(conn, name)
                for photo_id in valid_ids:
                    attach_tag(conn, photo_id, tag_id, "manual", None)
            for raw in remove_tags:
                name = normalize_tag(str(raw))
                if not name:
                    continue
                tag_row = conn.execute("SELECT id FROM tags WHERE name = ?", (name,)).fetchone()
                if tag_row:
                    conn.execute(
                        f"DELETE FROM photo_tags WHERE tag_id = ? AND photo_id IN ({','.join('?' for _ in valid_ids)})",
                        [int(tag_row["id"]), *valid_ids],
                    )
            sets = []
            args: list[Any] = []
            if place_present:
                sets.append("place_id = ?, place_source = ?")
                if place_id is None:
                    args.extend([None, None])
                else:
                    args.extend([int(place_id), "manual"])
            if "favorite" in data:
                sets.append("favorite = ?")
                args.append(1 if data.get("favorite") else 0)
            if "rating" in data:
                rating = max(0, min(5, int(data.get("rating") or 0)))
                sets.append("rating = ?")
                args.append(rating)
            if sets:
                sets.append("updated_at = ?")
                args.append(local_stamp())
                conn.execute(
                    f"UPDATE photos SET {', '.join(sets)} WHERE id IN ({','.join('?' for _ in valid_ids)})",
                    [*args, *valid_ids],
                )
            conn.commit()
        except ApiError:
            conn.rollback()
            raise
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()
        self._send_json({"updated": len(valid_ids)})

    def _create_place(self) -> None:
        data = self._body()
        name = str(data.get("name") or "").strip()
        if not name:
            raise ApiError("地点名称不能为空")
        lat = data.get("lat")
        lon = data.get("lon")
        try:
            lat = float(lat) if lat not in (None, "") else None
            lon = float(lon) if lon not in (None, "") else None
        except (TypeError, ValueError):
            raise ApiError("经纬度无效")
        if (lat is None) != (lon is None):
            raise ApiError("经纬度需要同时填写")
        radius = int(data.get("radius_m") or 300)
        assign_ids = data.get("assign_ids") or []
        conn = self.ctx.conn()
        try:
            conn.execute("BEGIN IMMEDIATE")
            place_id = create_place(
                conn, name, lat, lon, radius, "named" if lat is not None else "manual"
            )
            if assign_ids:
                ids = [int(v) for v in assign_ids]
                conn.execute(
                    f"UPDATE photos SET place_id = ?, place_source = 'manual', updated_at = ? "
                    f"WHERE id IN ({','.join('?' for _ in ids)})",
                    [place_id, local_stamp(), *ids],
                )
            conn.commit()
            row = conn.execute("SELECT * FROM places WHERE id = ?", (place_id,)).fetchone()
            self._send_json(dict(row), 201)
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _merge_places(self) -> None:
        data = self._body()
        try:
            source_id = int(data.get("source_id"))
            target_id = int(data.get("target_id"))
        except (TypeError, ValueError):
            raise ApiError("地点 id 无效")
        if source_id == target_id:
            raise ApiError("不能合并到自身")
        conn = self.ctx.conn()
        try:
            conn.execute("BEGIN IMMEDIATE")
            if not conn.execute("SELECT 1 FROM places WHERE id = ?", (target_id,)).fetchone():
                raise ApiError("目标地点不存在", 404)
            conn.execute(
                "UPDATE photos SET place_id = ?, place_source = 'manual', updated_at = ? WHERE place_id = ?",
                (target_id, local_stamp(), source_id),
            )
            conn.execute("DELETE FROM places WHERE id = ?", (source_id,))
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()
        self._send_json({"ok": True})

    # -- PATCH / DELETE --------------------------------------------------
    def do_PATCH(self) -> None:
        path = urllib.parse.urlparse(self.path).path
        try:
            match = re.fullmatch(r"/api/photos/(\d+)", path)
            if match:
                self._update_photo(int(match.group(1)))
                return
            match = re.fullmatch(r"/api/tags/(\d+)", path)
            if match:
                self._update_tag(int(match.group(1)))
                return
            match = re.fullmatch(r"/api/places/(\d+)", path)
            if match:
                self._update_place(int(match.group(1)))
                return
            self._error("Not found", 404)
        except ApiError as exc:
            self._error(exc.message, exc.status)
        except Exception as exc:
            traceback.print_exc()
            self._error(f"服务器错误：{exc}", 500)

    def _update_photo(self, photo_id: int) -> None:
        data = self._body()
        conn = self.ctx.conn()
        try:
            row = conn.execute("SELECT * FROM photos WHERE id = ?", (photo_id,)).fetchone()
            if not row:
                raise ApiError("照片不存在", 404)
            sets = []
            args: list[Any] = []
            if "favorite" in data:
                sets.append("favorite = ?")
                args.append(1 if data.get("favorite") else 0)
            if "rating" in data:
                sets.append("rating = ?")
                args.append(max(0, min(5, int(data.get("rating") or 0))))
            if "note" in data:
                sets.append("note = ?")
                args.append(str(data.get("note") or "")[:5000])
            if "taken_at" in data:
                raw = str(data.get("taken_at") or "").strip()
                if not raw:
                    raise ApiError("时间不能为空")
                try:
                    parsed = datetime.fromisoformat(raw)
                except ValueError:
                    raise ApiError("时间格式无效")
                sets.append("taken_at = ?, taken_source = ?")
                args.extend([parsed.strftime("%Y-%m-%dT%H:%M:%S"), "manual"])
            if "place_id" in data:
                place_id = data.get("place_id")
                if place_id is None:
                    sets.extend(["place_id = NULL", "place_source = NULL"])
                else:
                    if not conn.execute("SELECT 1 FROM places WHERE id = ?", (int(place_id),)).fetchone():
                        raise ApiError("地点不存在", 404)
                    sets.append("place_id = ?, place_source = ?")
                    args.extend([int(place_id), "manual"])
            if sets:
                sets.append("updated_at = ?")
                args.append(local_stamp())
                conn.execute(f"UPDATE photos SET {', '.join(sets)} WHERE id = ?", [*args, photo_id])
                conn.commit()
            self._send_json(get_photo_detail(conn, photo_id))
        finally:
            conn.close()

    def _update_tag(self, tag_id: int) -> None:
        data = self._body()
        conn = self.ctx.conn()
        try:
            tag = conn.execute("SELECT * FROM tags WHERE id = ?", (tag_id,)).fetchone()
            if not tag:
                raise ApiError("标签不存在", 404)
            new_name = normalize_tag(str(data.get("name"))) if "name" in data else None
            if new_name:
                existing = conn.execute("SELECT * FROM tags WHERE name = ? AND id <> ?", (new_name, tag_id)).fetchone()
                if existing:
                    conn.execute("BEGIN IMMEDIATE")
                    conn.execute(
                        "INSERT OR IGNORE INTO photo_tags (photo_id, tag_id, source, confidence) "
                        "SELECT photo_id, ?, source, confidence FROM photo_tags WHERE tag_id = ?",
                        (int(existing["id"]), tag_id),
                    )
                    conn.execute(
                        "INSERT OR IGNORE INTO folder_tags (folder_id, tag_id, created_at) "
                        "SELECT folder_id, ?, created_at FROM folder_tags WHERE tag_id = ?",
                        (int(existing["id"]), tag_id),
                    )
                    conn.execute("DELETE FROM tags WHERE id = ?", (tag_id,))
                    conn.commit()
                    self._send_json(dict(existing))
                    return
                conn.execute("UPDATE tags SET name = ? WHERE id = ?", (new_name, tag_id))
            if "color" in data:
                color = str(data.get("color") or "").strip()
                if color and not re.fullmatch(r"#[0-9a-fA-F]{6}", color):
                    raise ApiError("颜色格式无效")
                conn.execute("UPDATE tags SET color = ? WHERE id = ?", (color or None, tag_id))
            conn.commit()
            row = conn.execute("SELECT * FROM tags WHERE id = ?", (tag_id,)).fetchone()
            self._send_json(dict(row))
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _update_place(self, place_id: int) -> None:
        data = self._body()
        conn = self.ctx.conn()
        try:
            place = conn.execute("SELECT * FROM places WHERE id = ?", (place_id,)).fetchone()
            if not place:
                raise ApiError("地点不存在", 404)
            sets = []
            args: list[Any] = []
            if "name" in data:
                name = str(data.get("name") or "").strip()
                if not name:
                    raise ApiError("地点名称不能为空")
                sets.append("name = ?")
                args.append(name[:60])
            if "radius_m" in data:
                radius = max(30, min(100000, int(data.get("radius_m") or 300)))
                sets.append("radius_m = ?")
                args.append(radius)
            if "color" in data:
                color = str(data.get("color") or "").strip()
                if color and not re.fullmatch(r"#[0-9a-fA-F]{6}", color):
                    raise ApiError("颜色格式无效")
                sets.append("color = ?")
                args.append(color or None)
            if sets:
                sets.append("kind = ?")
                args.append("named" if place["lat"] is not None else "manual")
                conn.execute(f"UPDATE places SET {', '.join(sets)} WHERE id = ?", [*args, place_id])
                conn.commit()
            row = conn.execute("SELECT * FROM places WHERE id = ?", (place_id,)).fetchone()
            self._send_json(dict(row))
        finally:
            conn.close()

    def do_DELETE(self) -> None:
        path = urllib.parse.urlparse(self.path).path
        try:
            match = re.fullmatch(r"/api/folders/(\d+)", path)
            if match:
                remove_folder(self.ctx, int(match.group(1)))
                self._send_json({"ok": True})
                return
            match = re.fullmatch(r"/api/tags/(\d+)", path)
            if match:
                conn = self.ctx.conn()
                try:
                    conn.execute("DELETE FROM tags WHERE id = ?", (int(match.group(1)),))
                    conn.commit()
                finally:
                    conn.close()
                self._send_json({"ok": True})
                return
            match = re.fullmatch(r"/api/places/(\d+)", path)
            if match:
                conn = self.ctx.conn()
                try:
                    conn.execute("BEGIN IMMEDIATE")
                    conn.execute(
                        "UPDATE photos SET place_id = NULL, place_source = NULL WHERE place_id = ?",
                        (int(match.group(1)),),
                    )
                    conn.execute("DELETE FROM places WHERE id = ?", (int(match.group(1)),))
                    conn.commit()
                except Exception:
                    conn.rollback()
                    raise
                finally:
                    conn.close()
                self._send_json({"ok": True})
                return
            self._error("Not found", 404)
        except ApiError as exc:
            self._error(exc.message, exc.status)
        except Exception as exc:
            traceback.print_exc()
            self._error(f"服务器错误：{exc}", 500)


# ---------------------------------------------------------------------------
# 入口
# ---------------------------------------------------------------------------

class PhotoServer(ThreadingHTTPServer):
    """本地服务：忽略浏览器关闭 keep-alive 连接时产生的噪声异常。"""

    daemon_threads = True
    allow_reuse_address = True

    def handle_error(self, request, client_address) -> None:
        exc = sys.exc_info()[1]
        if isinstance(exc, (ConnectionResetError, ConnectionAbortedError, BrokenPipeError)):
            return
        super().handle_error(request, client_address)


def find_port(preferred: int) -> int:
    if preferred == 0:
        return 0
    for port in range(preferred, preferred + 30):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                sock.bind(("127.0.0.1", port))
                return port
            except OSError:
                continue
    raise SystemExit("找不到可用端口，请用 --port 指定")


def create_server(data_dir: Path | str | None = None, port: int = 0) -> tuple[PhotoServer, AppContext, int]:
    """创建本地服务与上下文，供命令行与桌面入口共用。"""
    ctx = AppContext(Path(data_dir).resolve() if data_dir else default_data_dir())
    actual_port = find_port(port)
    server = PhotoServer(("127.0.0.1", actual_port), Handler)
    server.app_ctx = ctx  # type: ignore[attr-defined]
    return server, ctx, server.server_address[1]


def main() -> None:
    parser = argparse.ArgumentParser(description="光屿 · 本地照片库")
    parser.add_argument("--port", type=int, default=8765, help="监听端口（默认 8765）")
    parser.add_argument("--data-dir", default=str(default_data_dir()), help="数据目录")
    parser.add_argument("--no-browser", action="store_true", help="不自动打开浏览器")
    args = parser.parse_args()

    server, ctx, actual_port = create_server(args.data_dir, args.port)
    url = f"http://127.0.0.1:{actual_port}/"

    print("")
    print("  光屿 · 本地照片库  Photo Harbor")
    print(f"  地址: {url}")
    print(f"  数据: {ctx.data_dir}")
    print("  按 Ctrl+C 停止")
    print("")
    if not args.no_browser:
        threading.Timer(0.8, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n正在停止…")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
