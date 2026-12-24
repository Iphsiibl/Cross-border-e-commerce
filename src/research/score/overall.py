"""T-207 / FR-012 五维加权总分、等级与推荐动作。

评分由确定性代码计算，模型只解释不演算；模型建议作为数据单独保存，
不能改写得分、等级或推荐动作（Q-019、ACC-137）。
"""

from __future__ import annotations

from fractions import Fraction
from typing import Iterable, Mapping

from ._values import is_missing, parse_decimal, require_text, to_decimal
from .dimensions import (
    score_competition,
    score_demand,
    score_profit,
    score_supply_chain,
    score_trend,
)
from .models import (
    ACTION_NOTE,
    DIMENSION_LABELS,
    DIMENSION_ORDER,
    GRADE_LABELS,
    SCORE_VERSION,
    WEIGHTS,
    CompetitorListing,
    DemandObservation,
    DimensionScore,
    Grade,
    InvalidScoreInput,
    ProfitInput,
    Recommendation,
    SelectionScoreResult,
    SupplierQuote,
    SupplyRequirement,
    SupplySearchResult,
    TrendSeries,
)


def _grade_for(overall: Fraction) -> Grade:
    if overall >= 80:
        return Grade.A
    if overall >= 65:
        return Grade.B
    if overall >= 50:
        return Grade.C
    return Grade.D


def _recommendation_for(grade: Grade) -> Recommendation:
    if grade in (Grade.A, Grade.B):
        return Recommendation.GO
    if grade is Grade.C:
        return Recommendation.CAUTION
    return Recommendation.ABANDON


def _build_result(
    entries: tuple[DimensionScore, ...],
    *,
    keyword: str | None,
    model_note: str | None,
) -> SelectionScoreResult:
    if model_note is not None and not isinstance(model_note, str):
        raise InvalidScoreInput("模型建议无效：须为文本或 None")

    missing_dimensions = tuple(
        entry.dimension for entry in entries if entry.score is None
    )
    missing_reasons = {
        entry.dimension: entry.missing_reason or "维度缺失"
        for entry in entries
        if entry.score is None
    }
    notes = (ACTION_NOTE,)

    if missing_dimensions:
        missing_text = "；".join(
            f"{DIMENSION_LABELS[dimension]}：{missing_reasons[dimension]}"
            for dimension in missing_dimensions
        )
        advice = (
            "维度不全，不出综合总分、等级与综合推荐动作；"
            f"缺项说明：{missing_text}。"
        )
        return SelectionScoreResult(
            score_version=SCORE_VERSION,
            entries=entries,
            overall_score=None,
            grade=None,
            recommendation=None,
            decision_advice=advice,
            missing_dimensions=missing_dimensions,
            keyword=keyword,
            notes=notes,
            model_note=model_note,
        )

    overall_fraction = sum(
        (
            Fraction(entry.score) * Fraction(entry.weight)
            for entry in entries
            if entry.score is not None
        ),
        Fraction(0),
    )
    overall = to_decimal(overall_fraction)
    grade = _grade_for(overall_fraction)
    recommendation = _recommendation_for(grade)
    advice = (
        f"综合评分 {format(overall, 'f')}，等级 {grade.value}"
        f"（{GRADE_LABELS[grade.value]}），推荐动作 {recommendation.value}"
        "（仅供人工决策，不触发采购或投放）。"
    )
    return SelectionScoreResult(
        score_version=SCORE_VERSION,
        entries=entries,
        overall_score=overall,
        grade=grade,
        recommendation=recommendation,
        decision_advice=advice,
        missing_dimensions=(),
        keyword=keyword,
        notes=notes,
        model_note=model_note,
    )


def compute_overall_score(
    *,
    demand: object = None,
    trend: object = None,
    competition: object = None,
    profit: object = None,
    supply_chain: object = None,
    keyword: str | None = None,
    model_note: str | None = None,
) -> SelectionScoreResult:
    """输入五维得分（0～100）得到加权总分、等级与推荐动作。

    任一维度为 None 时说明缺项，不补零、不重排权重、不输出总分、等级或
    综合推荐动作；任一得分不在 0～100 时拒绝计算并说明。
    """
    raw_scores = {
        "demand": demand,
        "trend": trend,
        "competition": competition,
        "profit": profit,
        "supply_chain": supply_chain,
    }
    if keyword is not None and not isinstance(keyword, str):
        raise InvalidScoreInput("关键词无效：须为文本或 None")

    entries: list[DimensionScore] = []
    for dimension in DIMENSION_ORDER:
        raw = raw_scores[dimension]
        label = DIMENSION_LABELS[dimension]
        weight = WEIGHTS[dimension]
        if raw is None:
            entries.append(
                DimensionScore(
                    dimension=dimension,
                    label=label,
                    weight=weight,
                    raw_value=None,
                    score=None,
                    missing_reason=f"缺少{label}评分",
                )
            )
            continue
        if is_missing(raw):
            raise InvalidScoreInput(f"{label}得分无效：不能为空")
        score = parse_decimal(raw, f"{label}得分")
        if score < 0 or score > 100:
            raise InvalidScoreInput(
                f"{label}得分须在 0～100（当前 {format(score, 'f')}）"
            )
        entries.append(
            DimensionScore(
                dimension=dimension,
                label=label,
                weight=weight,
                raw_value=score,
                score=score,
                missing_reason=None,
            )
        )

    return _build_result(
        tuple(entries),
        keyword=keyword.strip() if isinstance(keyword, str) else keyword,
        model_note=model_note,
    )


def score_selection(
    *,
    keyword: object,
    site: object = "US",
    demand: Iterable[DemandObservation] | None = None,
    trend: TrendSeries | None = None,
    competition: Iterable[CompetitorListing] | None = None,
    profit: ProfitInput | None = None,
    supply_chain: SupplySearchResult | Iterable[SupplierQuote] | None = None,
    supply_requirement: SupplyRequirement | None = None,
    competition_aliases: Mapping[str, str] | None = None,
    model_note: str | None = None,
) -> SelectionScoreResult:
    """从五维原始指标按 selection_score_v1.0 计算综合评分（FR-012）。

    各维先按签认的离线分段表计分，再按固定权重汇总；任一维度缺分时只
    返回缺项说明与可用分项，不输出总分、等级与综合推荐动作。模型文本
    仅作为数据记录在 model_note，不参与任何计算。
    """
    keyword_text = require_text(keyword, "关键词")
    site_text = require_text(site, "站点").upper()

    entries = (
        score_demand(demand, keyword=keyword_text, site=site_text),
        score_trend(trend),
        score_competition(competition, aliases=competition_aliases),
        score_profit(profit),
        score_supply_chain(supply_chain, supply_requirement),
    )
    return _build_result(entries, keyword=keyword_text, model_note=model_note)


__all__ = [
    "compute_overall_score",
    "score_selection",
]
