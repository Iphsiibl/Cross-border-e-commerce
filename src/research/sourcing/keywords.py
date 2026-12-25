"""T-205 / FR-009 关键词研究：搜索量、竞争度、建议 CPC、长尾标记与分组（ACC-115～117）。

口径：
- 数据来源为 Amazon 搜索建议（Autocomplete），首版仅使用获准离线样本（Q-016），
  不在线抓取；
- 建议词不可获取（样本缺失/不可读、样本标记 available=false、或样本无该种子词）
  时使用预设扩展词兜底，逐条带「预设扩展词」标识，搜索量与建议 CPC 为空而非 0；
- 样本可用（available=true）且该种子词对应空数组 `[]` 时视为合法零结果：返回
  空关键词、fallback_used=False、data_source 仍为离线样本来源、Low 置信度与
  说明，不使用预设扩展词兜底（当前语义，待业务确认「空数组算不可获取还是零
  结果」）；
- 建议 CPC 对象字段保留全精度 Decimal，to_dict 按金额口径展示两位
  ROUND_HALF_UP（Q-031）；
- 竞争度按词长估算（Q-021）：英文按去除首尾空白后的空白分词计数，>=5 为
  low、>=3 为 medium、否则 high；中文（含 CJK 字符）在分词规则确定前标
  unknown、词长未知；
- 长尾标记为离线假设：英文词数 >=3 视为长尾，词数 <=2 或词长未知（中文）
  不视为长尾；
- 分组结果（核心词、长尾词、低竞争词）按输出顺序列出，长尾词与低竞争词
  可重叠；核心词为非长尾词；
- 返回词数超过最大关键词数时截断到该数并说明；最大关键词数为 0 时返回空
  结构、Low 置信度与说明；
- 置信度：建议词离线样本可用为 High；使用预设扩展词兜底或空结果为 Low；
- 只读、确定性，可安全并发调用；离线样本结构非法时抛出数据错误。
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from decimal import Decimal
from pathlib import Path
from typing import Any

from research.config import validate_site

from ._values import parse_money, parse_non_negative_int, require_text
from .catalog import (
    KEYWORD_SUGGESTIONS_FILE,
    PRESET_KEYWORDS_FILE,
    load_json_mapping,
    resolve_data_path,
)
from .models import (
    COMPETITION_HIGH,
    COMPETITION_LOW,
    COMPETITION_MEDIUM,
    COMPETITION_UNKNOWN,
    CONFIDENCE_HIGH,
    CONFIDENCE_LOW,
    DEFAULT_MAX_KEYWORDS,
    PRESET_KEYWORD_LABEL,
    SUGGESTION_DATA_SOURCE,
    Keyword,
    KeywordGroups,
    KeywordResearchResult,
    SourcingDataError,
    SourcingInputError,
)

_CJK_PATTERN = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]")
_MISSING = object()


def _normalize_keyword(value: object, label: str = "关键词") -> str:
    if not isinstance(value, str) or not value.strip():
        raise SourcingInputError(f"{label}无效：须为非空文本")
    return value.strip()


def _tokens(keyword: str) -> list[str] | None:
    """英文按去除首尾空白后的空白分词；含 CJK 字符时词长未知。"""
    if _CJK_PATTERN.search(keyword):
        return None
    return keyword.strip().split()


def estimate_competition_level(keyword: object) -> str:
    """按词长估算竞争度：英文 >=5 low、>=3 medium、否则 high；中文 unknown。"""
    text = _normalize_keyword(keyword)
    tokens = _tokens(text)
    if tokens is None:
        return COMPETITION_UNKNOWN
    count = len(tokens)
    if count >= 5:
        return COMPETITION_LOW
    if count >= 3:
        return COMPETITION_MEDIUM
    return COMPETITION_HIGH


def _build_keyword(
    keyword: str,
    search_volume: int | None,
    suggested_cpc: Decimal | None,
    *,
    data_label: str | None,
    is_preset: bool,
) -> Keyword:
    tokens = _tokens(keyword)
    word_count = None if tokens is None else len(tokens)
    return Keyword(
        keyword=keyword,
        search_volume=search_volume,
        competition_level=estimate_competition_level(keyword),
        suggested_cpc=suggested_cpc,
        is_long_tail=bool(tokens is not None and len(tokens) >= 3),
        word_count=word_count,
        data_label=data_label,
        is_preset=is_preset,
    )


def _lookup(mapping: Mapping[Any, Any], seed: str) -> object:
    target = seed.strip().casefold()
    for key, value in mapping.items():
        if isinstance(key, str) and key.strip().casefold() == target:
            return value
    return _MISSING


def _load_suggestions(
    path: Path, seed: str
) -> tuple[tuple[Keyword, ...] | None, str | None]:
    data = load_json_mapping(path)
    if data is None:
        return None, "建议词离线样本文件缺失或无法读取，建议词不可用"
    available = data.get("available", True)
    if not isinstance(available, bool):
        raise SourcingDataError("建议词样本的 available 必须为布尔值")
    if available is False:
        return None, "建议词样本标记为不可用（available=false）"
    seeds = data.get("seeds")
    if not isinstance(seeds, Mapping):
        raise SourcingDataError("建议词样本的 seeds 必须为对象")
    raw_items = _lookup(seeds, seed)
    if raw_items is _MISSING:
        return None, f"建议词样本中未找到种子词「{seed}」，建议词不可用"
    if not isinstance(raw_items, list):
        raise SourcingDataError("建议词样本的种子词条目必须为数组")
    parsed: list[Keyword] = []
    for index, raw in enumerate(raw_items, start=1):
        if not isinstance(raw, Mapping):
            raise SourcingDataError(f"建议词样本第 {index} 条必须为对象")
        if "keyword" not in raw:
            raise SourcingDataError(f"建议词样本第 {index} 条缺少 keyword")
        keyword = require_text(
            raw.get("keyword"), f"建议词样本第 {index} 条 keyword", SourcingDataError
        )
        search_volume: int | None = None
        raw_volume = raw.get("search_volume")
        if raw_volume is not None:
            search_volume = parse_non_negative_int(
                raw_volume,
                f"建议词样本第 {index} 条 search_volume",
                SourcingDataError,
            )
        suggested_cpc: Decimal | None = None
        raw_cpc = raw.get("suggested_cpc")
        if raw_cpc is not None:
            suggested_cpc = parse_money(
                raw_cpc,
                f"建议词样本第 {index} 条 suggested_cpc",
                SourcingDataError,
                non_negative=True,
            )
        parsed.append(
            _build_keyword(
                keyword,
                search_volume,
                suggested_cpc,
                data_label=None,
                is_preset=False,
            )
        )
    return tuple(parsed), None


def _load_preset(path: Path, seed: str) -> tuple[Keyword, ...] | None:
    data = load_json_mapping(path)
    if data is None:
        return None
    seeds = data.get("seeds")
    if not isinstance(seeds, Mapping):
        raise SourcingDataError("预设扩展词样本的 seeds 必须为对象")
    raw_items = _lookup(seeds, seed)
    if raw_items is _MISSING:
        return None
    if not isinstance(raw_items, list):
        raise SourcingDataError("预设扩展词样本的种子词条目必须为数组")
    parsed: list[Keyword] = []
    for index, raw in enumerate(raw_items, start=1):
        keyword = require_text(
            raw, f"预设扩展词样本第 {index} 条", SourcingDataError
        )
        parsed.append(
            _build_keyword(
                keyword,
                None,
                None,
                data_label=PRESET_KEYWORD_LABEL,
                is_preset=True,
            )
        )
    return tuple(parsed)


def _build_groups(keywords: tuple[Keyword, ...]) -> KeywordGroups:
    return KeywordGroups(
        core=tuple(item.keyword for item in keywords if not item.is_long_tail),
        long_tail=tuple(item.keyword for item in keywords if item.is_long_tail),
        low_competition=tuple(
            item.keyword
            for item in keywords
            if item.competition_level == COMPETITION_LOW
        ),
    )


def research_keywords(
    seed_keyword: object,
    site: object = "US",
    max_keywords: object = DEFAULT_MAX_KEYWORDS,
    *,
    suggestions_path: str | Path | None = None,
    preset_path: str | Path | None = None,
) -> KeywordResearchResult:
    """按种子词、站点与最大关键词数研究关键词；只读、确定性、可并发调用。"""
    seed = _normalize_keyword(seed_keyword, "种子关键词")
    normalized_site = validate_site(site, item="站点")
    if (
        isinstance(max_keywords, bool)
        or not isinstance(max_keywords, int)
        or max_keywords < 0
    ):
        raise SourcingInputError(
            f"最大关键词数必须为非负整数，实际值 {max_keywords!r}"
        )

    notes: list[str] = []
    message = ""
    fallback = False
    data_source = SUGGESTION_DATA_SOURCE

    source_path = resolve_data_path(KEYWORD_SUGGESTIONS_FILE, suggestions_path)
    items, unavailable_reason = _load_suggestions(source_path, seed)
    if items is None:
        fallback = True
        data_source = PRESET_KEYWORD_LABEL
        notes.append(unavailable_reason or "建议词不可用")
        preset_file = resolve_data_path(PRESET_KEYWORDS_FILE, preset_path)
        preset_items = _load_preset(preset_file, seed)
        if preset_items:
            items = preset_items
            notes.append("建议词不可用，已使用预设扩展词兜底")
        else:
            items = ()
            message = "建议词不可用且无可用预设扩展词，返回空结果，未编造关键词"
            notes.append(message)
    else:
        items = tuple(items)

    total = len(items)
    truncated = False
    selected: tuple[Keyword, ...] = items
    if max_keywords == 0:
        truncated = total > 0
        selected = ()
        explanation = f"最大关键词数为 0，已返回 0 个关键词（原有 {total} 个）"
        notes.append(explanation)
        if not message:
            message = explanation
    elif total > max_keywords:
        truncated = True
        selected = items[:max_keywords]
        explanation = (
            f"返回词数超过最大关键词数，已截断至 {max_keywords} 个"
            f"（原有 {total} 个）"
        )
        notes.append(explanation)
        if not message:
            message = explanation

    if not selected:
        confidence = CONFIDENCE_LOW
        if not message:
            message = "无可用关键词，返回空结果"
    elif fallback:
        confidence = CONFIDENCE_LOW
    else:
        confidence = CONFIDENCE_HIGH

    return KeywordResearchResult(
        seed_keyword=seed,
        site=normalized_site,
        max_keywords=max_keywords,
        keywords=selected,
        groups=_build_groups(selected),
        data_source=data_source,
        fallback_used=fallback,
        confidence=confidence,
        total_before_truncation=total,
        truncated=truncated,
        message=message,
        notes=tuple(notes),
    )


__all__ = [
    "estimate_competition_level",
    "research_keywords",
]
