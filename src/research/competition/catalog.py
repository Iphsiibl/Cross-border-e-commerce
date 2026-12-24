"""T-204 离线样本读取：类目树、竞品与评论 JSON 独立于代码，可单独维护。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Mapping

DATA_DIR = Path(__file__).resolve().parent / "data"

CATEGORY_TREE_FILE = "category_tree.json"
COMPETITORS_FILE = "competitors_us.json"
REVIEWS_FILE = "reviews_us.json"
SIMULATED_REVIEWS_FILE = "simulated_reviews.json"


def resolve_data_path(default_name: str, override: str | Path | None) -> Path:
    """返回离线样本路径；未指定时使用包内随附样本。"""
    if override is None:
        return DATA_DIR / default_name
    return Path(override)


def load_json_mapping(path: Path) -> Mapping[str, Any] | None:
    """读取 JSON 对象；文件缺失、不可读、非法 JSON 或根不是对象时返回 None。

    调用方按 FR-006～008 与 §11.2 降级为空结构 + Low 置信度并给出说明，
    不把不可读数据当成有效样本。结构校验由各分析模块负责并抛出数据错误。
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
    "CATEGORY_TREE_FILE",
    "COMPETITORS_FILE",
    "DATA_DIR",
    "REVIEWS_FILE",
    "SIMULATED_REVIEWS_FILE",
    "load_json_mapping",
    "resolve_data_path",
]
