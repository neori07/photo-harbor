"""后台扫描器：增量索引、缩略图、自动标签与地点归属。"""
from __future__ import annotations

import json
import os
import sqlite3
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any, Callable

from .db import connect, local_stamp
from .folder_places import match_place, rules_for_folder
from .groups import update_content_groups
from .keywords import extract_filename_tags
from .metadata import IMAGE_EXTENSIONS, UNSUPPORTED_EXTENSIONS, PhotoError, process_photo
from .places import assign_place
from .tags import attach_tags

SKIP_DIRS = {
    "$recycle.bin", "system volume information", "node_modules", ".git", ".svn",
    "__pycache__", "@eadir", "#recycle", ".thumbnails", "thumbnails", "cache",
}


class ScanBusy(Exception):
    pass


class Scanner:
    def __init__(self, db_path: Path, data_dir: Path, thumbs_dir: Path,
                 on_scan_complete: Callable[[list[int]], dict[str, Any] | None] | None = None) -> None:
        self.db_path = db_path
        self.data_dir = data_dir
        self.thumbs_dir = thumbs_dir
        # 扫描结束后由应用层决定是否对新照片启动 AI 识别；扫描器本身不依赖视觉模型
        self._on_scan_complete = on_scan_complete
        self._lock = threading.RLock()
        self._cancel = threading.Event()
        self._thread: threading.Thread | None = None
        self._started_monotonic = 0.0
        self._status: dict[str, Any] = self._blank_status()

    @staticmethod
    def _blank_status() -> dict[str, Any]:
        return {
            "running": False,
            "phase": "idle",
            "folder": "",
            "current": "",
            "total": 0,
            "processed": 0,
            "added": 0,
            "updated": 0,
            "skipped": 0,
            "errors": 0,
            "missing": 0,
            "unsupported": 0,
            "started_at": None,
            "finished_at": None,
            "elapsed": 0,
            "message": "",
            "ai_started": 0,
            "error_samples": [],
        }

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            data = dict(self._status)
            data["error_samples"] = list(self._status.get("error_samples") or [])
            if data["running"]:
                data["elapsed"] = round(time.monotonic() - self._started_monotonic, 1)
            return data

    def start(self, folder_ids: list[int]) -> dict[str, Any]:
        with self._lock:
            if self._status["running"]:
                raise ScanBusy("已有扫描任务正在进行")
            self._cancel.clear()
            self._status = self._blank_status()
            self._status.update({
                "running": True,
                "phase": "starting",
                "started_at": local_stamp(),
                "message": "准备扫描…",
            })
            self._started_monotonic = time.monotonic()
            self._thread = threading.Thread(
                target=self._run, args=(list(folder_ids),), daemon=True, name="photo-scan"
            )
            self._thread.start()
            return self.snapshot()

    def cancel(self) -> dict[str, Any]:
        self._cancel.set()
        with self._lock:
            if self._status["running"]:
                self._status["message"] = "正在停止…"
        return self.snapshot()

    def _set(self, **kwargs: Any) -> None:
        with self._lock:
            self._status.update(kwargs)

    def _run(self, folder_ids: list[int]) -> None:
        conn = connect(self.db_path)
        try:
            folders = []
            for folder_id in folder_ids:
                row = conn.execute("SELECT * FROM folders WHERE id = ?", (folder_id,)).fetchone()
                if row:
                    folders.append(row)
            if not folders:
                self._set(phase="done", message="没有可扫描的文件夹", running=False,
                          finished_at=local_stamp(), elapsed=round(time.monotonic() - self._started_monotonic, 1))
                return

            # 父子文件夹允许同时存在；每张照片只归属路径最具体的那个条目
            all_folders = conn.execute("SELECT id, path FROM folders").fetchall()
            ai_candidates: list[int] = []
            for index, folder in enumerate(folders):
                if self._cancel.is_set():
                    break
                ai_candidates.extend(
                    self._scan_folder(conn, folder, index, len(folders), all_folders)
                )

            if not self._cancel.is_set():
                self._set(phase="grouping", message="正在整理同组素材…")
                try:
                    update_content_groups(conn, self.thumbs_dir)
                except Exception as exc:
                    with self._lock:
                        self._status["error_samples"] = (
                            list(self._status.get("error_samples") or []) + [f"同组整理失败：{exc}"]
                        )[:12]

            # 扫描成功后按设置自动识别新照片；回调里做 Ollama 可用性检查，
            # 失败只影响 AI 自动识别，不改变本次扫描结果。
            auto_info: dict[str, Any] = {}
            if not self._cancel.is_set() and ai_candidates and self._on_scan_complete:
                try:
                    auto_info = self._on_scan_complete(list(dict.fromkeys(ai_candidates))) or {}
                except Exception as exc:
                    auto_info = {"note": f"自动识别启动失败：{exc}"}

            elapsed = round(time.monotonic() - self._started_monotonic, 1)
            if self._cancel.is_set():
                self._set(running=False, phase="cancelled", message="扫描已停止",
                          finished_at=local_stamp(), elapsed=elapsed)
            else:
                auto_note = ""
                if auto_info.get("started"):
                    auto_note = f"；已自动开始 AI 识别 {auto_info['started']} 张"
                elif auto_info.get("note"):
                    auto_note = f"；{auto_info['note']}"
                with self._lock:
                    summary = (
                        f"完成：新增 {self._status['added']}，更新 {self._status['updated']}，"
                        f"跳过 {self._status['skipped']}，错误 {self._status['errors']}{auto_note}"
                    )
                self._set(running=False, phase="done", message=summary,
                          ai_started=int(auto_info.get("started") or 0),
                          finished_at=local_stamp(), elapsed=elapsed)
        except Exception as exc:  # 保证 UI 不会永远转圈
            self._set(running=False, phase="error", message=f"扫描失败：{exc}",
                      finished_at=local_stamp(), elapsed=round(time.monotonic() - self._started_monotonic, 1))
        finally:
            conn.close()

    def _should_skip_dir(self, name: str, full_path: Path) -> bool:
        lowered = name.casefold()
        if lowered in SKIP_DIRS or name.startswith("."):
            return True
        try:
            resolved = full_path.resolve()
            if resolved == self.data_dir.resolve() or resolved == self.thumbs_dir.resolve():
                return True
        except OSError:
            return True
        return False

    def _discover(self, folder_path: Path) -> tuple[list[Path], int]:
        files: list[Path] = []
        unsupported = 0
        for root, dirs, names in os.walk(folder_path):
            root_path = Path(root)
            dirs[:] = [d for d in dirs if not self._should_skip_dir(d, root_path / d)]
            for name in names:
                ext = os.path.splitext(name)[1].lower()
                if ext in IMAGE_EXTENSIONS:
                    files.append(root_path / name)
                elif ext in UNSUPPORTED_EXTENSIONS:
                    unsupported += 1
            if self._cancel.is_set():
                break
        return files, unsupported

    @staticmethod
    def _folder_paths(folder_rows: list[sqlite3.Row]) -> list[tuple[int, Path]]:
        """按路径深度从深到浅排序，方便给照片找最具体的归属文件夹。"""
        paths: list[tuple[int, Path]] = []
        for row in folder_rows:
            try:
                paths.append((int(row["id"]), Path(row["path"]).resolve()))
            except OSError:
                continue
        paths.sort(key=lambda item: len(item[1].parts), reverse=True)
        return paths

    @staticmethod
    def _owner_for(path: Path, folder_paths: list[tuple[int, Path]],
                   fallback: tuple[int, Path]) -> tuple[int, Path]:
        """返回照片应归属的文件夹（id, 根路径）；最具体的已登记目录优先。"""
        try:
            resolved = path.resolve()
        except OSError:
            return fallback
        for folder_id, folder_path in folder_paths:
            try:
                if resolved.is_relative_to(folder_path):
                    return folder_id, folder_path
            except ValueError:
                continue
        return fallback

    def _photo_row(self, conn: sqlite3.Connection, path: Path) -> sqlite3.Row | None:
        """按绝对路径查照片记录，跨文件夹共用（photos.path 是唯一键）。

        Windows 的 8.3 短路径与解析后的长路径可能指向同一文件，两边都要查到。
        """
        canonical = str(path.resolve())
        row = conn.execute("SELECT * FROM photos WHERE path = ?", (canonical,)).fetchone()
        if row is None and canonical != str(path):
            row = conn.execute("SELECT * FROM photos WHERE path = ?", (str(path),)).fetchone()
        return row

    @staticmethod
    def _rel_path(path: Path, owner_path: Path) -> str:
        """计算相对归属目录的路径，兼容 Windows 8.3 短路径与解析后的长路径。"""
        try:
            return path.relative_to(owner_path).as_posix()
        except ValueError:
            return path.resolve().relative_to(owner_path).as_posix()

    def _scan_folder(self, conn: sqlite3.Connection, folder: sqlite3.Row,
                     index: int, total_folders: int,
                     all_folders: list[sqlite3.Row]) -> list[int]:
        folder_id = int(folder["id"])
        folder_path = Path(folder["path"])
        folder_label = folder["name"]
        if total_folders > 1:
            folder_label = f"{folder['name']}（{index + 1}/{total_folders}）"

        if not folder_path.is_dir():
            self._set(folder=folder_label, message=f"文件夹不存在：{folder_path}")
            return []

        self._set(phase="discovering", folder=folder_label, message="正在查找照片…", current="")
        files, unsupported = self._discover(folder_path)
        with self._lock:
            total = int(self._status["total"]) + len(files)
            unsupported += int(self._status["unsupported"])
        self._set(phase="scanning", total=total, unsupported=unsupported,
                  message=f"找到 {total} 张照片" + (f"，跳过 {unsupported} 个 HEIC/AVIF" if unsupported else ""))

        folder_paths = self._folder_paths(all_folders)
        fallback = (folder_id, folder_path)
        seen_ids: set[int] = set()
        rules_cache: dict[int, dict[str, int]] = {}

        def rules_for(owner_id: int) -> dict[str, int]:
            if owner_id not in rules_cache:
                rules_cache[owner_id] = rules_for_folder(conn, owner_id)
            return rules_cache[owner_id]

        pending: list[Path] = []
        photo_ids: list[int] = []  # 本次新增/更新的照片，供扫描后自动 AI 识别使用
        unchanged = 0
        for path in files:
            row = self._photo_row(conn, path)
            canonical = str(path.resolve())
            if row is not None and row["path"] != canonical:
                # 统一成规范化路径，避免短路径/长路径被当成两张不同照片
                try:
                    conn.execute("UPDATE photos SET path = ? WHERE id = ?", (canonical, row["id"]))
                except sqlite3.IntegrityError:
                    pass
            owner_id, owner_path = self._owner_for(path, folder_paths, fallback)
            if row is not None:
                # 父/子文件夹同时存在时，照片可能被之前扫描归到了较浅的条目，迁到最具体条目
                if int(row["folder_id"]) != owner_id:
                    conn.execute(
                        "UPDATE photos SET folder_id = ?, rel_path = ?, missing = 0 WHERE id = ?",
                        (owner_id, self._rel_path(path, owner_path), row["id"]),
                    )
                try:
                    stat = path.stat()
                except OSError:
                    continue
                thumb = self.thumbs_dir / (row["thumb_name"] or "")
                if (
                    abs(float(row["mtime"]) - stat.st_mtime) < 0.001
                    and int(row["size"]) == stat.st_size
                    and row["thumb_name"]
                    and thumb.is_file()
                ):
                    conn.execute("UPDATE photos SET missing = 0 WHERE id = ?", (row["id"],))
                    if owner_id == folder_id:
                        seen_ids.add(int(row["id"]))
                    unchanged += 1
                    continue
            pending.append(path)
        conn.commit()

        # 一次扫描可能包含多个文件夹（例如按子文件夹拆分导入），计数要累加而不是重置
        with self._lock:
            processed = int(self._status["processed"]) + unchanged
            skipped = int(self._status["skipped"]) + unchanged
            added = int(self._status["added"])
            updated = int(self._status["updated"])
            errors = int(self._status["errors"])
            missing_total = int(self._status["missing"])
            error_samples = list(self._status.get("error_samples") or [])
        self._set(processed=processed, skipped=skipped, added=added, updated=updated,
                  errors=errors, error_samples=error_samples,
                  message=f"读取照片信息 · {processed}/{total}")

        max_workers = min(8, max(2, (os.cpu_count() or 4)))
        with ThreadPoolExecutor(max_workers=max_workers) as executor:
            futures = {
                executor.submit(process_photo, path, folder_path, self.thumbs_dir): path
                for path in pending
            }
            for future in as_completed(futures):
                if self._cancel.is_set():
                    for item in futures:
                        item.cancel()
                    break
                path = futures[future]
                processed += 1
                try:
                    data = dict(future.result())
                    canonical = str(path.resolve())
                    data["path"] = canonical
                    # 父子文件夹共存时，同一路径可能先被父文件夹扫描到；归属始终按最具体条目
                    owner_id, owner_path = self._owner_for(path, folder_paths, fallback)
                    rel_path = self._rel_path(path, owner_path)
                    row = self._photo_row(conn, path)
                    moved_from: sqlite3.Row | None = None
                    if row is None:
                        # 同一张照片被移动/重命名后，优先复用旧记录以保留手动标签
                        candidates = conn.execute(
                            "SELECT * FROM photos WHERE file_hash = ? AND path <> ? LIMIT 4",
                            (data["file_hash"], canonical),
                        ).fetchall()
                        for candidate in candidates:
                            if not Path(candidate["path"]).exists():
                                moved_from = candidate
                                break
                    source_row = row or moved_from
                    if source_row is not None:
                        photo_id = int(source_row["id"])
                        self._update_photo(conn, photo_id, owner_id, rel_path, data,
                                           existing=source_row)
                        updated += 1
                    else:
                        photo_id = self._insert_photo(conn, owner_id, rel_path, data)
                        added += 1
                    seen_ids.add(photo_id)
                    photo_ids.append(photo_id)
                    self._write_auto_tags(conn, photo_id, owner_id, path.name, rel_path, data)
                    self._assign_photo_place(conn, photo_id, data, rel_path, rules_for(owner_id))
                    conn.commit()
                except PhotoError as exc:
                    errors += 1
                    if len(error_samples) < 12:
                        error_samples.append(f"{path.name}: {exc}")
                    conn.rollback()
                except Exception as exc:
                    errors += 1
                    if len(error_samples) < 12:
                        error_samples.append(f"{path.name}: {exc}")
                    conn.rollback()

                self._set(
                    processed=processed, added=added, updated=updated, skipped=skipped,
                    errors=errors, current=path.name, error_samples=error_samples,
                    message=f"正在读取 · {processed}/{total}",
                )

        # 扫描完整结束后再判断缺失；中途取消时不动旧记录，避免误标
        if not self._cancel.is_set():
            folder_rows = conn.execute(
                "SELECT id, path FROM photos WHERE folder_id = ?", (folder_id,)
            ).fetchall()
            for row in folder_rows:
                if int(row["id"]) in seen_ids:
                    continue
                if not Path(row["path"]).exists():
                    conn.execute("UPDATE photos SET missing = 1 WHERE id = ?", (row["id"],))
                else:
                    # 文件还在但这次读取失败，保留旧索引，等下次扫描重试
                    conn.execute("UPDATE photos SET missing = 0 WHERE id = ?", (row["id"],))
            conn.commit()

        missing = int(conn.execute(
            "SELECT COUNT(*) FROM photos WHERE folder_id = ? AND missing = 1", (folder_id,)
        ).fetchone()[0])
        photo_count = int(conn.execute(
            "SELECT COUNT(*) FROM photos WHERE folder_id = ? AND missing = 0", (folder_id,)
        ).fetchone()[0])
        conn.execute(
            "UPDATE folders SET last_scan_at = ?, photo_count = ? WHERE id = ?",
            (local_stamp(), photo_count, folder_id),
        )
        conn.commit()
        self._set(missing=missing_total + missing, skipped=skipped,
                  message=f"{folder_label} 扫描完成")
        return photo_ids

    def _photo_columns(self) -> list[str]:
        return [
            "folder_id", "path", "rel_path", "filename", "ext", "size", "mtime",
            "width", "height", "orientation", "taken_at", "taken_source",
            "camera_make", "camera_model", "lens", "iso", "f_number", "exposure",
            "focal_length", "gps_lat", "gps_lon", "thumb_name", "dominant_color",
            "visual_json", "exif_json", "file_hash", "phash", "dhash", "ahash",
            "color_sig", "missing", "updated_at",
        ]

    def _insert_photo(self, conn: sqlite3.Connection, folder_id: int, rel_path: str,
                      data: dict[str, Any]) -> int:
        now = local_stamp()
        values = {
            **data,
            "folder_id": folder_id,
            "rel_path": rel_path,
            "missing": 0,
            "updated_at": now,
        }
        columns = self._photo_columns()
        cur = conn.execute(
            f"INSERT INTO photos ({', '.join(columns)}, created_at) VALUES "
            f"({', '.join('?' for _ in columns)}, ?)",
            [values.get(col) for col in columns] + [now],
        )
        return int(cur.lastrowid)

    def _update_photo(self, conn: sqlite3.Connection, photo_id: int, folder_id: int,
                      rel_path: str, data: dict[str, Any], existing: sqlite3.Row) -> None:
        values = {
            **data,
            "folder_id": folder_id,
            "rel_path": rel_path,
            "missing": 0,
            "updated_at": local_stamp(),
        }
        # 用户手动改过的时间不被覆盖
        if existing["taken_source"] == "manual" and existing["taken_at"]:
            values["taken_at"] = existing["taken_at"]
            values["taken_source"] = "manual"
        columns = self._photo_columns()
        conn.execute(
            f"UPDATE photos SET {', '.join(f'{col} = ?' for col in columns)} WHERE id = ?",
            [values.get(col) for col in columns] + [photo_id],
        )

    def _write_auto_tags(self, conn: sqlite3.Connection, photo_id: int, folder_id: int,
                         filename: str, rel_path: str, data: dict[str, Any]) -> None:
        conn.execute("DELETE FROM photo_tags WHERE photo_id = ? AND source != 'manual'", (photo_id,))
        rel_parts = rel_path.split("/")[:-1]
        tags: list[tuple[str, str, float | None]] = []
        for name in extract_filename_tags(filename, rel_parts):
            tags.append((name, "filename", 0.62))
        try:
            visual = json.loads(data.get("visual_json") or "{}")
            for item in visual.get("tags", []):
                tags.append((item.get("name", ""), "visual", item.get("confidence")))
        except Exception:
            pass
        # 文件夹级关键词：新扫描到的照片也会自动继承
        for row in conn.execute(
            "SELECT t.name FROM folder_tags ft JOIN tags t ON t.id = ft.tag_id WHERE ft.folder_id = ?",
            (folder_id,),
        ).fetchall():
            tags.append((row["name"], "folder", 0.8))
        attach_tags(conn, photo_id, tags)

    def _assign_photo_place(self, conn: sqlite3.Connection, photo_id: int,
                            data: dict[str, Any], rel_path: str = "",
                            place_rules: dict[str, int] | None = None) -> None:
        row = conn.execute(
            "SELECT place_source, place_id FROM photos WHERE id = ?", (photo_id,)
        ).fetchone()
        if row and row["place_source"] == "manual":
            return  # 手动地点优先级最高，扫描永不覆盖
        rel_dir = "/".join(str(rel_path or "").replace("\\", "/").split("/")[:-1])
        folder_place = match_place(place_rules or {}, rel_dir)
        if folder_place is not None:
            conn.execute(
                "UPDATE photos SET place_id = ?, place_source = 'folder', updated_at = ? WHERE id = ?",
                (folder_place, local_stamp(), photo_id),
            )
            return
        lat, lon = data.get("gps_lat"), data.get("gps_lon")
        if lat is None or lon is None:
            conn.execute(
                "UPDATE photos SET place_id = NULL, place_source = NULL WHERE id = ?", (photo_id,)
            )
            return
        place_id = assign_place(conn, float(lat), float(lon))
        conn.execute(
            "UPDATE photos SET place_id = ?, place_source = 'auto' WHERE id = ?",
            (place_id, photo_id),
        )
