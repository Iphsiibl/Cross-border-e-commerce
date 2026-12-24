"""T-204 / FR-008 评论分析：评分分布、情感分数、称赞点、抱怨点与改进建议（ACC-113、114）。

口径：
- 首版仅使用离线样本（Q-016）。评论带已标注情感（positive / neutral / negative）
  与 1～5 星评分，聚合得到平均评分、1～5 星分布、三档情感分数、分析评论总数；
- 好评关键词只从标记为 positive 的评论按关键词匹配提取，差评关键词只从标记为
  negative 的评论按关键词匹配提取；改进建议由差评关键词映射生成，未命中关键词
  时不生成建议（不编造）；
- 输入支持单个 ASIN、ASIN 列表或竞品分析结果对象（复用其 ASIN 列表，FR-003），
  重复分析不重新抓取也不编造评论；
- 最大评论数按样本顺序截取；最大评论数为 0 时分析评论总数为 0，按无评论处理；
- 无评论数据、指定 ASIN 无评论、评论文件缺失或无法读取时，返回字段齐全的空
  结构、Low 置信度与说明，不生成改进建议（C-04、§9.7、§11.2）；
- 仅在显式允许 ``allow_simulated_fallback=True`` 且真实评论不可获取时，才使用
  模拟评论兜底，并在结果中带「模拟数据」标识（§9.7）；默认不启用，不静默编造；
- 只读且确定性，可并发调用；样本结构非法时抛出数据错误。
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from types import MappingProxyType
from typing import Any

from research.config import validate_site

from .catalog import (
    REVIEWS_FILE,
    SIMULATED_REVIEWS_FILE,
    load_json_mapping,
    resolve_data_path,
)
from .competitors import normalize_asins
from .models import (
    CONFIDENCE_LOW,
    CONFIDENCE_MEDIUM,
    CompetitionDataError,
    CompetitionInputError,
    CompetitorAnalysisResult,
    DATA_SOURCE_NONE,
    DATA_SOURCE_OFFLINE,
    DATA_SOURCE_SIMULATED,
    KeywordPoint,
    ReviewAnalysisResult,
    SIMULATED_DATA_LABEL,
)

DEFAULT_MAX_REVIEWS = 100

#: 好评关键词（按固定顺序用于提取与稳定排序）。
PRAISE_KEYWORDS: tuple[str, ...] = (
    "出水顺畅",
    "安静",
    "容易清洗",
    "耐用",
    "性价比高",
    "外观漂亮",
    "安装简单",
)

#: 差评关键词（按固定顺序用于提取与稳定排序）。
PAIN_KEYWORDS: tuple[str, ...] = (
    "漏水",
    "噪音大",
    "异味",
    "容易坏",
    "清洗困难",
    "出水小",
    "做工粗糙",
    "电池续航短",
)

#: 差评关键词 → 改进建议映射（FR-008 关键词映射）。
IMPROVEMENT_SUGGESTIONS: Mapping[str, str] = MappingProxyType(
    {
        "漏水": "改进密封结构，防止漏水",
        "噪音大": "优化水泵降噪设计，降低运行噪音",
        "异味": "采用食品级材质并加强清洁，消除异味",
        "容易坏": "提升耐用性并加强出厂质检",
        "清洗困难": "优化可拆洗结构，便于日常清洁",
        "出水小": "提升出水流量稳定性",
        "做工粗糙": "改进做工与外壳质量",
        "电池续航短": "提升电池续航或增加直供电模式",
    }
)

SENTIMENTS: tuple[str, ...] = ("positive", "neutral", "negative")

_KEYWORD_POINTS = Decimal("0.0001")
_RATING_POINTS = Decimal("0.01")


@dataclass(frozen=True)
class _Review:
    asin: str | None
    rating: int
    sentiment: str
    text: str


def _parse_reviews(data: Mapping[str, Any], *, require_asin: bool) -> tuple[_Review, ...]:
    raw_reviews = data.get("reviews")
    if not isinstance(raw_reviews, list):
        raise CompetitionDataError("评论数据的 reviews 必须为数组")
    parsed: list[_Review] = []
    for index, raw in enumerate(raw_reviews, start=1):
        context = f"第 {index} 条评论"
        if not isinstance(raw, Mapping):
            raise CompetitionDataError(f"评论数据{context}必须为 JSON 对象")
        asin: str | None = None
        raw_asin = raw.get("asin")
        if raw_asin is not None:
            if not isinstance(raw_asin, str) or not raw_asin.strip():
                raise CompetitionDataError(f"评论数据{context}的 asin 必须为非空字符串")
            asin = raw_asin.strip()
        elif require_asin:
            raise CompetitionDataError(f"评论数据{context}缺少 asin")

        rating = raw.get("rating")
        if isinstance(rating, bool) or not isinstance(rating, int) or not 1 <= rating <= 5:
            raise CompetitionDataError(
                f"评论数据{context}的 rating 必须为 1～5 的整数，实际值 {rating!r}"
            )
        sentiment_raw = raw.get("sentiment")
        if not isinstance(sentiment_raw, str):
            raise CompetitionDataError(f"评论数据{context}的 sentiment 必须为字符串")
        sentiment = sentiment_raw.strip().lower()
        if sentiment not in SENTIMENTS:
            raise CompetitionDataError(
                f"评论数据{context}的 sentiment 必须为 positive、neutral、negative 之一"
            )
        text = raw.get("text")
        if not isinstance(text, str):
            raise CompetitionDataError(f"评论数据{context}的 text 必须为字符串")
        parsed.append(
            _Review(
                asin=asin,
                rating=rating,
                sentiment=sentiment,
                text=text,
            )
        )
    return tuple(parsed)


def _empty_result(
    *,
    asins: tuple[str, ...],
    site: str,
    message: str,
    notes: tuple[str, ...] = (),
) -> ReviewAnalysisResult:
    return ReviewAnalysisResult(
        asins=asins,
        site=site,
        analyzed_review_count=0,
        avg_rating=None,
        rating_distribution={star: 0 for star in range(1, 6)},
        sentiment_scores={key: None for key in SENTIMENTS},
        top_praise_points=(),
        top_pain_points=(),
        improvement_suggestions=(),
        confidence=CONFIDENCE_LOW,
        message=message,
        notes=notes,
        simulated=False,
        data_label=None,
        data_source=DATA_SOURCE_NONE,
    )


def _rank_keywords(
    reviews: tuple[_Review, ...],
    *,
    sentiment: str,
    keywords: tuple[str, ...],
) -> tuple[KeywordPoint, ...]:
    counts = {keyword: 0 for keyword in keywords}
    for review in reviews:
        if review.sentiment != sentiment:
            continue
        for keyword in keywords:
            if keyword in review.text:
                counts[keyword] += 1
    order = {keyword: index for index, keyword in enumerate(keywords)}
    ranked = sorted(
        ((keyword, count) for keyword, count in counts.items() if count > 0),
        key=lambda item: (-item[1], order[item[0]]),
    )
    return tuple(KeywordPoint(keyword, count) for keyword, count in ranked)


def _sentiment_scores(reviews: tuple[_Review, ...]) -> Mapping[str, Decimal | None]:
    total = len(reviews)
    scores: dict[str, Decimal | None] = {}
    for key in SENTIMENTS:
        count = sum(1 for review in reviews if review.sentiment == key)
        scores[key] = (Decimal(count) / Decimal(total)).quantize(
            _KEYWORD_POINTS,
            rounding=ROUND_HALF_UP,
        )
    return MappingProxyType(scores)


def _analyze(
    reviews: tuple[_Review, ...],
    *,
    asins: tuple[str, ...],
    site: str,
    simulated: bool,
) -> ReviewAnalysisResult:
    total = len(reviews)
    ratings = [review.rating for review in reviews]
    avg_rating = (Decimal(sum(ratings)) / Decimal(total)).quantize(
        _RATING_POINTS,
        rounding=ROUND_HALF_UP,
    )
    distribution = {
        star: sum(1 for review in reviews if review.rating == star)
        for star in range(1, 6)
    }
    sentiments = _sentiment_scores(reviews)
    praise = _rank_keywords(reviews, sentiment="positive", keywords=PRAISE_KEYWORDS)
    pain = _rank_keywords(reviews, sentiment="negative", keywords=PAIN_KEYWORDS)

    suggestions: list[str] = []
    for point in pain:
        suggestion = IMPROVEMENT_SUGGESTIONS.get(point.keyword)
        if suggestion and suggestion not in suggestions:
            suggestions.append(suggestion)

    if simulated:
        message = "真实评论不可获取，使用模拟数据兜底（模拟数据）"
        notes = ("结果基于模拟数据兜底，仅供演示，不代表真实评论",)
        data_label = SIMULATED_DATA_LABEL
        data_source = DATA_SOURCE_SIMULATED
        confidence = CONFIDENCE_LOW
    else:
        message = f"评论分析完成：共分析 {total} 条评论（离线样本）"
        notes = ("好评与差评关键词基于已标注评论的关键词匹配提取", "改进建议由差评关键词映射生成")
        data_label = None
        data_source = DATA_SOURCE_OFFLINE
        confidence = CONFIDENCE_MEDIUM

    return ReviewAnalysisResult(
        asins=asins,
        site=site,
        analyzed_review_count=total,
        avg_rating=avg_rating,
        rating_distribution=distribution,
        sentiment_scores=sentiments,
        top_praise_points=praise,
        top_pain_points=pain,
        improvement_suggestions=tuple(suggestions),
        confidence=confidence,
        message=message,
        notes=notes,
        simulated=simulated,
        data_label=data_label,
        data_source=data_source,
    )


def analyze_reviews(
    asins: str | Iterable[str] | CompetitorAnalysisResult | None = None,
    site: str = "US",
    max_reviews: int = DEFAULT_MAX_REVIEWS,
    *,
    reviews_path: str | Path | None = None,
    simulated_path: str | Path | None = None,
    allow_simulated_fallback: bool = False,
) -> ReviewAnalysisResult:
    """按 ASIN 列表与最大评论数聚合评论；只读、确定性、可并发调用。"""
    normalized_site = validate_site(site, item="站点")

    if isinstance(asins, CompetitorAnalysisResult):
        raw_asins: object = asins.asins
    else:
        raw_asins = asins
    normalized_asins = normalize_asins(raw_asins)

    if (
        isinstance(max_reviews, bool)
        or not isinstance(max_reviews, int)
        or max_reviews < 0
    ):
        raise CompetitionInputError(
            f"最大评论数必须为非负整数，实际值 {max_reviews!r}"
        )

    if not normalized_asins:
        return _empty_result(
            asins=(),
            site=normalized_site,
            message="未提供 ASIN，按无评论处理",
            notes=("请传入 ASIN 列表或竞品分析结果，未编造评论",),
        )

    if max_reviews == 0:
        return _empty_result(
            asins=normalized_asins,
            site=normalized_site,
            message="最大评论数为 0，按无评论处理",
            notes=("最大评论数为 0 时分析评论总数为 0",),
        )

    path = resolve_data_path(REVIEWS_FILE, reviews_path)
    data = load_json_mapping(path)
    reviews: tuple[_Review, ...] | None
    if data is None:
        reviews = None
    else:
        reviews = _parse_reviews(data, require_asin=True)

    reason: str
    matched: tuple[_Review, ...] = ()
    if reviews is None:
        reason = "评论数据文件缺失或无法读取，按无评论处理"
    elif not reviews:
        reason = "无评论数据，按无评论处理"
    else:
        wanted = set(normalized_asins)
        matched = tuple(review for review in reviews if review.asin in wanted)
        if not matched:
            reason = "未找到指定 ASIN 的评论数据，按无评论处理"
        else:
            reason = ""

    if matched:
        return _analyze(
            matched[:max_reviews],
            asins=normalized_asins,
            site=normalized_site,
            simulated=False,
        )

    if allow_simulated_fallback:
        sim_path = resolve_data_path(SIMULATED_REVIEWS_FILE, simulated_path)
        sim_data = load_json_mapping(sim_path)
        simulated_reviews: tuple[_Review, ...] = ()
        if sim_data is not None:
            simulated_reviews = _parse_reviews(sim_data, require_asin=False)
        if simulated_reviews:
            return _analyze(
                simulated_reviews[:max_reviews],
                asins=normalized_asins,
                site=normalized_site,
                simulated=True,
            )

    return _empty_result(
        asins=normalized_asins,
        site=normalized_site,
        message=reason,
        notes=(reason,),
    )


__all__ = [
    "DEFAULT_MAX_REVIEWS",
    "IMPROVEMENT_SUGGESTIONS",
    "PAIN_KEYWORDS",
    "PRAISE_KEYWORDS",
    "SENTIMENTS",
    "analyze_reviews",
]
