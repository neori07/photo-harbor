"""感知哈希与颜色签名：用于识别同一张图的不同尺寸 / 压缩版本。"""
from __future__ import annotations

from pathlib import Path

import numpy as np
from PIL import Image, ImageOps

_DCT_CACHE: dict[int, np.ndarray] = {}


def _dct_matrix(size: int) -> np.ndarray:
    matrix = _DCT_CACHE.get(size)
    if matrix is None:
        k = np.arange(size, dtype=np.float32)[:, None]
        x = np.arange(size, dtype=np.float32)[None, :]
        matrix = np.cos(np.pi * (2 * x + 1) * k / (2 * size)) * np.sqrt(2.0 / size)
        matrix[0, :] = np.sqrt(1.0 / size)
        _DCT_CACHE[size] = matrix
    return matrix


def _to_rgb(image: Image.Image) -> Image.Image:
    image = ImageOps.exif_transpose(image)
    if image.mode in ("RGBA", "LA", "P"):
        rgba = image.convert("RGBA")
        background = Image.new("RGBA", rgba.size, (255, 255, 255, 255))
        image = Image.alpha_composite(background, rgba)
    return image.convert("RGB")


def _pack_bits(bits: np.ndarray) -> str:
    value = 0
    for bit in bits.reshape(-1):
        value = (value << 1) | int(bool(bit))
    return f"{value:016x}"


def _resize(image: Image.Image, size: tuple[int, int]) -> Image.Image:
    return image.resize(size, Image.Resampling.LANCZOS)


def perceptual_hashes(image: Image.Image) -> dict[str, str]:
    rgb = _to_rgb(image)
    rgb.thumbnail((512, 512), Image.Resampling.LANCZOS)

    # pHash：32x32 灰度 -> DCT -> 低频 8x8 -> 中位数二值化
    gray = ImageOps.grayscale(rgb)
    small = _resize(gray, (32, 32))
    arr = np.asarray(small, dtype=np.float32)
    dct = _dct_matrix(32) @ arr @ _dct_matrix(32).T
    low = dct[:8, :8].reshape(-1)
    threshold = float(np.median(low[1:]))
    phash = _pack_bits(low > threshold)

    # dHash：9x8，比较左右像素
    dsmall = _resize(gray, (9, 8))
    darr = np.asarray(dsmall, dtype=np.int16)
    dhash = _pack_bits(darr[:, 1:] > darr[:, :-1])

    # aHash：8x8 均值
    asmall = _resize(gray, (8, 8))
    aarr = np.asarray(asmall, dtype=np.float32)
    ahash = _pack_bits(aarr > float(aarr.mean()))

    # 4x4 颜色签名：容忍尺寸/压缩，但能区分结构相似、内容不同的图
    color = _resize(rgb, (4, 4))
    color_sig = bytes(np.asarray(color, dtype=np.uint8).reshape(-1)).hex()
    return {"phash": phash, "dhash": dhash, "ahash": ahash, "color_sig": color_sig}


def hashes_from_path(path: Path) -> dict[str, str]:
    with Image.open(path) as image:
        image.seek(0)
        return perceptual_hashes(image)


def hamming_hex(a: str | None, b: str | None) -> int:
    if not a or not b:
        return 64
    try:
        return (int(a, 16) ^ int(b, 16)).bit_count()
    except ValueError:
        return 64


def color_distance(a: str | None, b: str | None) -> float:
    if not a or not b:
        return 255.0
    try:
        left = bytes.fromhex(a)
        right = bytes.fromhex(b)
    except ValueError:
        return 255.0
    if len(left) != len(right) or not left:
        return 255.0
    return float(np.abs(np.frombuffer(left, dtype=np.uint8).astype(np.int16)
                        - np.frombuffer(right, dtype=np.uint8).astype(np.int16)).mean())
