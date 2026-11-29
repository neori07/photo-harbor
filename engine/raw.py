"""RAW 照片支持：提取相机写入 RAW 文件里的 JPEG 预览，不解码原始传感器数据。

纯 Pillow + 标准库实现，不依赖 rawpy / libraw。相机（佳能、尼康、索尼、富士、
理光、松下、宾得、适马等）几乎都会在 RAW 中内嵌至少一张 JPEG 预览，足以用于
缩略图、内容识别和界面浏览；原始像素数据几十 MB，既慢 Pillow 也通常解不了。
"""
from __future__ import annotations

import io
import mmap
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

from PIL import Image

# 常见相机 RAW 扩展名（小写）。CR3 与 HEIC 同为 ISO-BMFF 容器，但这里靠内嵌 JPEG
# 提取，不需要 HEIC 解码器，因此 CR3 可以支持。
RAW_EXTENSIONS = {
    ".3fr", ".arw", ".bay", ".cr2", ".cr3", ".crw", ".cs1", ".dcr", ".dng",
    ".erf", ".fff", ".gpr", ".iiq", ".k25", ".kdc", ".mdc", ".mef", ".mos",
    ".mrw", ".nef", ".nrw", ".obm", ".orf", ".pef", ".ptx", ".pxn", ".raf",
    ".raw", ".rw2", ".rwl", ".rwz", ".sr2", ".srf", ".srw", ".x3f",
}

_SOI = b"\xff\xd8\xff"
_EOI = b"\xff\xd9"
_MIN_JPEG = 4 * 1024
_MAX_JPEG = 16 * 1024 * 1024
_MAX_CANDIDATES = 28


def is_raw(path: Path | str) -> bool:
    return Path(path).suffix.lower() in RAW_EXTENSIONS


def _jpeg_blobs(mm: mmap.mmap, limit: int) -> list[bytes]:
    """扫描文件中的 JPEG 起止标记，收集可能是内嵌预览的片段。"""
    blobs: list[bytes] = []
    pos = 0
    length = len(mm)
    while len(blobs) < limit and pos < length:
        start = mm.find(_SOI, pos)
        if start < 0:
            break
        end = mm.find(_EOI, start + 3)
        if end < 0:
            break
        end += len(_EOI)
        size = end - start
        if _MIN_JPEG <= size <= _MAX_JPEG:
            blobs.append(mm[start:end])
        pos = max(end, start + 3)
    # 先尝试大的（通常是 1600px 预览），不行再退回小缩略图
    blobs.sort(key=len, reverse=True)
    return blobs


def _load_exif(path: Path) -> Any | None:
    """部分 TIFF 系 RAW 能被 Pillow 读出 EXIF，即使不能解码像素。"""
    try:
        with Image.open(path) as image:
            return image.getexif()
    except Exception:
        return None


def _original_size(exif: Any | None, fallback: tuple[int, int]) -> tuple[int, int]:
    """尽量从 EXIF 取 RAW 原始尺寸；取不到时用预览图尺寸。"""
    if not exif:
        return fallback
    candidates: dict[int, Any] = {}
    for key, value in exif.items():
        candidates[int(key)] = value
    try:
        for key, value in exif.get_ifd(34665).items():
            candidates.setdefault(int(key), value)
    except Exception:
        pass
    try:
        width = int(candidates.get(40962) or candidates.get(4096) or 0)
        height = int(candidates.get(40963) or candidates.get(4097) or 0)
    except (TypeError, ValueError):
        return fallback
    if width > 0 and height > 0:
        return width, height
    return fallback


def read_raw_preview(path: Path) -> tuple[Image.Image, Any | None, tuple[int, int]]:
    """返回（内嵌预览图，EXIF，原始尺寸）。失败时抛 OSError。"""
    path = Path(path)
    try:
        with path.open("rb") as handle:
            with mmap.mmap(handle.fileno(), 0, access=mmap.ACCESS_READ) as mm:
                blobs = _jpeg_blobs(mm, _MAX_CANDIDATES)
    except (OSError, ValueError) as exc:
        raise OSError(f"无法读取 RAW 文件: {exc}") from exc
    if not blobs:
        raise OSError("RAW 文件中没有可用的 JPEG 预览")

    last_error: Exception | None = None
    for blob in blobs:
        try:
            with Image.open(io.BytesIO(blob)) as image:
                image.load()
                if image.width < 128 or image.height < 128:
                    continue
                preview = image.convert("RGB")
        except Exception as exc:
            last_error = exc
            continue
        exif = _load_exif(path)
        if not exif:
            try:
                with Image.open(io.BytesIO(blob)) as embedded:
                    exif = embedded.getexif()
            except Exception:
                exif = None
        return preview, exif, _original_size(exif, preview.size)
    raise OSError(f"RAW 内嵌预览无法解码: {last_error or '未知错误'}")


@contextmanager
def open_image_source(path: Path) -> Iterator[tuple[Image.Image, Any | None, tuple[int, int]]]:
    """统一图片入口：普通图片直接打开，RAW 只打开内嵌预览。

    第三个值是原始尺寸（RAW 从 EXIF 取，普通图片即像素尺寸），用于数据库字段。
    """
    if is_raw(path):
        image, exif, size = read_raw_preview(path)
        try:
            yield image, exif, size
        finally:
            image.close()
        return
    with Image.open(path) as image:
        try:
            exif = image.getexif()
        except Exception:
            exif = None
        yield image, exif, image.size
