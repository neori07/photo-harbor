"""批量 AI 识别任务（手动触发或扫描后自动触发）。

后台线程处理，支持进度查询与取消。识别成功后会用 AI 结果**替换**文件名/画面
启发式产生的旧标签，只保留用户手动标签与文件夹标签，避免"猫被导入时打成
人像"这类误判残留；同时保存描述到 photos.ai_json。
"""
from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from typing import Any

from .db import connect
from .raw import is_raw
from .settings import load_settings
from .tags import attach_tags
from .vision_model import VisionError, recognize_image


class AIJobBusy(Exception):
    pass


class AIJob:
    def __init__(self, db_path: Path, settings_path: Path, thumbs_dir: Path) -> None:
        self.db_path = db_path
        self.settings_path = settings_path
        self.thumbs_dir = Path(thumbs_dir)
        self._lock = threading.RLock()
        self._cancel = threading.Event()
        self._thread: threading.Thread | None = None
        self._started = 0.0
        self._status: dict[str, Any] = self._blank()

    @staticmethod
    def _blank() -> dict[str, Any]:
        return {
            "running": False, "phase": "idle", "total": 0, "processed": 0,
            "recognized": 0, "updated": 0, "failed": 0, "current": "",
            "started_at": None, "finished_at": None, "elapsed": 0,
            "message": "", "error_samples": [],
        }

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            data = dict(self._status)
            data["error_samples"] = list(self._status.get("error_samples") or [])
            if data["running"]:
                data["elapsed"] = round(time.monotonic() - self._started, 1)
            return data

    def start(self, photo_ids: list[int]) -> dict[str, Any]:
        with self._lock:
            if self._status["running"]:
                raise AIJobBusy("已有 AI 识别任务正在进行")
            if not photo_ids:
                raise ValueError("没有需要识别的照片")
            self._cancel.clear()
            self._status = self._blank()
            self._status.update({
                "running": True, "phase": "starting", "total": len(photo_ids),
                "started_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
                "message": "准备识别…",
            })
            self._started = time.monotonic()
            self._thread = threading.Thread(
                target=self._run, args=(list(photo_ids),), daemon=True, name="photo-ai"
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

    def _run(self, photo_ids: list[int]) -> None:
        settings = load_settings(self.settings_path)["ai"]
        provider = str(settings.get("provider") or "ollama")
        api_key = str(settings.get("api_key") or "")
        host = str(settings.get("host") or "http://127.0.0.1:11434")
        model = str(settings.get("model") or "qwen3-vl:4b-instruct")
        max_side = int(settings.get("max_side") or 768)
        max_tags = int(settings.get("max_tags") or 5)
        timeout = int(settings.get("timeout") or 180)

        conn = connect(self.db_path)
        processed = recognized = updated = failed = 0
        errors: list[str] = []
        try:
            for photo_id in photo_ids:
                if self._cancel.is_set():
                    break
                row = conn.execute(
                    "SELECT id, path, filename, thumb_name FROM photos WHERE id = ?", (photo_id,)
                ).fetchone()
                if not row:
                    processed += 1
                    continue
                path = Path(row["path"])
                self._set(phase="recognizing", current=row["filename"],
                          processed=processed, message=f"正在识别 · {processed + 1}/{len(photo_ids)}")
                if not path.is_file():
                    failed += 1
                    errors.append(f"{row['filename']}: 原文件已丢失")
                    processed += 1
                    continue
                # RAW 原图几十 MB，Pillow 也解不开；改用扫描时生成的内嵌预览缩略图，
                # 内容足够分类，速度和普通 JPEG 一致。普通图片仍读原图保持现有精度。
                source = path
                if is_raw(path) and row["thumb_name"]:
                    thumb = self.thumbs_dir / row["thumb_name"]
                    if thumb.is_file():
                        source = thumb
                try:
                    result = recognize_image(
                        source, host=host, model=model, max_side=max_side,
                        max_tags=max_tags, timeout=timeout,
                        provider=provider, api_key=api_key,
                    )
                    recognized += 1
                    category = str(result.get("category") or "").strip()
                    tags = [(item["name"], "ai", item["confidence"]) for item in result["tags"]]
                    # 主体大类也作为一个 ai 标签挂载，方便按「人物/动物/自然…」筛选
                    if category:
                        tags.insert(0, (category, "ai", 0.9))
                    # 清掉旧 AI 标签 + 导入时自动生成的标签（文件名/画面启发式），
                    # 只保留 manual / folder 这两类用户主动设置的标签。
                    # 画面启发式会把猫的暖色特写误判成「人像」，若不清理会与
                    # 新写入的「动物/猫」并存，这正是用户看到的"原标签残留"。
                    conn.execute(
                        "DELETE FROM photo_tags WHERE photo_id = ? "
                        "AND source IN ('ai', 'filename', 'visual')",
                        (photo_id,),
                    )
                    attach_tags(conn, photo_id, tags)
                    ai_json = {
                        "description": result.get("description", ""),
                        "model": model,
                        "category": category,
                        "tags": result["tags"],
                    }
                    conn.execute(
                        "UPDATE photos SET ai_json = ?, updated_at = ? WHERE id = ?",
                        (json.dumps(ai_json, ensure_ascii=False), time.strftime("%Y-%m-%dT%H:%M:%S"), photo_id),
                    )
                    conn.commit()
                    if tags:
                        updated += 1
                except VisionError as exc:
                    failed += 1
                    if len(errors) < 12:
                        errors.append(f"{row['filename']}: {exc}")
                    conn.rollback()
                except Exception as exc:
                    failed += 1
                    if len(errors) < 12:
                        errors.append(f"{row['filename']}: {exc}")
                    conn.rollback()
                processed += 1
                self._set(processed=processed, recognized=recognized, updated=updated,
                          failed=failed, error_samples=list(errors))
        except Exception as exc:
            self._set(message=f"识别失败：{exc}")
        finally:
            conn.close()
        elapsed = round(time.monotonic() - self._started, 1)
        if self._cancel.is_set():
            self._set(running=False, phase="cancelled", message="识别已停止",
                      finished_at=time.strftime("%Y-%m-%dT%H:%M:%S"), elapsed=elapsed)
        else:
            summary = (f"完成：识别 {recognized} 张，更新标签 {updated} 张，"
                       f"失败 {failed} 张")
            self._set(running=False, phase="done", message=summary,
                      finished_at=time.strftime("%Y-%m-%dT%H:%M:%S"), elapsed=elapsed)
