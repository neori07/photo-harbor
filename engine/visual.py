"""离线画面分析 v2。

目标不是“什么都能识别”，而是在不联网、不依赖模型的前提下，尽量提高标签的
**精确率**：宁可漏掉，也不要把红叶标成人像、把沙滩标成美食。

特征包括：
- HSV 色彩区域与 3x3 布局
- 从顶部连通的天空区域、下半部的水面区域
- 肤色连通域 + 眼睛暗斑，判断人脸结构
- 文字行结构（文档 / 截图）
- 建筑的水平/垂直边缘与方向一致性
- 夜景中的高亮灯点

输出带置信度、来源“画面”的标签，前端以虚线显示，用户可随时删除。
"""
from __future__ import annotations

import colorsys
from collections import deque
from typing import Any

import numpy as np
from PIL import Image, ImageFilter, ImageOps

ANALYSIS_VERSION = 2

TAG_PRIORITY = {
    "文档": 100, "海边": 96, "雪景": 92, "人像": 90, "城市夜景": 88,
    "夜景": 84, "美食": 80, "建筑": 76, "黑白": 70,
    "天空": 66, "水面": 64, "绿植": 62, "自然": 40,
}


def _clamp(value: float, low: float = 0.0, high: float = 1.0) -> float:
    return max(low, min(high, value))


def _ratio(mask: np.ndarray) -> float:
    return float(mask.mean()) if mask.size else 0.0


def _to_rgb(image: Image.Image) -> Image.Image:
    image = ImageOps.exif_transpose(image)
    if image.mode in ("RGBA", "LA", "P"):
        rgba = image.convert("RGBA")
        background = Image.new("RGBA", rgba.size, (255, 255, 255, 255))
        image = Image.alpha_composite(background, rgba)
    return image.convert("RGB")


def dominant_color(image: Image.Image) -> str:
    try:
        small = image.convert("RGB").resize((48, 48), Image.Resampling.BILINEAR)
        quant = small.quantize(colors=6, method=Image.Quantize.MEDIANCUT)
        palette = quant.getpalette() or []
        candidates = []
        for count, idx in quant.getcolors(48 * 48) or []:
            r, g, b = palette[idx * 3: idx * 3 + 3]
            _, sat, val = colorsys.rgb_to_hsv(r / 255, g / 255, b / 255)
            score = count * (0.5 + sat) * (0.4 + val)
            if val < 0.08 or val > 0.96:
                score *= 0.4
            candidates.append((score, (r, g, b)))
        if candidates:
            _, (r, g, b) = max(candidates, key=lambda item: item[0])
            return "#{:02x}{:02x}{:02x}".format(
                int(min(255, r * 0.75 + 20)),
                int(min(255, g * 0.75 + 20)),
                int(min(255, b * 0.75 + 22)),
            )
    except Exception:
        pass
    try:
        avg = np.asarray(image.convert("RGB").resize((1, 1)))[0, 0]
        return "#{:02x}{:02x}{:02x}".format(*[int(v) for v in avg])
    except Exception:
        return "#22262e"


def _components(mask: np.ndarray, max_components: int = 80) -> list[dict[str, Any]]:
    """4 邻域连通域；返回面积、bbox、填充率、质心。"""
    height, width = mask.shape
    visited = np.zeros_like(mask, dtype=bool)
    result: list[dict[str, Any]] = []
    for y in range(height):
        for x in range(width):
            if not mask[y, x] or visited[y, x]:
                continue
            stack = [(y, x)]
            visited[y, x] = True
            min_y = max_y = y
            min_x = max_x = x
            area = 0
            sum_x = sum_y = 0
            while stack:
                cy, cx = stack.pop()
                area += 1
                sum_x += cx
                sum_y += cy
                if cy < min_y: min_y = cy
                if cy > max_y: max_y = cy
                if cx < min_x: min_x = cx
                if cx > max_x: max_x = cx
                for ny, nx in ((cy - 1, cx), (cy + 1, cx), (cy, cx - 1), (cy, cx + 1)):
                    if 0 <= ny < height and 0 <= nx < width and mask[ny, nx] and not visited[ny, nx]:
                        visited[ny, nx] = True
                        stack.append((ny, nx))
            bw = max_x - min_x + 1
            bh = max_y - min_y + 1
            result.append({
                "area": area,
                "x": min_x, "y": min_y, "w": bw, "h": bh,
                "cx": sum_x / area, "cy": sum_y / area,
                "fill": area / max(1, bw * bh),
            })
            if len(result) >= max_components:
                return result
    return result


def _face_features(skin_mask: np.ndarray, gray: np.ndarray,
                   skin_sat: float) -> dict[str, Any]:
    """肤色连通域 + 两个眼睛暗斑；没有结构支撑时宁可返回无人脸。"""
    h, w = skin_mask.shape
    scale = min(1.0, 192 / max(h, w))
    if scale < 1.0:
        size = (max(1, int(w * scale)), max(1, int(h * scale)))
        mask_img = Image.fromarray((skin_mask * 255).astype(np.uint8)).resize(size, Image.Resampling.NEAREST)
        gray_img = Image.fromarray(gray.astype(np.uint8)).resize(size, Image.Resampling.BILINEAR)
        mask = np.asarray(mask_img) > 0
        small_gray = np.asarray(gray_img, dtype=np.float32)
    else:
        mask = skin_mask
        small_gray = gray
    mask_img = Image.fromarray((mask * 255).astype(np.uint8))
    mask = np.asarray(mask_img.filter(ImageFilter.MaxFilter(5)).filter(ImageFilter.MinFilter(5))) > 0
    sh, sw = mask.shape
    comps = _components(mask, max_components=20)
    if not comps:
        return {"face": 0.0, "skin": _ratio(skin_mask), "aspect": 0.0, "eyes": False}
    face = max(comps, key=lambda comp: comp["area"])
    bbox_w = face["w"] / sw
    bbox_h = face["h"] / sh
    aspect = bbox_h / max(0.001, bbox_w)
    shape_ok = (
        0.9 <= aspect <= 2.4
        and 0.07 <= bbox_w <= 0.62
        and 0.10 <= bbox_h <= 0.86
        and face["fill"] >= 0.34
        and face["area"] / (sw * sh) >= 0.012
    )
    eyes = False
    if shape_ok:
        x0, y0 = face["x"], face["y"]
        eye_zone = small_gray[y0:y0 + max(2, int(face["h"] * 0.58)), x0:x0 + face["w"]]
        dark = eye_zone < max(55.0, float(np.mean(eye_zone)) * 0.58)
        eye_comps = [
            comp for comp in _components(dark, max_components=40)
            if 1 <= comp["area"] <= max(8, int(face["area"] * 0.08))
        ]
        for i in range(len(eye_comps)):
            for j in range(i + 1, len(eye_comps)):
                a, b = eye_comps[i], eye_comps[j]
                dx = abs(a["cx"] - b["cx"])
                dy = abs(a["cy"] - b["cy"])
                if 0.18 * face["w"] <= dx <= 0.72 * face["w"] and dy <= 0.20 * face["h"]:
                    if 0.35 <= a["area"] / max(1, b["area"]) <= 2.8:
                        eyes = True
                        break
            if eyes:
                break
    skin_ratio = _ratio(skin_mask)
    face_score = 0.0
    if shape_ok and skin_sat <= 0.66:
        face_score = 0.42 + min(0.18, skin_ratio * 1.1) + (0.18 if eyes else 0.0)
        if not eyes and skin_ratio < 0.12:
            face_score = 0.0
    return {
        "face": round(_clamp(face_score), 3),
        "skin": round(skin_ratio, 4),
        "aspect": round(aspect, 3),
        "eyes": eyes,
        "bbox_w": round(bbox_w, 3),
        "bbox_h": round(bbox_h, 3),
    }


def _text_score(gray: np.ndarray) -> float:
    """文字行检测：横向明暗跳变密集的行占比。"""
    height, width = gray.shape
    if width < 8:
        return 0.0
    bright = gray > max(170, float(gray.mean()) * 1.12)
    dark = gray < min(90, float(gray.mean()) * 0.72)
    scores = []
    for mask in (bright, dark):
        transitions = np.abs(np.diff(mask.astype(np.int16), axis=1)).sum(axis=1)
        rows = (transitions > max(4, width * 0.025)).mean()
        scores.append(rows)
    return float(round(min(1.0, max(scores) * 3.2), 4))


def _line_features(gray: np.ndarray) -> tuple[float, float, float]:
    """返回 (线条占比, 方向集中度, 边缘密度)。"""
    if gray.shape[0] < 4 or gray.shape[1] < 4:
        return 0.0, 0.0, 0.0
    gy, gx = np.gradient(gray.astype(np.float32))
    magnitude = np.hypot(gx, gy)
    edge_density = float((magnitude > 30).mean())
    vertical = float((np.abs(gx) > 22).mean())
    horizontal = float((np.abs(gy) > 22).mean())
    weight = magnitude > 32
    if not weight.any():
        return max(vertical, horizontal), 0.0, edge_density
    angles = (np.arctan2(gy[weight], gx[weight]) + np.pi / 2) % np.pi
    hist, _ = np.histogram(angles, bins=12, range=(0, np.pi))
    total = hist.sum() or 1
    top = np.sort(hist)[-2:].sum() / total
    return max(vertical, horizontal), float(top), edge_density


def analyze_image(image: Image.Image) -> dict[str, Any]:
    rgb = _to_rgb(image)
    work = rgb.copy()
    work.thumbnail((384, 384), Image.Resampling.LANCZOS)
    arr = np.asarray(work, dtype=np.float32)
    gray = np.asarray(ImageOps.grayscale(work), dtype=np.float32)
    hsv = np.asarray(work.convert("HSV"), dtype=np.float32)
    hue = hsv[..., 0] * (360.0 / 255.0)
    sat = hsv[..., 1] / 255.0
    val = hsv[..., 2] / 255.0
    r, g, b = arr[..., 0], arr[..., 1], arr[..., 2]
    height, width = gray.shape

    brightness = float(gray.mean() / 255.0)
    contrast = float(gray.std() / 255.0)
    saturation = float(sat.mean())
    warmth = float((r.mean() - b.mean()) / 255.0)
    colorfulness = float(
        (np.std(r - g) + np.std(r - b) + np.std(g - b)) / (3 * 255.0)
    )
    dark_ratio = _ratio(gray < 45)
    bright_ratio = _ratio(gray > 220)

    # ---- 区域色彩 ----
    bottom = int(height * 0.55)
    bottom_mask = np.zeros((height, width), dtype=bool)
    bottom_mask[bottom:, :] = True
    center_mask = np.zeros((height, width), dtype=bool)
    center_mask[int(height * 0.16):int(height * 0.86), int(width * 0.16):int(width * 0.86)] = True

    green_mask = (hue >= 65) & (hue <= 175) & (sat >= 0.14) & (val >= 0.10)
    blue_mask = (hue >= 175) & (hue <= 255) & (sat >= 0.12) & (val >= 0.10)
    warm_mask = ((hue <= 50) | (hue >= 330)) & (sat >= 0.20) & (val >= 0.20)
    sand_mask = (hue >= 15) & (hue <= 55) & (sat >= 0.10) & (sat <= 0.60) & (val >= 0.30)

    sky_like = blue_mask | ((val >= 0.75) & (sat <= 0.13))
    sky_connected = np.logical_and.accumulate(sky_like, axis=0)
    sky = _ratio(sky_connected)
    water_mask = (
        ((hue >= 170) & (hue <= 255) & (sat >= 0.12) & (val >= 0.12))
        | ((hue >= 145) & (hue < 170) & (sat >= 0.18) & (val >= 0.15))
    )
    water = _ratio(water_mask & bottom_mask)
    sand = _ratio(sand_mask & bottom_mask)
    green = _ratio(green_mask)
    warm = _ratio(warm_mask)
    warm_center = _ratio(warm_mask & center_mask)
    lights = _ratio((val > 0.82) & (sat > 0.15))

    # ---- 肤色 / 人脸 ----
    skin_rgb = (
        (r > 95) & (g > 38) & (b > 18) & (r > g) & (r > b)
        & ((r - g) > 12) & ((r - b) > 18) & (np.abs(r - g) < 95)
    )
    skin_hsv = (((hue <= 48) | (hue >= 345)) & (sat >= 0.12) & (sat <= 0.66)
                & (val >= 0.24) & (val <= 0.97))
    skin_mask = skin_rgb & skin_hsv & center_mask
    skin_sat = float(sat[skin_mask].mean()) if skin_mask.any() else 0.0
    face = _face_features(skin_mask, gray, skin_sat)

    # ---- 文字 / 线条 ----
    text = _text_score(gray)
    line_ratio, line_peak, edge_density = _line_features(gray)
    gray_gy = np.abs(np.gradient(gray.astype(np.float32))[0])
    bottom_edge = _ratio((gray_gy > 10) & bottom_mask)
    water_region = water_mask & bottom_mask
    water_texture = _ratio((gray_gy > 7) & water_region)
    sky_sat = float(sat[sky_connected].mean()) if sky_connected.any() else 0.0
    if edge_density < 0.008:
        # 兼容旧 UI 的“边缘密度”条：用简单阈值再算一次
        edge_density = _ratio(
            np.asarray(Image.fromarray(gray.astype(np.uint8)).filter(ImageFilter.FIND_EDGES)) > 42
        )

    is_document = (
        saturation < 0.12
        and brightness > 0.60
        and bright_ratio > 0.28
        and ((text > 0.20 and line_peak > 0.40) or edge_density > 0.09)
        and contrast > 0.08
    )
    is_bw = saturation < 0.075 and colorfulness < 0.030 and not is_document

    metrics = {
        "brightness": round(brightness, 4),
        "saturation": round(saturation, 4),
        "contrast": round(contrast, 4),
        "warmth": round(warmth, 4),
        "colorfulness": round(colorfulness, 4),
        "green": round(green, 4),
        "blue": round(_ratio(blue_mask), 4),
        "warm": round(warm, 4),
        "warm_center": round(warm_center, 4),
        "sky": round(sky, 4),
        "water": round(water, 4),
        "sand": round(sand, 4),
        "skin": round(face["skin"], 4),
        "skin_aspect": face["aspect"],
        "face": face["face"],
        "eyes": bool(face["eyes"]),
        "text": text,
        "line": round(line_ratio, 4),
        "line_peak": round(line_peak, 4),
        "edges": round(edge_density, 4),
        "dark": round(dark_ratio, 4),
        "bright": round(bright_ratio, 4),
        "lights": round(lights, 4),
        "bottom_edge": round(bottom_edge, 4),
        "water_texture": round(water_texture, 4),
        "sky_sat": round(sky_sat, 4),
        "center_saturation": round(float(sat[center_mask].mean()) if center_mask.any() else 0.0, 4),
    }

    candidates: list[dict[str, Any]] = []

    def add(name: str, score: float, reason: str, kind: str = "scene") -> None:
        if score >= 0.45:
            candidates.append({
                "name": name,
                "confidence": round(_clamp(score, 0.45, 0.92), 2),
                "reason": reason,
                "kind": kind,
            })

    if is_document:
        add("文档", 0.68 + min(0.18, text * 0.3 + edge_density), "浅色背景 + 密集文字行结构", "scene")

    if is_bw:
        add("黑白", 0.58 + (0.075 - saturation) * 3, "画面几乎没有色彩", "scene")

    # 海边：天空 + 水面 + 沙滩三个区域同时存在
    beach = (sky > 0.15 and water > 0.10 and sand > 0.10) or (water > 0.30 and sand > 0.12)
    if beach:
        add("海边", 0.58 + min(0.12, sand * 0.8) + min(0.08, water * 0.2),
            "上部天空 / 中部水面 / 下部沙色区域同时出现", "scene")

    if (
        not is_document
        and brightness > 0.66
        and saturation < 0.18
        and sky > 0.40
        and bright_ratio > 0.18
        and warmth < 0.03
        and green < 0.18
        and edge_density < 0.14
    ):
        add("雪景", 0.46 + (brightness - 0.66) * 1.4 + (0.18 - saturation) * 1.2 + bright_ratio * 0.2,
            "高亮 + 低饱和 + 大面积浅色", "scene")

    night = (brightness < 0.27 or dark_ratio > 0.45) and (lights > 0.0008 or dark_ratio > 0.55)
    if not is_document and night:
        night_score = 0.40 + max(0.0, 0.27 - brightness) * 1.7 + dark_ratio * 0.3
        if line_ratio > 0.045 and lights > 0.001:
            add("城市夜景", min(0.88, night_score + 0.05), "暗背景 + 建筑线条 + 高亮灯点", "scene")
        else:
            add("夜景", night_score, f"暗部占比约 {dark_ratio * 100:.0f}%", "scene")

    if not is_document and face["face"] >= 0.48:
        reason = "中央人脸结构（肤色连通域" + (" + 双眼暗斑" if face["eyes"] else "") + "）"
        add("人像", 0.44 + face["face"] * 0.45, reason, "scene")

    if (
        not is_document
        and sky > 0.20
        and sky_sat < 0.72
        and (_ratio(blue_mask) > 0.025 or (sky > 0.55 and warmth < -0.03))
    ):
        add("天空", min(0.86, 0.38 + sky * 1.0), f"从顶部连通的天空区域约 {sky * 100:.0f}%", "scene")
    if water > 0.12 and sky_sat < 0.80 and line_ratio < 0.06 and water_texture > 0.008:
        add("水面", min(0.84, 0.36 + water * 0.95), f"下半部蓝 / 青色区域约 {water * 100:.0f}%", "scene")
    if green > 0.16:
        add("绿植", min(0.86, 0.36 + green * 1.35), f"绿色区域约 {green * 100:.0f}%", "scene")

    if not is_document and (
        green > 0.20
        or (water > 0.25 and water_texture > 0.008 and sky_sat < 0.80)
        or (sky > 0.45 and _ratio(blue_mask) > 0.12 and sky_sat < 0.80)
    ):
        add("自然", min(0.86, 0.32 + green * 1.1 + water * 0.25 + sky * 0.18),
            "以绿植 / 天空 / 水面为主", "scene")

    if (
        not is_document
        and 0.28 < warm_center < 0.72
        and metrics["center_saturation"] > 0.26
        and brightness > 0.30
        and contrast > 0.18
        and 0.012 < edge_density < 0.22
        and colorfulness < 0.11
        and _ratio(blue_mask) < 0.15
        and green < 0.15
        and warmth < 0.22
    ):
        add("美食", 0.38 + warm_center * 0.42 + metrics["center_saturation"] * 0.18,
            "暖色、高饱和的中心主体", "scene")

    if (
        not is_document
        and line_ratio > 0.12
        and line_peak > 0.42
        and saturation < 0.30
        and edge_density > 0.07
    ):
        add("建筑", min(0.84, 0.38 + line_ratio * 0.8 + line_peak * 0.2),
            "大量水平 / 垂直边缘，方向集中", "scene")

    if not is_document:
        if warmth > 0.11 and saturation > 0.17:
            add("暖色调", min(0.88, 0.38 + warmth * 2.1), f"整体偏暖（R-B {warmth * 255:+.0f}）", "mood")
        elif warmth < -0.10 and saturation > 0.13:
            add("冷色调", min(0.86, 0.38 + abs(warmth) * 2.1), f"整体偏冷（R-B {warmth * 255:+.0f}）", "mood")
        if brightness < 0.27:
            add("暗调", 0.38 + (0.27 - brightness) * 1.5, "整体亮度偏低", "mood")
        elif brightness > 0.74:
            add("明亮", 0.38 + (brightness - 0.74) * 1.4, "整体亮度偏高", "mood")
        if contrast > 0.26:
            add("高对比", 0.36 + (contrast - 0.26) * 1.8, "明暗反差明显", "mood")
        if saturation < 0.12 and not is_bw:
            add("低饱和", 0.36 + (0.12 - saturation) * 1.4, "色彩克制、接近灰调", "mood")

    scene = sorted(
        [item for item in candidates if item["kind"] == "scene"],
        key=lambda item: (TAG_PRIORITY.get(item["name"], 0), item["confidence"]),
        reverse=True,
    )
    mood = sorted(
        [item for item in candidates if item["kind"] == "mood"],
        key=lambda item: item["confidence"], reverse=True,
    )

    selected: list[dict[str, Any]] = []
    names: set[str] = set()
    specific_nature = {"海边", "雪景", "天空", "水面", "绿植"}

    if is_document:
        selected = [item for item in scene if item["name"] == "文档"][:1]
        names = {"文档"}
    else:
        for item in scene:
            name = item["name"]
            if name in names:
                continue
            if name == "自然" and (names & specific_nature):
                continue
            if name in ("夜景", "城市夜景") and "城市夜景" in names:
                continue
            if name in ("夜景", "城市夜景") and "人像" in names:
                continue
            if name in ("天空", "水面", "绿植", "自然") and "城市夜景" in names:
                continue
            if name == "人像" and ({"夜景", "城市夜景"} & names):
                # 人像优先于“夜景”猜测
                selected = [entry for entry in selected if entry["name"] not in ("夜景", "城市夜景")]
                names.discard("夜景")
                names.discard("城市夜景")
                names.add("人像")
                selected.append(item)
                continue
            selected.append(item)
            names.add(name)
            if len(selected) >= 4:
                break

    if not is_document and "黑白" not in names:
        for item in mood:
            if item["name"] in names:
                continue
            if item["name"] == "暗调" and ("夜景" in names or "城市夜景" in names):
                continue
            if item["name"] == "明亮" and "雪景" in names:
                continue
            if item["name"] == "低饱和" and "黑白" in names:
                continue
            selected.append(item)
            names.add(item["name"])
            break

    return {
        "version": ANALYSIS_VERSION,
        "metrics": metrics,
        "tags": selected,
        "dominant": dominant_color(rgb),
    }


def label_for_source(source: str) -> str:
    return {
        "manual": "手动",
        "folder": "文件夹",
        "filename": "文件名",
        "visual": "画面",
        "place": "地点",
    }.get(source or "", "自动")
