"""标签的创建、合并与挂载。"""
from __future__ import annotations

import sqlite3

from .db import local_stamp
from .keywords import normalize_tag

TAG_COLORS = [
    "#e9b872", "#7fd1b9", "#8ab4f8", "#e58f8f", "#b8a1e3",
    "#9ccf72", "#f2a7c3", "#78c7d2",
]


def next_tag_color(conn: sqlite3.Connection) -> str:
    count = int(conn.execute("SELECT COUNT(*) FROM tags").fetchone()[0])
    return TAG_COLORS[count % len(TAG_COLORS)]


def upsert_tag(conn: sqlite3.Connection, name: str, color: str | None = None) -> int:
    name = normalize_tag(name)
    if not name:
        raise ValueError("标签不能为空")
    row = conn.execute("SELECT id FROM tags WHERE name = ?", (name,)).fetchone()
    if row:
        if color:
            conn.execute("UPDATE tags SET color = ? WHERE id = ?", (color, row["id"]))
        return int(row["id"])
    cur = conn.execute(
        "INSERT INTO tags (name, color, created_at) VALUES (?,?,?)",
        (name, color or next_tag_color(conn), local_stamp()),
    )
    return int(cur.lastrowid)


def attach_tag(
    conn: sqlite3.Connection,
    photo_id: int,
    tag_id: int,
    source: str = "manual",
    confidence: float | None = None,
) -> None:
    existing = conn.execute(
        "SELECT source FROM photo_tags WHERE photo_id = ? AND tag_id = ?",
        (photo_id, tag_id),
    ).fetchone()
    if existing:
        # 手动标记永远优先于自动标签
        if existing["source"] == "manual" or source != "manual":
            return
        conn.execute(
            "UPDATE photo_tags SET source = ?, confidence = ? WHERE photo_id = ? AND tag_id = ?",
            (source, confidence, photo_id, tag_id),
        )
        return
    conn.execute(
        "INSERT INTO photo_tags (photo_id, tag_id, source, confidence) VALUES (?,?,?,?)",
        (photo_id, tag_id, source, confidence),
    )


def attach_tags(
    conn: sqlite3.Connection,
    photo_id: int,
    tags: list[tuple[str, str, float | None]],
) -> None:
    for name, source, confidence in tags:
        try:
            tag_id = upsert_tag(conn, name)
        except ValueError:
            continue
        attach_tag(conn, photo_id, tag_id, source, confidence)
