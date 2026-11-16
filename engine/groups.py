"""把同一张图的不同尺寸 / 压缩版本归入同一个“同组素材”。

使用 pHash + dHash + 4x4 颜色签名，先按 8 个字节桶找候选，再用汉明距离确认。
这样不需要逐对比较整个图库，普通素材库可以秒级完成。
"""
from __future__ import annotations

import hashlib
import sqlite3
from collections import defaultdict
from pathlib import Path
from typing import Iterable

from .db import local_stamp
from .fingerprint import color_distance, hashes_from_path, hamming_hex

PHASH_MAX = 4          # 64 位感知哈希允许的汉明距离
DHASH_MAX = 10
COLOR_MAX = 26.0       # 4x4 颜色签名的平均通道差
ASPECT_TOLERANCE = 1.08
BAND_COUNT = 8
MAX_PAIR_CHECKS = 1_500_000


class _UnionFind:
    def __init__(self, values: Iterable[int]) -> None:
        self.parent = {value: value for value in values}

    def find(self, value: int) -> int:
        while self.parent[value] != value:
            self.parent[value] = self.parent[self.parent[value]]
            value = self.parent[value]
        return value

    def union(self, left: int, right: int) -> None:
        lroot, rroot = self.find(left), self.find(right)
        if lroot != rroot:
            self.parent[rroot] = lroot


def _ensure_hashes(conn: sqlite3.Connection, thumbs_dir: Path) -> list[sqlite3.Row]:
    rows = conn.execute(
        "SELECT id, path, thumb_name, phash, dhash, ahash, color_sig, width, height, size "
        "FROM photos WHERE missing = 0"
    ).fetchall()
    updated = 0
    for row in rows:
        if row["phash"] and row["color_sig"]:
            continue
        thumb = thumbs_dir / (row["thumb_name"] or "")
        source = thumb if row["thumb_name"] and thumb.is_file() else Path(row["path"])
        try:
            hashes = hashes_from_path(source)
        except Exception:
            continue
        conn.execute(
            "UPDATE photos SET phash = ?, dhash = ?, ahash = ?, color_sig = ? WHERE id = ?",
            (hashes["phash"], hashes["dhash"], hashes["ahash"], hashes["color_sig"], row["id"]),
        )
        updated += 1
    if updated:
        conn.commit()
    if not updated:
        return rows
    return conn.execute(
        "SELECT id, path, thumb_name, phash, dhash, ahash, color_sig, width, height, size "
        "FROM photos WHERE missing = 0"
    ).fetchall()


def _candidate_pairs(rows: list[sqlite3.Row]) -> set[tuple[int, int]]:
    buckets: list[dict[int, list[int]]] = [defaultdict(list) for _ in range(BAND_COUNT)]
    for row in rows:
        try:
            value = int(row["phash"], 16)
        except (TypeError, ValueError):
            continue
        for band in range(BAND_COUNT):
            buckets[band][(value >> (band * 8)) & 0xFF].append(int(row["id"]))
    pairs: set[tuple[int, int]] = set()
    checks = 0
    for bucket in buckets:
        for ids in bucket.values():
            if len(ids) < 2:
                continue
            ids.sort()
            for index, left in enumerate(ids):
                for right in ids[index + 1:]:
                    checks += 1
                    if checks > MAX_PAIR_CHECKS:
                        return pairs
                    pairs.add((left, right))
    return pairs


def update_content_groups(conn: sqlite3.Connection, thumbs_dir: Path) -> int:
    """重新计算全库同组关系，返回有同组伙伴的照片数量。"""
    rows = _ensure_hashes(conn, thumbs_dir)
    by_id = {int(row["id"]): row for row in rows if row["phash"] and row["color_sig"]}
    if len(by_id) < 2:
        conn.execute("UPDATE photos SET content_group_id = NULL WHERE content_group_id IS NOT NULL")
        conn.execute("DELETE FROM content_groups")
        conn.commit()
        return 0

    candidates = _candidate_pairs(list(by_id.values()))
    uf = _UnionFind(by_id)
    for left, right in candidates:
        a, b = by_id.get(left), by_id.get(right)
        if not a or not b:
            continue
        if hamming_hex(a["phash"], b["phash"]) > PHASH_MAX:
            continue
        if hamming_hex(a["dhash"], b["dhash"]) > DHASH_MAX:
            continue
        if color_distance(a["color_sig"], b["color_sig"]) > COLOR_MAX:
            continue
        ar_a = (a["width"] or 0) / max(1, a["height"] or 0)
        ar_b = (b["width"] or 0) / max(1, b["height"] or 0)
        if max(ar_a, ar_b) / max(0.01, min(ar_a, ar_b)) > ASPECT_TOLERANCE:
            continue
        uf.union(left, right)

    components: dict[int, list[int]] = defaultdict(list)
    for photo_id in by_id:
        components[uf.find(photo_id)].append(photo_id)
    groups = [members for members in components.values() if len(members) >= 2]

    conn.execute("UPDATE photos SET content_group_id = NULL WHERE content_group_id IS NOT NULL")
    grouped = 0
    for members in groups:
        rows_in_group = [by_id[photo_id] for photo_id in members]
        cover = max(rows_in_group, key=lambda row: (
            int(row["width"] or 0) * int(row["height"] or 0),
            int(row["size"] or 0),
            int(row["id"]),
        ))
        signature = "|".join(sorted(str(row["phash"]) for row in rows_in_group))
        signature += "#" + str(cover["color_sig"] or "")
        group_key = hashlib.blake2b(signature.encode("ascii"), digest_size=16).hexdigest()
        max_width = max(int(row["width"] or 0) for row in rows_in_group)
        max_height = max(int(row["height"] or 0) for row in rows_in_group)
        conn.execute(
            """INSERT INTO content_groups (group_key, cover_photo_id, count, max_width, max_height, created_at)
               VALUES (?,?,?,?,?,?)
               ON CONFLICT(group_key) DO UPDATE SET
                 cover_photo_id = excluded.cover_photo_id,
                 count = excluded.count,
                 max_width = excluded.max_width,
                 max_height = excluded.max_height""",
            (group_key, int(cover["id"]), len(members), max_width, max_height, local_stamp()),
        )
        group_id = int(conn.execute(
            "SELECT id FROM content_groups WHERE group_key = ?", (group_key,)
        ).fetchone()[0])
        placeholders = ",".join("?" for _ in members)
        conn.execute(
            f"UPDATE photos SET content_group_id = ? WHERE id IN ({placeholders})",
            [group_id, *members],
        )
        grouped += len(members)

    conn.execute(
        "DELETE FROM content_groups WHERE id NOT IN "
        "(SELECT DISTINCT content_group_id FROM photos WHERE content_group_id IS NOT NULL)"
    )
    conn.commit()
    return grouped
