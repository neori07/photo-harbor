"""照片元数据、EXIF/GPS、缩略图与快速指纹。"""
from __future__ import annotations

import hashlib
import json
import os
import re
from datetime import datetime
from pathlib import Path
from typing import Any

from PIL import Image, ImageOps

from .fingerprint import perceptual_hashes
from .raw import RAW_EXTENSIONS, is_raw, open_image_source
from .visual import analyze_image

# RAW 也纳入扫描范围，但只读取相机内嵌的 JPEG 预览，不解码原始像素。
IMAGE_EXTENSIONS = {
    ".jpg", ".jpeg", ".jpe", ".png", ".webp", ".bmp", ".tif", ".tiff", ".gif",
} | RAW_EXTENSIONS

# 以 iPhone 为主的 HEIC 暂不支持（Pillow 需要额外解码器），扫描时会跳过并提示。
UNSUPPORTED_EXTENSIONS = {".heic", ".heif", ".avif"}

_DATE_PREFIX_RE = re.compile(
    r"(?<!\d)((?:19|20)\d{2})[-_.年]?(0?[1-9]|1[0-2])[-_.月]?(0?[1-9]|[12]\d|3[01])日?"
)
_FILENAME_DT_RE = re.compile(
    r"(?<!\d)((?:19|20)\d{2})[-_.]?(0?[1-9]|1[0-2])[-_.]?(0?[1-9]|[12]\d|3[01])"
    r"[ T_-]?([01]?\d|2[0-3])[-_.:]?([0-5]\d)(?:[-_.:]?([0-5]\d))?"
)
_FOLDER_YM_RE = re.compile(r"(?<!\d)((?:19|20)\d{2})[-_.年]?(0?[1-9]|1[0-2])(?!\d)")


class PhotoError(Exception):
    pass


def _clean_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bytes):
        value = value.decode("utf-8", "ignore")
    return str(value).replace("\x00", "").strip()


def _to_float(value: Any) -> float | None:
    try:
        if isinstance(value, (tuple, list)) and len(value) == 2:
            return float(value[0]) / float(value[1] or 1)
        if hasattr(value, "numerator") and hasattr(value, "denominator"):
            return float(value.numerator) / float(value.denominator or 1)
        return float(value)
    except (TypeError, ValueError, ZeroDivisionError):
        return None


def _gps_dms(value: Any) -> float | None:
    try:
        if isinstance(value, (tuple, list)):
            parts = [float(v) for v in value]
            if not parts:
                return None
            result = parts[0]
            if len(parts) > 1:
                result += parts[1] / 60.0
            if len(parts) > 2:
                result += parts[2] / 3600.0
            return result
        return float(value)
    except (TypeError, ValueError):
        return None


def _parse_exif_dt(value: Any) -> datetime | None:
    text = _clean_text(value)
    if not text:
        return None
    for fmt in (
        "%Y:%m:%d %H:%M:%S",
        "%Y-%m-%d %H:%M:%S",
        "%Y:%m:%d %H:%M",
        "%Y-%m-%d %H:%M",
        "%Y:%m:%d",
        "%Y-%m-%d",
        "%Y/%m/%d %H:%M:%S",
    ):
        try:
            dt = datetime.strptime(text[:19], fmt)
            if dt.year >= 1900:
                return dt
        except ValueError:
            continue
    return None


def _dt_from_filename(stem: str) -> datetime | None:
    match = _FILENAME_DT_RE.search(stem)
    if not match:
        return None
    try:
        year, month, day, hour, minute = [int(g) for g in match.groups()[:5]]
        second = int(match.group(6) or 0)
        return datetime(year, month, day, hour, minute, second)
    except (TypeError, ValueError):
        return None


def _dt_from_path(rel_path: str) -> datetime | None:
    match = _DATE_PREFIX_RE.search(rel_path)
    if match:
        try:
            return datetime(int(match.group(1)), int(match.group(2)), int(match.group(3)), 12, 0, 0)
        except ValueError:
            pass
    ym = _FOLDER_YM_RE.search(rel_path)
    if ym:
        try:
            return datetime(int(ym.group(1)), int(ym.group(2)), 1, 12, 0, 0)
        except ValueError:
            pass
    return None


def _format_exposure(value: Any) -> str:
    number = _to_float(value)
    if number is None or number <= 0:
        return ""
    if number >= 1:
        return f"{number:g} s"
    denominator = round(1 / number)
    return f"1/{denominator} s"


def _exif_details(exif: Any) -> dict[str, Any]:
    make = _clean_text(exif.get(271))
    model = _clean_text(exif.get(272))
    lens = _clean_text(exif.get(42036))
    iso_raw = exif.get(34855)
    iso = None
    if isinstance(iso_raw, (tuple, list)):
        iso_raw = iso_raw[0] if iso_raw else None
    try:
        iso = int(iso_raw) if iso_raw not in (None, "") else None
    except (TypeError, ValueError):
        iso = None
    f_number = _to_float(exif.get(33437))
    focal = _to_float(exif.get(37386))
    exposure = _format_exposure(exif.get(33434))
    return {
        "make": make,
        "model": model,
        "lens": lens,
        "iso": iso,
        "f_number": round(f_number, 1) if f_number else None,
        "exposure": exposure,
        "focal_length": round(focal, 1) if focal else None,
    }


def _gps(exif: Any) -> tuple[float | None, float | None]:
    try:
        gps_ifd = exif.get_ifd(34853)
    except Exception:
        return None, None
    if not gps_ifd:
        return None, None
    lat = _gps_dms(gps_ifd.get(2))
    lon = _gps_dms(gps_ifd.get(4))
    if lat is None or lon is None:
        return None, None
    lat_ref = _clean_text(gps_ifd.get(1)).upper()
    lon_ref = _clean_text(gps_ifd.get(3)).upper()
    if lat_ref.startswith("S"):
        lat = -lat
    if lon_ref.startswith("W"):
        lon = -lon
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        return None, None
    if abs(lat) < 0.000001 and abs(lon) < 0.000001:
        return None, None
    return round(lat, 7), round(lon, 7)


def _file_fingerprint(path: Path, size: int) -> str:
    """读取头尾片段做快速指纹，用于识别移动/重命名后的同一张照片。"""
    digest = hashlib.blake2b(digest_size=16)
    digest.update(str(size).encode("ascii"))
    with path.open("rb") as fh:
        digest.update(fh.read(512 * 1024))
        if size > 768 * 1024:
            fh.seek(-256 * 1024, os.SEEK_END)
            digest.update(fh.read(256 * 1024))
    return digest.hexdigest()


def _save_thumbnail(image: Image.Image, target: Path) -> None:
    image = ImageOps.exif_transpose(image)
    if image.mode in ("RGBA", "LA", "P"):
        rgba = image.convert("RGBA")
        background = Image.new("RGBA", rgba.size, (255, 255, 255, 255))
        image = Image.alpha_composite(background, rgba).convert("RGB")
    else:
        image = image.convert("RGB")
    image.thumbnail((760, 760), Image.Resampling.LANCZOS)
    target.parent.mkdir(parents=True, exist_ok=True)
    temp = target.with_suffix(".tmp")
    image.save(temp, "JPEG", quality=84, optimize=True, progressive=True)
    os.replace(temp, target)


def process_photo(path: Path, folder_path: Path, thumb_dir: Path) -> dict[str, Any]:
    """解析一张照片，返回可直接写入数据库的字段。"""
    try:
        stat = path.stat()
    except OSError as exc:
        raise PhotoError(f"无法读取文件: {exc}") from exc

    try:
        raw = is_raw(path)
        with open_image_source(path) as (im, exif, original_size):
            if not raw:
                im.seek(0)
            fmt = (path.suffix.lstrip(".") if raw else (im.format or path.suffix.lstrip("."))).upper()
            if exif is None:
                exif = im.getexif()
            orientation = int(exif.get(274, 1) or 1)
            width, height = original_size
            details = _exif_details(exif)
            lat, lon = _gps(exif)

            exif_dt = None
            for tag in (36867, 36868, 306):
                exif_dt = _parse_exif_dt(exif.get(tag))
                if exif_dt:
                    break

            taken_dt: datetime | None = exif_dt
            taken_source = "exif"
            if taken_dt is None:
                taken_dt = _dt_from_filename(path.stem)
                taken_source = "filename"
            if taken_dt is None:
                try:
                    rel_for_date = str(path.relative_to(folder_path))
                except ValueError:
                    rel_for_date = path.name
                taken_dt = _dt_from_path(rel_for_date)
                taken_source = "folder"
            if taken_dt is None:
                taken_dt = datetime.fromtimestamp(stat.st_mtime)
                taken_source = "file"

            if orientation in (5, 6, 7, 8):
                width, height = height, width

            thumb_name = hashlib.blake2b(str(path).encode("utf-8"), digest_size=10).hexdigest() + ".jpg"
            thumb_path = thumb_dir / thumb_name
            _save_thumbnail(im, thumb_path)

            # 分析用原图（内部会缩放），保留 EXIF 方向
            visual = analyze_image(im)
            content_hashes = perceptual_hashes(im)

            exif_json = {
                "format": fmt,
                "orientation": orientation,
                "taken_source": taken_source,
                "gps": {"lat": lat, "lon": lon} if lat is not None else None,
                "width": width,
                "height": height,
                **details,
            }
    except PhotoError:
        raise
    except Exception as exc:  # Pillow 对损坏文件会抛各种异常
        raise PhotoError(f"无法解码图片: {exc}") from exc

    ext = path.suffix.lower()
    return {
        "path": str(path),
        "filename": path.name,
        "ext": ext,
        "size": stat.st_size,
        "mtime": float(stat.st_mtime),
        "width": width,
        "height": height,
        "orientation": orientation,
        "taken_at": taken_dt.strftime("%Y-%m-%dT%H:%M:%S"),
        "taken_source": taken_source,
        "camera_make": details["make"],
        "camera_model": details["model"],
        "lens": details["lens"],
        "iso": details["iso"],
        "f_number": details["f_number"],
        "exposure": details["exposure"],
        "focal_length": details["focal_length"],
        "gps_lat": lat,
        "gps_lon": lon,
        "thumb_name": thumb_name,
        "dominant_color": visual.get("dominant", "#22262e"),
        "visual_json": json.dumps(visual, ensure_ascii=False, separators=(",", ":")),
        "exif_json": json.dumps(exif_json, ensure_ascii=False, separators=(",", ":")),
        "file_hash": _file_fingerprint(path, stat.st_size),
        "phash": content_hashes["phash"],
        "dhash": content_hashes["dhash"],
        "ahash": content_hashes["ahash"],
        "color_sig": content_hashes["color_sig"],
    }
