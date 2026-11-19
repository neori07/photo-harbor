"""子文件夹地点规则。

一条规则 = (folder_id, rel_dir) -> place_id。rel_dir 是照片相对已添加文件夹
的目录部分，用 "/" 分隔（根目录用空字符串 ""）。

生效规则：
- 递归：给 "京都" 设地点，"京都/清水寺" 下的照片也继承；同时存在多条规则时
  取最长（最具体）匹配。
- 优先级：照片上手动设置的地点（place_source='manual'）最高，扫描不会覆盖；
  子文件夹地点次之；GPS 自动聚类最低。
- 应用时机：设置规则时立即重算该文件夹内所有非手动照片；扫描新照片时也按规则
  继承（见 scanner._assign_photo_place）。
"""
from __future__ import annotations

import sqlite3
from typing import Any

from .db import local_stamp
from .places import assign_place


def normalize_rel_dir(raw: str | None) -> str:
    """统一子目录写法：去首尾斜杠、反斜杠转正斜杠、根目录返回 ""。"""
    text = str(raw or "").strip().replace("\\", "/").strip("/")
    # 去掉 ./ 与重复的 //
    parts = [part for part in text.split("/") if part and part != "."]
    return "/".join(parts)


def set_rule(conn: sqlite3.Connection, folder_id: int, rel_dir: str,
             place_id: int | None) -> None:
    """新增/更新/删除一条子文件夹地点规则（place_id=None 表示删除规则）。"""
    rel_dir = normalize_rel_dir(rel_dir)
    if place_id is None:
        conn.execute(
            "DELETE FROM folder_places WHERE folder_id = ? AND rel_dir = ?",
            (folder_id, rel_dir),
        )
    else:
        row = conn.execute("SELECT 1 FROM places WHERE id = ?", (int(place_id),)).fetchone()
        if not row:
            raise ValueError("地点不存在")
        conn.execute(
            "INSERT INTO folder_places (folder_id, rel_dir, place_id, created_at) "
            "VALUES (?,?,?,?) ON CONFLICT(folder_id, rel_dir) "
            "DO UPDATE SET place_id = excluded.place_id, created_at = excluded.created_at",
            (folder_id, rel_dir, int(place_id), local_stamp()),
        )


def rules_for_folder(conn: sqlite3.Connection, folder_id: int) -> dict[str, int]:
    return {
        str(row["rel_dir"]): int(row["place_id"])
        for row in conn.execute(
            "SELECT rel_dir, place_id FROM folder_places WHERE folder_id = ?", (folder_id,)
        ).fetchall()
    }


def match_place(rules: dict[str, int], rel_dir: str) -> int | None:
    """最长前缀匹配：rel_dir 本身或其祖先命中规则，取路径最深的一条。"""
    rel_dir = normalize_rel_dir(rel_dir)
    candidates: list[tuple[int, int]] = []
    for rule_dir, place_id in rules.items():
        rule_dir = normalize_rel_dir(rule_dir)
        # 空 rel_dir = 整个根文件夹，匹配所有子目录（长度 0，恒为最短匹配）
        if not rule_dir or rule_dir == rel_dir or rel_dir.startswith(rule_dir + "/"):
            candidates.append((len(rule_dir), place_id))
    if not candidates:
        return None
    # 同一深度时取 place_id 小的，结果稳定
    candidates.sort(key=lambda item: (item[0], -item[1]), reverse=True)
    return int(candidates[0][1])


def apply_to_folder(conn: sqlite3.Connection, folder_id: int) -> int:
    """把规则重新应用到文件夹内所有非手动照片，返回受影响数量。"""
    rules = rules_for_folder(conn, folder_id)
    rows = conn.execute(
        """SELECT id, rel_path, gps_lat, gps_lon, place_source, place_id
           FROM photos WHERE folder_id = ?""",
        (folder_id,),
    ).fetchall()
    changed = 0
    for row in rows:
        if row["place_source"] == "manual":
            continue
        rel_dir = "/".join(str(row["rel_path"] or "").replace("\\", "/").split("/")[:-1])
        place_id = match_place(rules, rel_dir)
        source = "folder"
        # 该子目录没有规则：回退到 GPS 自动聚类；无 GPS 则清空地点
        if place_id is None:
            if row["gps_lat"] is not None and row["gps_lon"] is not None:
                place_id = assign_place(conn, float(row["gps_lat"]), float(row["gps_lon"]))
                source = "auto"
            else:
                source = None
        if row["place_id"] != place_id or row["place_source"] != source:
            conn.execute(
                "UPDATE photos SET place_id = ?, place_source = ?, updated_at = ? WHERE id = ?",
                (place_id, source, local_stamp(), int(row["id"])),
            )
            changed += 1
    return changed


def subfolder_overview(conn: sqlite3.Connection, folder_id: int) -> list[dict[str, Any]]:
    """列出文件夹内出现过的子目录，附带照片数、当前规则地点。"""
    rules = rules_for_folder(conn, folder_id)
    place_names = {
        int(row["id"]): str(row["name"])
        for row in conn.execute("SELECT id, name FROM places").fetchall()
    }
    counts: dict[str, int] = {}
    for row in conn.execute(
        "SELECT rel_path FROM photos WHERE folder_id = ?", (folder_id,)
    ).fetchall():
        parts = [p for p in str(row["rel_path"] or "").replace("\\", "/").split("/")[:-1] if p]
        # 每一级祖先目录都算一行，方便逐个设置
        for depth in range(1, len(parts) + 1):
            key = "/".join(parts[:depth])
            counts[key] = counts.get(key, 0) + 1
        if not parts:
            counts[""] = counts.get("", 0) + 1
    # 已经设过规则但暂时没有照片的目录也要显示
    for key in rules:
        counts.setdefault(key, 0)
    result = []
    for rel_dir, count in sorted(counts.items(), key=lambda item: (item[0].count("/"), item[0])):
        place_id = match_place(rules, rel_dir)
        result.append({
            "rel_dir": rel_dir,
            "path": rel_dir or "（根目录）",
            "depth": rel_dir.count("/") + 1 if rel_dir else 0,
            "photo_count": count,
            "place_id": place_id,
            "place_name": place_names.get(place_id, "") if place_id else "",
            "direct_rule": rel_dir in rules,
        })
    return result
