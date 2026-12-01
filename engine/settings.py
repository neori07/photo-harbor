"""应用设置：保存在 data/settings.json，供 AI 识别等模块读取。"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

DEFAULTS: dict[str, Any] = {
    "ai": {
        # ollama = 本机 Ollama，照片不出本机；openai = OpenAI 兼容在线视觉 API，
        # 照片会上传到填写的服务商（如通义千问 VL / OpenAI / Gemini / Ollama 云）。
        "provider": "ollama",
        "host": "http://127.0.0.1:11434",
        "api_key": "",
        "model": "qwen3-vl:4b-instruct",
        "timeout": 180,
        "max_tags": 5,
        # 提高输入分辨率，保留人脸/食物细节，显著改善人物与美食的判定
        "max_side": 1024,
        # 扫描导入后自动识别新照片（需 Ollama 在线且模型就绪，否则安全跳过）
        "auto_recognize": True,
    }
}


def _deepcopy(value: Any) -> Any:
    return json.loads(json.dumps(value))


def load_settings(path: Path) -> dict[str, Any]:
    """读取设置；缺少的字段用默认值补齐，坏文件不影响启动。"""
    data = _deepcopy(DEFAULTS)
    if path.is_file():
        try:
            raw = json.loads(path.read_text("utf-8"))
            if isinstance(raw, dict):
                for key, value in raw.items():
                    if isinstance(value, dict) and isinstance(data.get(key), dict):
                        data[key].update(value)
                    else:
                        data[key] = value
        except (OSError, ValueError, TypeError):
            pass
    return data


def save_settings(path: Path, settings: dict[str, Any]) -> dict[str, Any]:
    """合并后写回，避免前端只传部分字段时丢失其它配置。"""
    merged = load_settings(path)
    for key, value in settings.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key].update(value)
        else:
            merged[key] = value
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(".json.tmp")
    temp.write_text(json.dumps(merged, ensure_ascii=False, indent=2), "utf-8")
    temp.replace(path)
    return merged
