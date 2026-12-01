"""本地视觉模型识别：通过 Ollama HTTP API 调用 qwen3-vl。

设计原则：
- provider=ollama：只访问本机 Ollama，照片不离开用户电脑（默认）；
- provider=openai：调用 OpenAI 兼容在线视觉 API（通义千问 VL / OpenAI / Gemini /
  Ollama 云等），照片会上传到用户自己填写的服务商，费用与隐私由用户自行决定；
- 使用 Python 标准库 urllib，不引入 requests 等额外依赖；
- 输出主体大类 + 类内受控标签 + 简短描述，先判主体再分类以提升精度；
  结果作为 source=ai 的独立标签来源写入，手动标签仍然优先（由 tags.attach_tag 保证）；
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

# 分层受控词表：先判定画面主体所属的大类，再只在该大类内部挑选细分标签。
# 这样约束模型"先观察主体、后分类"，避免跨大类混选导致的识别精度问题。
CATEGORY_VOCAB: dict[str, list[str]] = {
    "人物": ["人像", "自拍", "合影", "儿童", "婴儿", "老人", "婚纱", "婚礼", "聚会", "人群", "工作照"],
    "动物": ["宠物", "猫", "狗", "鸟", "昆虫", "鱼", "野生动物", "马", "动物园"],
    "自然": ["天空", "云", "海边", "沙滩", "湖泊", "河流", "瀑布", "山", "森林", "草原",
             "花草", "绿植", "树木", "雪景", "日出", "日落", "秋叶", "樱花", "星空",
             "雾气", "雨景", "月亮", "倒影"],
    "建筑": ["建筑", "城市", "街景", "夜景", "室内", "家居", "办公室", "酒店", "客房", "民宿", "古迹", "寺庙", "桥梁", "地标"],
    "设计": ["艺术品", "绘画", "油画", "插画", "素描", "水彩", "海报", "Logo", "UI界面", "排版", "抽象", "对称", "极简", "手作"],
    "美食": ["美食", "蛋糕", "咖啡", "酒水", "水果", "蔬菜", "食材", "中餐", "西餐", "甜点", "餐桌"],
    "交通": ["汽车", "交通", "火车", "飞机", "船", "自行车", "摩托车", "公路"],
    "文档": ["文档", "截图", "屏幕", "文字", "票据", "图表", "书籍", "笔记", "代码"],
    "其他": ["黑白", "微距", "火焰", "玩具", "首饰", "美妆", "烟雾", "光影"],
}

CATEGORIES = list(CATEGORY_VOCAB)
ALL_TAGS = [tag for tags in CATEGORY_VOCAB.values() for tag in tags]
# 兼容旧引用：扁平词表仍可用，但识别流程以 CATEGORY_VOCAB 为准。
TAG_VOCAB = ALL_TAGS

# 每个大类的判定准则与易混边界。这是精度的关键：小模型只给标签表时，
# 会把"画风/色调"当类别（如把海边插画归到设计），必须显式说明按主体内容分类。
CATEGORY_RULES: dict[str, str] = {
    "人物": "主体是真人（真实的男人/女人/小孩）的脸、人像、自拍、合影或工作/婚礼场景中的人。判据：能看清真人的脸或人体轮廓，且人占画面主要位置。注意：动物的正面特写、大眼睛特写、宠物肖像、拟人化姿势的动物、动物玩偶和雕塑都不是真人，一律归动物或其他，绝不归人物；聚餐照主体是菜归美食；风景里的小人不算人物。",
    "动物": "主体是猫、狗、鸟、鱼、昆虫等动物，或宠物。判据：画面焦点是动物本体。注意：猫/狗的正面特写、大眼睛特写、竖耳朵和胡须、拟人化坐姿、宠物写真都归动物，不要因为构图像肖像就归人物；动物玩偶/动物插画若主体是动物本体仍归动物。",
    "自然": "主体是自然景物或风光：天空、海、湖、山、森林、花草树木、雪景、日出日落、红叶/枫叶/秋叶、花卉等。判据：画面主体是真实或描绘的自然景观。注意：海边、山景、红叶的插画/绘画/抽象画都按内容归自然，不要因画风抽象、对称、唯美就归设计；有遮阳伞的海滩度假仍归自然；室内盆栽、花草绿植即使拍在室内也归自然（除非主体是家具/房间本身）。",
    "建筑": "主体是建筑物、城市街景、室内空间、酒店/客房/大堂/民宿、家居或办公室。判据：建筑或空间占主要画面。注意：酒店房间、酒店餐厅环境、客房内景、带床头柜的卧房都归建筑；即使桌上有果盘、欢迎饮品、迷你吧或食物，只要主体是空间环境就归建筑而不是美食；空餐厅、空街道归建筑；只有食物特写且食物占主体才归美食。",
    "设计": "主体是平面/视觉设计作品（海报、Logo、UI 界面、排版、图表、书籍封面），或一张'拍摄实体画作'的照片。归设计须满足其一：①明显的平面设计作品（有文字排版/界面/Logo/图表）；②画面里能看到画的实体载体——画框/装裱、画布边缘、挂在展墙或美术馆、旁边有展签、画架——即'拍的是一幅挂在墙上的画'，即使画的内容是食物/自然/动物。除此之外，即便画风是油画/插画/卡通/抽象/唯美/对称，也按画面主体内容归类：红叶/树叶/花海等风景意象即使画成抽象色块也归自然，海边插画归自然，插画里的猫归动物，画着食物的插画归美食。关键：看不到实体画框/展陈证据就不要归设计，画风本身不是归设计的理由。",
    "美食": "主体是可食用的食物、菜肴、饮品、水果、食材，且食物必须是画面绝对主角、占据主要面积。判据：盘中/碗里/杯里的食物是画面中心并清晰可见。注意：酒店房间/客房里的果盘、餐桌一角、迷你吧、宴会合影都不算主体（房间归建筑、合影归人物）；餐厅环境为主归建筑；如果拍的是一幅静物油画/绘画作品，即使画的是食物也归设计；只有真实食物的特写或食物占主体才归美食。",
    "交通": "主体是汽车、火车、飞机、船、自行车等交通工具或交通场景。",
    "文档": "主体是文字文档、屏幕截图、票据、图表、代码、书籍内页。判据：以文字信息为主。",
    "其他": "主体不明确，或确实不属于以上任何类（如火焰、烟雾、抽象光影特效）。注意：不要用本类来偷懒，只有真的无法归类时才选。",
}

_CATEGORY_LINES = "\n".join(
    f"- {category}：{'、'.join(tags)}" for category, tags in CATEGORY_VOCAB.items()
)

_CATEGORY_RULE_LINES = "\n".join(
    f"- {category}：{rule}" for category, rule in CATEGORY_RULES.items()
)

PROMPT_TEMPLATE = """你是照片内容识别助手。请严格按"先判主体、后定大类、再选标签"的步骤分析这张照片。

# 第一步：确定画面主体
观察画面里最主要、最突出的内容是什么（例如：一杯咖啡、一只猫、一张人脸、一片海、一栋楼）。
**只按画面主体实际是什么来判断，不要按画风、色调或艺术风格判断。**
卡通、插画、油画、黑白、像素风都只是表现形式：画的是猫就归动物，画的是海边就归自然，画的是食物就归美食。

# 第二步：判定主体所属的大类
大类只能从这些里选一个：{categories}

各大类的判定准则（务必遵守，别被画风或背景带偏）：
{rule_lines}

# 第三步：只从所选大类下面的候选标签中，挑 1 到 {max_tags} 个画面里确实可见的细分标签。
不要跨大类挑选，也不要自造标签。

各大类候选标签：
{category_lines}

# 最后：用一句不超过 30 字的中文客观描述画面里实际拍了什么。

输出要求：
- 只输出一个 JSON 对象，不要解释、不要 Markdown 代码块。
- 格式：{{"category":"大类","tags":[{{"name":"细分标签名","confidence":0.0到1.0的数字}}],"description":"一句话描述"}}
- category 必须是上面列出的大类之一；tags 必须全部来自该大类的候选标签。
- 置信度表示对标签的把握；没把握的宁可不选。
- 确实无法判断时，category 填"其他"，tags 返回空数组，description 写"无法识别画面内容"。

照片："""


class VisionError(Exception):
    """视觉模型调用失败。"""


def _host_base(host: str) -> str:
    return (host or "http://127.0.0.1:11434").strip().rstrip("/")


def _openai_endpoint(host: str, suffix: str) -> str:
    """OpenAI 兼容服务的 API 地址：host 填到 /v1（或等价路径），末尾补具体端点。"""
    base = (host or "").strip().rstrip("/") or "https://api.openai.com/v1"
    if base.endswith("/" + suffix):
        return base
    return base + "/" + suffix


def _openai_headers(api_key: str) -> dict[str, str]:
    headers = {"Content-Type": "application/json"}
    key = str(api_key or "").strip()
    if key:
        headers["Authorization"] = "Bearer " + key
    return headers


def _safe_int(value: Any, default: int, low: int, high: int) -> int:
    try:
        return max(low, min(high, int(value)))
    except (TypeError, ValueError):
        return default


def check_service(host: str, timeout: float = 3.0, provider: str = "ollama",
                  api_key: str = "") -> dict[str, Any]:
    """探测视觉模型服务是否可用，返回 {"online", "models", "error"}。"""
    base = _host_base(host)
    parsed = urllib.parse.urlparse(base)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        return {"online": False, "models": [], "error": "服务地址无效"}
    if provider == "openai":
        endpoint = _openai_endpoint(host, "models")
        request = urllib.request.Request(endpoint, headers=_openai_headers(api_key), method="GET")
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                data = json.loads(response.read().decode("utf-8"))
            models = [
                str(item.get("id") or item.get("name") or "")
                for item in (data.get("data") or [])
                if isinstance(item, dict)
            ]
            return {"online": True, "models": models, "error": ""}
        except Exception as exc:
            return {"online": False, "models": [], "error": f"无法连接在线服务：{exc}"}
    try:
        with urllib.request.urlopen(base + "/api/tags", timeout=timeout) as response:
            data = json.loads(response.read().decode("utf-8"))
        models = [str(item.get("name") or "") for item in data.get("models", [])]
        return {"online": True, "models": models, "error": ""}
    except Exception as exc:
        return {"online": False, "models": [], "error": f"无法连接 Ollama：{exc}"}


def model_available(host: str, model: str, timeout: float = 3.0, provider: str = "ollama",
                    api_key: str = "") -> bool:
    status = check_service(host, timeout, provider=provider, api_key=api_key)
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
    """解析并校验分层结果：大类必须合法，标签必须属于所选大类。

    当模型给出的 category 不合法但与标签能对应上时，会按标签反推大类，
    避免整张照片的结果因单个字段抖动而丢弃；仍无法判断则大类留空。
    """
    max_tags = _safe_int(max_tags, 5, 1, 10)
    raw_tags = data.get("tags") or []
    if not isinstance(raw_tags, list):
        raw_tags = []

    candidates: list[tuple[str, float]] = []
    for item in raw_tags:
        if isinstance(item, str):
            name, confidence = item.strip(), None
        elif isinstance(item, dict):
            name = str(item.get("name") or item.get("tag") or "").strip()
            confidence = item.get("confidence")
        else:
            continue
        try:
            score = float(confidence) if confidence is not None else 0.8
        except (TypeError, ValueError):
            score = 0.8
        score = max(0.0, min(1.0, score))
        if name and score >= 0.35:
            candidates.append((name, score))

    # 标签 -> 所属大类（同一标签可能在不同类里，取第一个即可）
    tag_owner: dict[str, str] = {}
    for category, names in CATEGORY_VOCAB.items():
        for name in names:
            tag_owner.setdefault(name, category)

    category = str(data.get("category") or data.get("primary_category") or "").strip()
    if category not in CATEGORY_VOCAB:
        category = ""

    # 先按模型给出（或反推）的大类过滤；一旦该类没有任何合格标签，
    # 再尝试用标签命中的大类作为整体类别，保证分层结果不自相矛盾。
    def pick(allowed_category: str) -> list[dict[str, Any]]:
        allowed = set(CATEGORY_VOCAB.get(allowed_category, []))
        picked: list[dict[str, Any]] = []
        seen: set[str] = set()
        for name, score in candidates:
            if name not in allowed or name in seen:
                continue
            picked.append({"name": name, "confidence": round(score, 2)})
            seen.add(name)
            if len(picked) >= max_tags:
                break
        picked.sort(key=lambda item: item["confidence"], reverse=True)
        return picked

    tags = pick(category) if category else []
    if not tags:
        hits: dict[str, int] = {}
        for name, _ in candidates:
            owner = tag_owner.get(name)
            if owner:
                hits[owner] = hits.get(owner, 0) + 1
        if hits:
            inferred = max(hits, key=lambda key: hits[key])
            tags = pick(inferred)
            if tags:
                category = inferred

    description = str(data.get("description") or data.get("desc") or "").strip()[:120]
    return {"category": category, "tags": tags, "description": description}


def recognize_image(path: Path, *, host: str, model: str, max_side: int,
                    max_tags: int, timeout: int, provider: str = "ollama",
                    api_key: str = "") -> dict[str, Any]:
    """识别单张照片，返回 {"category", "tags", "description"}。"""
    image_b64 = _encode_image(path, _safe_int(max_side, 1024, 256, 1536))
    prompt = PROMPT_TEMPLATE.format(
        max_tags=_safe_int(max_tags, 5, 1, 10),
        categories="、".join(CATEGORIES),
        rule_lines=_CATEGORY_RULE_LINES,
        category_lines=_CATEGORY_LINES,
    )
    online = provider == "openai"
    if online:
        # OpenAI 兼容格式：图片用 data URL 放在多段 content 里。
        payload = {
            "model": model,
            "messages": [{"role": "user", "content": [
                {"type": "text", "text": prompt},
                {"type": "image_url", "image_url": {
                    "url": "data:image/jpeg;base64," + image_b64,
                }},
            ]}],
            "temperature": 0.1,
        }
        request = urllib.request.Request(
            _openai_endpoint(host, "chat/completions"),
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers=_openai_headers(api_key),
            method="POST",
        )
    else:
        payload = {
            "model": model,
            "messages": [{"role": "user", "content": prompt, "images": [image_b64]}],
            "stream": False,
            "format": "json",
            "options": {"temperature": 0.1},
        }
        request = urllib.request.Request(
            _host_base(host) + "/api/chat",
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
        label = "在线服务" if online else "Ollama"
        raise VisionError(f"{label} 返回 HTTP {exc.code}：{detail}") from exc
    except Exception as exc:
        label = "在线服务" if online else "Ollama"
        raise VisionError(f"调用{label}失败：{exc}") from exc
    try:
        content = body["choices"][0]["message"]["content"] if online else body["message"]["content"]
    except (KeyError, TypeError, IndexError):
        raise VisionError("视觉服务响应缺少内容字段")
    return _normalize_result(_extract_json(content), _safe_int(max_tags, 5, 1, 10))
