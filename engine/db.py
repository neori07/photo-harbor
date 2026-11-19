"""SQLite 数据层：连接、建表、通用工具。"""
from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator

SCHEMA = """
CREATE TABLE IF NOT EXISTS folders (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    path          TEXT NOT NULL UNIQUE,
    name          TEXT NOT NULL,
    added_at      TEXT NOT NULL,
    last_scan_at  TEXT,
    photo_count   INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS places (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    name        TEXT NOT NULL,
    lat         REAL,
    lon         REAL,
    radius_m    INTEGER NOT NULL DEFAULT 300,
    kind        TEXT NOT NULL DEFAULT 'auto',   -- auto | named | manual
    color       TEXT,
    created_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS photos (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    folder_id      INTEGER NOT NULL REFERENCES folders(id) ON DELETE CASCADE,
    path           TEXT NOT NULL UNIQUE,
    rel_path       TEXT NOT NULL DEFAULT '',
    filename       TEXT NOT NULL,
    ext            TEXT NOT NULL,
    size           INTEGER NOT NULL DEFAULT 0,
    mtime          REAL NOT NULL DEFAULT 0,
    width          INTEGER,
    height         INTEGER,
    orientation    INTEGER DEFAULT 1,
    taken_at       TEXT,
    taken_source   TEXT,                        -- exif | filename | folder | file | manual
    camera_make    TEXT,
    camera_model   TEXT,
    lens           TEXT,
    iso            INTEGER,
    f_number       REAL,
    exposure       TEXT,
    focal_length   REAL,
    gps_lat        REAL,
    gps_lon        REAL,
    place_id       INTEGER REFERENCES places(id) ON DELETE SET NULL,
    place_source   TEXT,                        -- auto | manual
    favorite       INTEGER NOT NULL DEFAULT 0,
    rating         INTEGER NOT NULL DEFAULT 0,
    note           TEXT NOT NULL DEFAULT '',
    thumb_name     TEXT,
    dominant_color TEXT,
    visual_json    TEXT,
    exif_json      TEXT,
    ai_json        TEXT,
    file_hash      TEXT,
    phash          TEXT,
    dhash          TEXT,
    ahash          TEXT,
    color_sig      TEXT,
    content_group_id INTEGER,
    missing        INTEGER NOT NULL DEFAULT 0,
    created_at     TEXT NOT NULL,
    updated_at     TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_photos_folder   ON photos(folder_id);
CREATE INDEX IF NOT EXISTS idx_photos_taken    ON photos(taken_at);
CREATE INDEX IF NOT EXISTS idx_photos_place    ON photos(place_id);
CREATE INDEX IF NOT EXISTS idx_photos_missing  ON photos(missing);
CREATE INDEX IF NOT EXISTS idx_photos_hash     ON photos(file_hash);

CREATE TABLE IF NOT EXISTS content_groups (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    group_key      TEXT NOT NULL UNIQUE,
    cover_photo_id INTEGER REFERENCES photos(id) ON DELETE SET NULL,
    count          INTEGER NOT NULL DEFAULT 0,
    max_width      INTEGER,
    max_height     INTEGER,
    created_at     TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS tags (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    name        TEXT NOT NULL UNIQUE COLLATE NOCASE,
    color       TEXT,
    created_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS photo_tags (
    photo_id    INTEGER NOT NULL REFERENCES photos(id) ON DELETE CASCADE,
    tag_id      INTEGER NOT NULL REFERENCES tags(id) ON DELETE CASCADE,
    source      TEXT NOT NULL DEFAULT 'manual', -- manual | filename | visual | place
    confidence  REAL,
    PRIMARY KEY (photo_id, tag_id)
);

CREATE INDEX IF NOT EXISTS idx_photo_tags_tag ON photo_tags(tag_id);
CREATE INDEX IF NOT EXISTS idx_photo_tags_source ON photo_tags(source);

CREATE TABLE IF NOT EXISTS folder_tags (
    folder_id   INTEGER NOT NULL REFERENCES folders(id) ON DELETE CASCADE,
    tag_id      INTEGER NOT NULL REFERENCES tags(id) ON DELETE CASCADE,
    created_at  TEXT NOT NULL,
    PRIMARY KEY (folder_id, tag_id)
);

-- 子文件夹地点规则：(folder_id, rel_dir) -> place_id，rel_dir 用 "/" 分隔，根目录为 ""
CREATE TABLE IF NOT EXISTS folder_places (
    folder_id   INTEGER NOT NULL REFERENCES folders(id) ON DELETE CASCADE,
    rel_dir     TEXT NOT NULL DEFAULT '',
    place_id    INTEGER NOT NULL REFERENCES places(id) ON DELETE CASCADE,
    created_at  TEXT NOT NULL,
    PRIMARY KEY (folder_id, rel_dir)
);
"""


def utcnow() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def local_stamp() -> str:
    return datetime.now().strftime("%Y-%m-%dT%H:%M:%S")


def _ensure_columns(conn: sqlite3.Connection) -> None:
    """给旧版本的 photos 表补上新增列，避免升级后必须重建数据库。"""
    existing = {row[1] for row in conn.execute("PRAGMA table_info(photos)").fetchall()}
    additions = {
        "phash": "TEXT",
        "dhash": "TEXT",
        "ahash": "TEXT",
        "color_sig": "TEXT",
        "content_group_id": "INTEGER",
        "ai_json": "TEXT",
    }
    for name, decl in additions.items():
        if name not in existing:
            conn.execute(f"ALTER TABLE photos ADD COLUMN {name} {decl}")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_photos_group ON photos(content_group_id)")


def connect(db_path: Path | str) -> sqlite3.Connection:
    conn = sqlite3.connect(str(db_path), timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 30000")
    return conn


def init_db(db_path: Path) -> None:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = connect(db_path)
    try:
        conn.execute("PRAGMA journal_mode = WAL")
        conn.execute("PRAGMA synchronous = NORMAL")
        conn.executescript(SCHEMA)
        _ensure_columns(conn)
        conn.commit()
    finally:
        conn.close()


@contextmanager
def transaction(conn: sqlite3.Connection) -> Iterator[sqlite3.Connection]:
    try:
        conn.execute("BEGIN IMMEDIATE")
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise


def row_to_dict(row: sqlite3.Row | None) -> dict | None:
    if row is None:
        return None
    data = dict(row)
    for key in ("visual_json", "exif_json", "ai_json"):
        if key in data and isinstance(data[key], str):
            try:
                data[key] = json.loads(data[key])
            except (TypeError, ValueError):
                data[key] = {}
    return data
