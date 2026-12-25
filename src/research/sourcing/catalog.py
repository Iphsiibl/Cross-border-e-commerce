"""T-205 离线样本读取：关键词建议、预设扩展词与供应商 JSON 独立于代码，可单独维护。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Mapping

DATA_DIR = Path(__file__).resolve().parent / "data"

KEYWORD_SUGGESTIONS_FILE = "keyword_suggestions_us.json"
PRESET_KEYWORDS_FILE = "preset_keywords.json"
SUPPLIERS_FILE = "suppliers_offline.json"


def resolve_data_path(default_name: str, override: str | Path | None) -> Path:
    """返回离线样本路径；未指定时使用包内随附样本。"""
    if override is None:
        return DATA_DIR / default_name
    return Path(override)


def load_json_mapping(path: Path) -> Mapping[str, Any] | None:
    """读取 JSON 对象；文件缺失、不可读、非法 JSON 或根不是对象时返回 None。

    调用方按 FR-009、FR-011 与 §9.7 降级（建议词用预设扩展词兜底、供应商
    返回空列表与说明），不把不可读数据当成有效样本；结构校验由各模块负责并
    抛出数据错误。
    """
    try:
        raw = path.read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        return None
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        return None
    if not isinstance(parsed, dict):
        return None
    return parsed


__all__ = [
    "DATA_DIR",
    "KEYWORD_SUGGESTIONS_FILE",
    "PRESET_KEYWORDS_FILE",
    "SUPPLIERS_FILE",
    "load_json_mapping",
    "resolve_data_path",
]
