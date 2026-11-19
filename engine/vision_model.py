"""本地视觉模型识别：通过 Ollama HTTP API 调用 qwen3-vl。

设计原则：
- 只访问本机 127.0.0.1 的 Ollama 服务，照片不离开用户电脑；
- 使用 Python 标准库 urllib，不引入 requests 等额外依赖；
- 输出受控词表标签 + 简短描述，作为 source=ai 的独立标签来源写入，
  手动标签仍然优先（由 tags.attach_tag 保证）；
- 任何 failure 都以 VisionError 抛出，由上层决定是否记为失败，不中断扫描。
"""
from __future__ import annotations

import base64
import io
import json
import re
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

from PIL import Image, ImageOps

# 受控词表：让模型从固定集合里挑，避免每次标签名称漂移、无法聚合。
TAG_VOCAB = [
    "人物", "人像", "自拍", "合影", "儿童", "宠物", "猫", "狗", "鸟", "昆虫",
    "美食", "蛋糕", "咖啡", "酒水", "水果", "蔬菜", "食材",
    "建筑", "城市", "街景", "夜景", "室内", "家居", "办公室",
    "天空", "云", "海边", "沙滩", "湖泊", "河流", "瀑布", "山", "森林", "草原",
    "花草", "绿植", "树木", "雪景", "日出", "日落", "秋叶", "樱花",
    "文档", "截图", "屏幕", "文字", "票据", "图表", "书籍",
    "汽车", "交通", "火车", "飞机", "船", "自行车",
    "婚礼", "聚会", "运动", "玩具", "艺术品", "首饰", "美妆",
    "黑白", "微距", "倒影", "雾气", "雨景", "火焰",
]

PROMPT_TEMPLATE = """你是照片内容识别助手。请只根据画面里确实可见的内容，从下面的候选标签中选择 1 到 {max_tags} 个最贴切的标签，并用一句不超过 30 字的中文描述照片。

候选标签（只能从中选择，不要自造）：
{vocab}

要求：
- 只输出一个 JSON 对象，不要解释、不要 Markdown 代码块。
- 格式：{{"tags":[{{"name":"标签名","confidence":0.0到1.0的数字}}],"description":"一句话描述"}}
- 置信度表示你对该标签的把握程度；没有把握的标签宁可不选。
- 如果无法判断，tags 返回空数组，description 写"无法识别画面内容"。

照片："""


class VisionError(Exception):
    """视觉模型调用失败。"""


def _host_base(host: str) -> str:
    return (host or "http://127.0.0.1:11434").strip().rstrip("/")


def _safe_int(value: Any, default: int, low: int, high: int) -> int:
    try:
        return max(low, min(high, int(value)))
    except (TypeError, ValueError):
        return default


def check_service(host: str, timeout: float = 3.0) -> dict[str, Any]:
    """探测 Ollama 是否在线，返回 {"online", "models", "error"}。"""
    base = _host_base(host)
    parsed = urllib.parse.urlparse(base)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        return {"online": False, "models": [], "error": "服务地址无效"}
    try:
        with urllib.request.urlopen(base + "/api/tags", timeout=timeout) as response:
            data = json.loads(response.read().decode("utf-8"))
        models = [str(item.get("name") or "") for item in data.get("models", [])]
        return {"online": True, "models": models, "error": ""}
    except Exception as exc:
        return {"online": False, "models": [], "error": f"无法连接 Ollama：{exc}"}


def model_available(host: str, model: str, timeout: float = 3.0) -> bool:
    status = check_service(host, timeout)
    if not status["online"]:
        return False
    target = (model or "").strip()
    if not target:
        return False
    base = target.split(":")[0] + ":"
    return any(name == target or name.startswith(base) for name in status["models"])


def _encode_image(path: Path, max_side: int) -> str:
    """读图 -> 方向校正 -> 缩放 -> JPEG -> base64，控制上传体积。"""
    try:
        with Image.open(path) as image:
            image = ImageOps.exif_transpose(image)
            if image.mode in ("RGBA", "LA", "P"):
                rgba = image.convert("RGBA")
                background = Image.new("RGBA", rgba.size, (255, 255, 255, 255))
                image = Image.alpha_composite(background, rgba)
            image = image.convert("RGB")
            image.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
            buffer = io.BytesIO()
            image.save(buffer, "JPEG", quality=82, optimize=True)
            return base64.b64encode(buffer.getvalue()).decode("ascii")
    except Exception as exc:
        raise VisionError(f"无法读取图片：{exc}") from exc


def _extract_json(text: str) -> dict[str, Any]:
    """容错解析模型输出：容忍代码块、前后解释文字和中性标签包裹。"""
    if not isinstance(text, str) or not text.strip():
        raise VisionError("模型返回空内容")
    cleaned = text.strip()
    fenced = re.search(r"```(?:json)?\s*(.*?)```", cleaned, re.DOTALL | re.IGNORECASE)
    if fenced:
        cleaned = fenced.group(1).strip()
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start < 0 or end <= start:
        raise VisionError("模型没有返回 JSON 对象")
    try:
        data = json.loads(cleaned[start:end + 1])
    except json.JSONDecodeError as exc:
        raise VisionError(f"模型输出不是合法 JSON：{exc}") from exc
    if not isinstance(data, dict):
        raise VisionError("模型输出格式不正确")
    return data


def _normalize_result(data: dict[str, Any], max_tags: int) -> dict[str, Any]:
    vocab = set(TAG_VOCAB)
    tags: list[dict[str, Any]] = []
    seen: set[str] = set()
    raw_tags = data.get("tags") or []
    if not isinstance(raw_tags, list):
        raw_tags = []
    for item in raw_tags:
        if isinstance(item, str):
            name, confidence = item.strip(), None
        elif isinstance(item, dict):
            name = str(item.get("name") or item.get("tag") or "").strip()
            confidence = item.get("confidence")
        else:
            continue
        if not name or name not in vocab or name in seen:
            continue
        try:
            score = float(confidence) if confidence is not None else 0.8
        except (TypeError, ValueError):
            score = 0.8
        score = max(0.0, min(1.0, score))
        if score < 0.35:
            continue
        tags.append({"name": name, "confidence": round(score, 2)})
        seen.add(name)
        if len(tags) >= max_tags:
            break
    description = str(data.get("description") or data.get("desc") or "").strip()[:120]
    tags.sort(key=lambda item: item["confidence"], reverse=True)
    return {"tags": tags, "description": description}


def recognize_image(path: Path, *, host: str, model: str, max_side: int,
                    max_tags: int, timeout: int) -> dict[str, Any]:
    """识别单张照片，返回 {"tags", "description"}。"""
    base = _host_base(host)
    image_b64 = _encode_image(path, _safe_int(max_side, 768, 256, 1536))
    prompt = PROMPT_TEMPLATE.format(
        max_tags=_safe_int(max_tags, 5, 1, 10), vocab="、".join(TAG_VOCAB)
    )
    payload = {
        "model": model,
        "messages": [{"role": "user", "content": prompt, "images": [image_b64]}],
        "stream": False,
        "format": "json",
        "options": {"temperature": 0.1},
    }
    request = urllib.request.Request(
        base + "/api/chat",
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            body = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = ""
        try:
            detail = exc.read().decode("utf-8", "replace")[:300]
        except Exception:
            pass
        raise VisionError(f"Ollama 返回 HTTP {exc.code}：{detail}") from exc
    except Exception as exc:
        raise VisionError(f"调用 Ollama 失败：{exc}") from exc
    try:
        content = body["message"]["content"]
    except (KeyError, TypeError):
        raise VisionError("Ollama 响应缺少 message.content")
    return _normalize_result(_extract_json(content), _safe_int(max_tags, 5, 1, 10))
