"""T-209 / FR-013 Markdown 调研报告与报告失败降级 JSON 汇总。

口径：
- 十个章节固定为：执行摘要、市场概览、趋势分析、竞品分析、利润测算、
  关键词策略、评论洞察、供应商信息、综合评分与建议、下一步行动建议；
- 每个结论行以表格呈现来源、证据、置信度、数据更新时间四列（另带结论列）；
- 趋势章节仅描述样本序列的方向、均值、比值与峰值月份，不作因果推断；
- 某阶段无数据/失败/跳过时保留该章节并标注数据缺失与 Low 置信度；
- 提前终止报告列出触发值、依据与建议，后续阶段状态为跳过，综合评分章节
  不出现总体评分与等级；
- 报告生成失败时降级为包含九个阶段键与原始结果的 JSON 汇总，带降级标记。
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from decimal import Decimal
from enum import Enum
from typing import Any

from finance.precision import display_percent, money_result
from research.margin import MarginEstimate, MarginStatus

from .models import (
    REPORT_DEGRADED_REASON,
    REPORT_FORMAT_JSON_SUMMARY,
    STAGE_ORDER,
    TERMINATION_TREND_DOWN,
    PipelineResult,
    StageKey,
    StageRecord,
    StageStatus,
    Termination,
)

_CHAPTER_TITLES = (
    "执行摘要",
    "市场概览",
    "趋势分析",
    "竞品分析",
    "利润测算",
    "关键词策略",
    "评论洞察",
    "供应商信息",
    "综合评分与建议",
    "下一步行动建议",
)

_TABLE_HEADER = "| 结论 | 来源 | 证据 | 置信度 | 数据更新时间 |"
_TABLE_SEPARATOR = "| --- | --- | --- | --- | --- |"


def _jsonable(value: object) -> object:
    if isinstance(value, Decimal):
        return format(value, "f")
    if isinstance(value, Enum):
        return value.value
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, Mapping):
        return {
            str(key): _jsonable(item) for key, item in value.items()
        }
    if isinstance(value, (list, tuple, set, frozenset)):
        return [_jsonable(item) for item in value]
    return str(value)


def _serialize_margin(result: MarginEstimate) -> dict[str, Any]:
    return {
        "status": result.status.value,
        "complete": result.complete,
        "site": result.site,
        "currency": result.currency,
        "price": _jsonable(result.price),
        "cost": _jsonable(result.cost),
        "commission_rate": _jsonable(result.commission_rate),
        "minimum_commission": _jsonable(result.minimum_commission),
        "commission": _jsonable(result.commission),
        "fba_fee": _jsonable(result.fba_fee),
        "storage_fee": _jsonable(result.storage_fee),
        "shipping_fee": _jsonable(result.shipping_fee),
        "tariff": _jsonable(result.tariff),
        "total_fees": _jsonable(result.total_fees),
        "net_profit": _jsonable(result.net_profit),
        "profit_margin_percent": _jsonable(result.profit_margin_percent),
        "profit_margin_reason": result.profit_margin_reason,
        "display_values": _jsonable(dict(result.display_values())),
        "missing_fields": list(result.missing_fields),
        "missing_reasons": list(result.missing_reasons),
        "supplement_request": result.supplement_request,
        "annotations": list(result.annotations),
        "example_only": result.example_only,
        "size_tier": result.size_tier,
        "category": result.category,
        "effective_on": result.effective_on,
        "fee_table_version": result.fee_table_version,
        "fee_table_source": result.fee_table_source,
        "fee_effective_from": result.fee_effective_from,
        "fee_effective_to": result.fee_effective_to,
        "weight": _jsonable(result.weight),
        "dimensions": result.dimensions,
    }


def serialize_result(result: object) -> object:
    """把上游结果对象转换为可 JSON 序列化的结构，不丢失原始字段。"""
    if isinstance(result, MarginEstimate):
        return _serialize_margin(result)
    to_dict = getattr(result, "to_dict", None)
    if callable(to_dict):
        return _jsonable(to_dict())
    return _jsonable(result)


def build_degraded_summary(
    *,
    keyword: str,
    site: str,
    stages: Sequence[StageRecord],
    termination: Termination | None,
    language: str = "zh",
) -> str:
    """报告生成失败时的九阶段 JSON 汇总（保留各阶段原始结果）。"""
    payload: dict[str, Any] = {
        "report_format": REPORT_FORMAT_JSON_SUMMARY,
        "degraded": True,
        "language": language,
        "degradation_reason": (
            "Report generation failed. Original stage results follow."
            if language == "en" else REPORT_DEGRADED_REASON
        ),
        "keyword": keyword,
        "site": site,
        "termination": (
            None if termination is None else termination.to_dict()
        ),
    }
    for stage in stages:
        payload[stage.key.value] = {
            "order": stage.order,
            "label": stage.label,
            "status": stage.status.value,
            "degradation_note": stage.degradation_note,
            "notes": list(stage.notes),
            "data_updated_at": stage.data_updated_at,
            "result": (
                None if stage.result is None else serialize_result(stage.result)
            ),
        }
    return json.dumps(payload, ensure_ascii=False, indent=2)


def _cell(value: object) -> str:
    text = "" if value is None else str(value)
    text = text.replace("\r", " ").replace("\n", " ").replace("|", "\\|")
    return text.strip() or "未提供"


def _table(rows: Sequence[Sequence[object]]) -> list[str]:
    lines = [_TABLE_HEADER, _TABLE_SEPARATOR]
    for row in rows:
        lines.append("| " + " | ".join(_cell(cell) for cell in row) + " |")
    return lines


def _dec(value: object) -> str:
    if value is None:
        return "无"
    if isinstance(value, Decimal):
        return format(value, "f")
    return str(value)


def _money(value: object) -> str:
    if value is None:
        return "无"
    if isinstance(value, Decimal):
        return money_result(value).display
    return str(value)


def _pct(value: object) -> str:
    if value is None:
        return "无"
    if isinstance(value, Decimal):
        return display_percent(value)
    return f"{value}%"


def _conf(value: object) -> str:
    if value is None:
        return "Low"
    if isinstance(value, Enum):
        return str(value.value)
    return str(value)


def _updated(stage: StageRecord) -> str:
    return stage.data_updated_at or "未提供"


def _missing_row(
    stage: StageRecord,
    label: str,
    source: str = "离线样本",
    detail: str | None = None,
) -> tuple[str, str, str, str, str]:
    updated = _updated(stage)
    if stage.status is StageStatus.SKIPPED:
        return (
            f"阶段状态：跳过，{label}数据缺失",
            source,
            "因提前终止跳过，未执行该阶段",
            "Low",
            updated,
        )
    if stage.status is StageStatus.FAILED:
        return (
            f"数据缺失：{label}阶段失败",
            source,
            f"降级说明：{stage.degradation_note or '工具执行失败'}",
            "Low",
            updated,
        )
    return (
        f"数据缺失：{label}未获取有效数据",
        source,
        detail or stage.degradation_note or "无有效数据",
        "Low",
        updated,
    )


def _executive_summary(
    stages: Sequence[StageRecord], termination: Termination | None
) -> list[str]:
    stage_map = {stage.key: stage for stage in stages}
    lines = ["## 执行摘要", "", "**阶段执行状态**", ""]
    for stage in stages:
        detail = ""
        if stage.status is StageStatus.FAILED and stage.degradation_note:
            detail = f"（降级说明：{stage.degradation_note}）"
        elif stage.status is StageStatus.SKIPPED:
            detail = "（因提前终止跳过）"
        lines.append(f"- {stage.label}：{stage.status.value}{detail}")
    lines.append("")

    if termination is not None:
        lines.extend(["**提前终止**", ""])
        if termination.kind == TERMINATION_TREND_DOWN:
            lines.append(f"- 触发值：趋势方向 {termination.trigger_value}")
        else:
            lines.append(f"- 触发值：{termination.trigger_value}")
        if termination.threshold_source:
            lines.append(f"- 阈值来源：{termination.threshold_source}")
        lines.append(f"- 触发依据：{termination.basis}")
        lines.append(f"- 建议：{termination.suggestion}")
        lines.append("")

    completed = sum(
        1 for stage in stages if stage.status is StageStatus.COMPLETED
    )
    failed = sum(1 for stage in stages if stage.status is StageStatus.FAILED)
    skipped = sum(1 for stage in stages if stage.status is StageStatus.SKIPPED)
    score_stage = stage_map[StageKey.SCORE]
    score_result = score_stage.result
    score_complete = bool(
        score_result is not None
        and getattr(score_result, "complete", False)
    )

    if termination is not None:
        conclusion = f"提前终止：{termination.suggestion}"
    elif score_complete:
        conclusion = (
            f"完成九阶段调研；综合评分 {_dec(score_result.overall_score)}，"
            f"等级 {score_result.grade.value}，推荐动作 "
            f"{score_result.recommendation.value}"
        )
    elif failed:
        conclusion = (
            f"完成 {completed} 个阶段，{failed} 个阶段失败并降级；"
            "暂无完整综合结果"
        )
    else:
        conclusion = "部分维度缺失，未形成完整综合评分与推荐动作"

    if completed == 9 and failed == 0 and skipped == 0 and score_complete:
        confidence = "High"
    elif failed == 0 and skipped == 0:
        confidence = "Medium"
    else:
        confidence = "Low"

    updated = (
        _updated(score_stage)
        if score_stage.data_updated_at
        else _updated(stages[0])
    )
    rows: list[tuple[object, ...]] = [
        (
            conclusion,
            "FR-003 九阶段调研流程",
            f"九阶段状态：完成 {completed}、失败 {failed}、跳过 {skipped}",
            confidence,
            updated,
        )
    ]
    if termination is not None:
        trigger_stage = stage_map.get(termination.stage_key, stages[0])
        source = (
            "FR-003 / FR-005 趋势下行规则"
            if termination.kind == TERMINATION_TREND_DOWN
            else "FR-003 / FR-018 目标利润率"
        )
        rows.append(
            (
                f"触发值：{termination.trigger_value}；建议：{termination.suggestion}",
                source,
                termination.basis,
                _conf(
                    getattr(trigger_stage.result, "confidence", "Low")
                    if trigger_stage.result is not None
                    else "Low"
                ),
                _updated(trigger_stage),
            )
        )
    lines.extend(_table(rows))
    lines.append("")
    return lines


def _market_section(stage: StageRecord) -> list[str]:
    lines = ["## 市场概览", ""]
    result = stage.result
    if stage.status is not StageStatus.COMPLETED or result is None:
        rows = [_missing_row(stage, "市场概览", "Amazon 搜索结果（离线样本）")]
    elif not getattr(result, "available", False):
        rows = [
            _missing_row(
                stage,
                "市场概览",
                result.data_source,
                result.reason or "样本为空或数据源不可用",
            )
        ]
    else:
        confidence = _conf(result.confidence)
        updated = result.data_updated_at or _updated(stage)
        source = result.data_source
        price = result.price_stats
        rating = result.rating_stats
        reviews = result.review_stats
        if price.count:
            price_evidence = (
                f"均价 {_money(price.mean)}；中位数 {_money(price.median)}；"
                f"最小 {_money(price.min)}；最大 {_money(price.max)}；"
                f"标准差 {_money(price.std_dev)}；缺失 {price.missing_count} 条"
            )
        else:
            price_evidence = f"无有效价格；缺失 {price.missing_count} 条"
        if rating.count:
            rating_evidence = (
                f"评分样本 {rating.count} 条；均值 {_dec(rating.mean)}；"
                f"最小 {_dec(rating.min)}；最大 {_dec(rating.max)}；"
                f"缺失 {rating.missing_count} 条"
            )
        else:
            rating_evidence = f"无有效评分；缺失 {rating.missing_count} 条"
        if reviews.count:
            review_evidence = (
                f"评论数样本 {reviews.count} 条；合计 {reviews.total}；"
                f"均值 {_dec(reviews.mean)}；中位数 {_dec(reviews.median)}；"
                f"最小 {_dec(reviews.min)}；最大 {_dec(reviews.max)}"
            )
        else:
            review_evidence = f"无有效评论数；缺失 {reviews.missing_count} 条"
        if result.brand_concentration is None:
            brand_text = (
                f"品牌数量 {result.brand_count}；品牌集中度缺失"
                f"（{result.brand_concentration_reason or '样本不足'}）"
            )
        else:
            brand_text = (
                f"品牌数量 {result.brand_count}；品牌集中度 CR3 "
                f"{_pct(result.brand_concentration_percent)}"
                f"（有效样本 {result.brand_concentration_sample_size} 件）"
            )
        top_brands = "、".join(
            f"{share.brand}({share.product_count})"
            for share in result.top_brands
        ) or "无"
        rows = [
            (
                f"商品总数 {result.total_product_count}；{result.sample_note}",
                source,
                f"有效商品 {result.total_product_count} 条；无效忽略 {result.invalid_item_count} 条",
                confidence,
                updated,
            ),
            ("价格统计", source, price_evidence, confidence, updated),
            ("评分与评论数统计", source, f"{rating_evidence}；{review_evidence}", confidence, updated),
            (
                "品牌集中度、Top 品牌与新品占比",
                source,
                f"{brand_text}；Top 品牌：{top_brands}；新品 {result.new_product_count} 件，"
                f"占比 {_pct(result.new_product_ratio)}",
                confidence,
                updated,
            ),
        ]
    lines.extend(_table(rows))
    lines.append("")
    return lines


def _trend_section(stage: StageRecord) -> list[str]:
    lines = ["## 趋势分析", ""]
    result = stage.result
    if stage.status is not StageStatus.COMPLETED or result is None:
        rows = [_missing_row(stage, "趋势分析", "Google Trends（离线样本）")]
    elif not getattr(result, "available", False):
        confidence = _conf(result.confidence)
        updated = result.data_updated_at or _updated(stage)
        rows = [
            (
                f"趋势数据不可获取：direction={result.direction}，confidence={confidence}；"
                "不据此判定趋势下行",
                result.data_source,
                f"原因：{result.reason or '数据源不可用'}",
                confidence,
                updated,
            )
        ]
    else:
        confidence = _conf(result.confidence)
        updated = result.data_updated_at or _updated(stage)
        peaks = "、".join(
            f"{peak.month}（{_dec(peak.value)}）" for peak in result.peak_months
        ) or "无"
        rows = [
            (
                result.description,
                result.data_source,
                f"趋势方向 {result.direction}；前半段均值 "
                f"{_dec(result.first_half_mean)}；后半段均值 "
                f"{_dec(result.second_half_mean)}；比值 {_dec(result.ratio)}；"
                f"峰值月份：{peaks}",
                confidence,
                updated,
            )
        ]
    lines.extend(_table(rows))
    lines.append("")
    return lines


def _competitor_section(stage: StageRecord) -> list[str]:
    lines = ["## 竞品分析", ""]
    result = stage.result
    if stage.status is not StageStatus.COMPLETED or result is None:
        rows = [_missing_row(stage, "竞品分析", "离线样本")]
    elif getattr(result, "competitor_count", 0) == 0:
        detail = "；".join(result.notes) if result.notes else "竞品数量 0"
        rows = [
            _missing_row(stage, "竞品分析", result.source or "离线样本", detail)
        ]
    else:
        confidence = _conf(result.confidence)
        updated = _updated(stage)
        source = result.source or "离线样本"
        if result.price_min is None or result.price_max is None:
            price_text = "无有效价格区间"
        else:
            price_text = (
                f"{_money(result.price_min)}～{_money(result.price_max)} "
                f"{result.price_range.currency}"
            )
        rows = [
            (
                f"竞品数量 {result.competitor_count}；ASIN 列表："
                f"{'、'.join(result.asins) or '无'}",
                source,
                f"价格区间 {price_text}；平均评分 {_dec(result.avg_rating)}；"
                f"缺失 ASIN {len(result.missing_asins)} 个",
                confidence,
                updated,
            ),
            (
                "预估销量为估算值，Listing 质量评分为离线估算",
                source,
                "预估销量带估算与统计周期标注；未校准参数，仅供人工参考",
                confidence,
                updated,
            ),
        ]
    lines.extend(_table(rows))
    lines.append("")
    return lines


def _profit_section(stage: StageRecord) -> list[str]:
    lines = ["## 利润测算", ""]
    result = stage.result
    if stage.status is not StageStatus.COMPLETED or result is None:
        rows = [_missing_row(stage, "利润测算", "离线利润测算（FR-010）")]
    elif result.status is MarginStatus.NEEDS_INPUT:
        rows = [
            (
                f"请求补充信息：请补充{'、'.join(result.missing_fields)}",
                "离线利润测算（FR-010）",
                f"缺项字段：{'、'.join(result.missing_fields)}；"
                f"{result.supplement_request or '请补充必要输入'}；"
                "未代入默认值，不以缺项触发终止",
                "Low",
                _updated(stage),
            )
        ]
    elif result.status is MarginStatus.INCOMPLETE:
        rows = [
            (
                f"利润未能认定：缺少{'、'.join(result.missing_fields)}",
                f"离线利润测算（费率表 {result.fee_table_version or '未提供'}）",
                "；".join(result.missing_reasons) or "缺失项未认定",
                "Low",
                _updated(stage),
            ),
            (
                "已计算项",
                "离线利润测算（FR-010）",
                f"佣金 {_money(result.commission)}；FBA 配送费 "
                f"{_money(result.fba_fee)}；仓储费 {_money(result.storage_fee)}；"
                f"运费 {_money(result.shipping_fee)}；关税 {_money(result.tariff)}",
                "Low",
                _updated(stage),
            ),
        ]
    else:
        confidence = "Low" if result.example_only else "High"
        prefix = "示例测算（不用于真实推荐）：" if result.example_only else ""
        annotations = "；".join(result.annotations) if result.annotations else "无"
        evidence = (
            f"总费用 {_money(result.total_fees)}；佣金 {_money(result.commission)}；"
            f"FBA 配送费 {_money(result.fba_fee)}；仓储费 {_money(result.storage_fee)}；"
            f"运费 {_money(result.shipping_fee)}；关税 {_money(result.tariff)}；"
            f"标注：{annotations}"
        )
        if result.profit_margin_reason:
            evidence += f"；{result.profit_margin_reason}"
        rows = [
            (
                f"{prefix}售价 {_money(result.price)} {result.currency}，"
                f"成本 {_money(result.cost)}，净利润 {_money(result.net_profit)}，"
                f"利润率 {_pct(result.profit_margin_percent)}",
                f"离线利润测算（费率表 {result.fee_table_version or '未提供'}，"
                f"来源 {result.fee_table_source or '未提供'}）",
                evidence,
                confidence,
                _updated(stage),
            )
        ]
    lines.extend(_table(rows))
    lines.append("")
    return lines


def _keyword_section(stage: StageRecord) -> list[str]:
    lines = ["## 关键词策略", ""]
    result = stage.result
    if stage.status is not StageStatus.COMPLETED or result is None:
        rows = [_missing_row(stage, "关键词策略", "Amazon 搜索建议（离线样本）")]
    elif getattr(result, "empty", False):
        detail = result.message or "；".join(result.notes) or "无可用关键词"
        rows = [_missing_row(stage, "关键词策略", result.data_source, detail)]
    else:
        confidence = _conf(result.confidence)
        updated = _updated(stage)
        groups = result.groups
        top_keywords = "；".join(
            f"{item.keyword}（搜索量 "
            f"{item.search_volume if item.search_volume is not None else '未提供'}，"
            f"竞争度 {item.competition_level}，CPC "
            f"{_money(item.suggested_cpc)}，长尾 {'是' if item.is_long_tail else '否'}）"
            for item in result.keywords[:5]
        )
        rows = [
            (
                f"关键词共 {len(result.keywords)} 个；核心词 {len(groups.core)}、"
                f"长尾词 {len(groups.long_tail)}、低竞争词 {len(groups.low_competition)}",
                result.data_source,
                f"核心词：{'、'.join(groups.core) or '无'}；"
                f"长尾词：{'、'.join(groups.long_tail) or '无'}；"
                f"低竞争词：{'、'.join(groups.low_competition) or '无'}",
                confidence,
                updated,
            ),
            (
                "关键词明细（前 5 条）",
                result.data_source,
                top_keywords or "无",
                confidence,
                updated,
            ),
        ]
    lines.extend(_table(rows))
    lines.append("")
    return lines


def _review_section(stage: StageRecord) -> list[str]:
    lines = ["## 评论洞察", ""]
    result = stage.result
    if stage.status is not StageStatus.COMPLETED or result is None:
        rows = [_missing_row(stage, "评论洞察", "离线样本")]
    elif getattr(result, "analyzed_review_count", 0) == 0:
        detail = result.message or "；".join(result.notes) or "无有效评论"
        source = result.data_label or (
            "模拟数据" if result.simulated else "离线样本"
        )
        rows = [_missing_row(stage, "评论洞察", source, detail)]
    else:
        confidence = _conf(result.confidence)
        updated = _updated(stage)
        source = result.data_label or (
            "模拟数据" if result.simulated else "离线样本"
        )
        distribution = "、".join(
            f"{star}星 {result.rating_distribution.get(star, 0)}"
            for star in range(1, 6)
        )
        sentiment = "，".join(
            f"{name} {_dec(score)}"
            for name, score in result.sentiment_scores.items()
        )
        praise = "、".join(
            f"{point.keyword}({point.count})"
            for point in result.top_praise_points
        ) or "无"
        pain = "、".join(
            f"{point.keyword}({point.count})"
            for point in result.top_pain_points
        ) or "无"
        rows = [
            (
                f"分析评论 {result.analyzed_review_count} 条；平均评分 "
                f"{_dec(result.avg_rating)}；情感分数：{sentiment}",
                source,
                f"评分分布：{distribution}；称赞点：{praise}；抱怨点：{pain}",
                confidence,
                updated,
            ),
            (
                "改进建议",
                source,
                "；".join(result.improvement_suggestions) or "无",
                confidence,
                updated,
            ),
        ]
    lines.extend(_table(rows))
    lines.append("")
    return lines


def _supplier_section(stage: StageRecord) -> list[str]:
    lines = ["## 供应商信息", ""]
    result = stage.result
    if stage.status is not StageStatus.COMPLETED or result is None:
        rows = [_missing_row(stage, "供应商信息", "1688 / Alibaba 离线样本")]
    elif getattr(result, "empty", False):
        detail = result.message or "；".join(result.notes) or "无匹配供应商"
        rows = [
            _missing_row(
                stage,
                "供应商信息",
                result.data_source or "1688 / Alibaba 离线样本",
                detail,
            )
        ]
    else:
        confidence = _conf(result.confidence)
        updated = _updated(stage)
        if result.price_range is not None:
            price_text = (
                f"{_money(result.price_range.min)}～{_money(result.price_range.max)} "
                f"{result.price_range.currency}"
            )
        else:
            price_text = "跨币种按分组展示，不给出跨币种排序"
        supplier_text = "；".join(
            f"{item.name}（{item.platform}，{item.currency} {_money(item.price)}，"
            f"MOQ {item.min_order_qty}）"
            for item in result.suppliers[:5]
        )
        rows = [
            (
                f"匹配供应商 {len(result.suppliers)} 家；价格区间 {price_text}",
                result.data_source,
                f"比较模式 {result.comparison_mode}；{supplier_text}",
                confidence,
                updated,
            ),
            (
                "寻源结果说明",
                result.data_source,
                "；".join([result.message, *result.notes])
                if result.notes
                else result.message,
                confidence,
                updated,
            ),
        ]
    lines.extend(_table(rows))
    lines.append("")
    return lines


def _score_section(stage: StageRecord) -> list[str]:
    lines = ["## 综合评分与建议", ""]
    result = stage.result
    if stage.status is StageStatus.SKIPPED:
        rows = [
            (
                "阶段状态：跳过（流程提前终止，综合评分未计算）",
                "FR-012 selection_score_v1.0",
                "流程提前终止，未进入综合评分阶段；无可用综合评分与推荐动作",
                "Low",
                _updated(stage),
            )
        ]
    elif stage.status is not StageStatus.COMPLETED or result is None:
        rows = [
            (
                "综合评分阶段失败：未计算有效评分",
                "FR-012 selection_score_v1.0",
                f"降级说明：{stage.degradation_note or '工具执行失败'}",
                "Low",
                _updated(stage),
            )
        ]
    elif not getattr(result, "complete", False):
        missing_parts = []
        for entry in result.entries:
            if not entry.available:
                missing_parts.append(
                    f"{entry.label}：{entry.missing_reason or '缺项'}"
                )
        rows = [
            (
                "维度不全，未计算综合评分（不输出综合结果与推荐动作）",
                f"FR-012 {result.score_version}",
                "缺项说明：" + "；".join(missing_parts or ["缺少必要维度"]),
                "Low",
                _updated(stage),
            )
        ]
        for entry in result.entries:
            if entry.available:
                rows.append(
                    (
                        f"{entry.label}得分：{_dec(entry.score)}",
                        f"{result.score_version}（FR-012）",
                        f"权重 {_dec(entry.weight)}；加权 "
                        f"{_dec(entry.weighted_score)}；原值 {_dec(entry.raw_value)}",
                        "High",
                        _updated(stage),
                    )
                )
            else:
                rows.append(
                    (
                        f"{entry.label}：缺项",
                        f"{result.score_version}（FR-012）",
                        entry.missing_reason or "无有效得分，不补零、不重排权重",
                        "Low",
                        _updated(stage),
                    )
                )
    else:
        updated = _updated(stage)
        breakdown = "、".join(
            f"{entry.label} {_dec(entry.score)}" for entry in result.entries
        )
        weights = "、".join(
            f"{entry.label} {_dec(entry.weight)}" for entry in result.entries
        )
        rows = [
            (
                f"评分版本 {result.score_version}；综合评分 "
                f"{_dec(result.overall_score)}，等级 {result.grade.value}，"
                f"推荐动作 {result.recommendation.value}；{result.decision_advice}",
                f"{result.score_version}（FR-012）",
                f"五维得分：{breakdown}；权重：{weights}",
                "High",
                updated,
            )
        ]
        for entry in result.entries:
            rows.append(
                (
                    f"{entry.label}：{_dec(entry.score)}",
                    f"{result.score_version}（FR-012）",
                    f"原值 {_dec(entry.raw_value)}；权重 {_dec(entry.weight)}；"
                    f"加权 {_dec(entry.weighted_score)}",
                    "High",
                    updated,
                )
            )
    lines.extend(_table(rows))
    lines.append("")
    return lines


def _next_steps_section(
    stages: Sequence[StageRecord], termination: Termination | None
) -> list[str]:
    stage_map = {stage.key: stage for stage in stages}
    profit_stage = stage_map[StageKey.PROFIT]
    profit_result = profit_stage.result
    score_stage = stage_map[StageKey.SCORE]
    score_result = score_stage.result
    failed_labels = [
        stage.label for stage in stages if stage.status is StageStatus.FAILED
    ]

    if termination is not None:
        if termination.kind == TERMINATION_TREND_DOWN:
            conclusion = "建议放弃该品类；如补充新的有效趋势样本，可重新发起调研。"
        else:
            conclusion = (
                "建议调整定价或放弃；补充调价后的售价、成本与费用后重新测算。"
            )
        evidence = termination.basis
        confidence = "Low"
    elif (
        profit_stage.status is StageStatus.COMPLETED
        and profit_result is not None
        and getattr(profit_result, "status", None) is MarginStatus.NEEDS_INPUT
    ):
        missing = "、".join(profit_result.missing_fields) or "必要输入"
        conclusion = (
            f"请补充{missing}后重新测算利润；缺项补齐前不出综合推荐。"
        )
        evidence = f"利润测算缺项：{missing}"
        confidence = "Low"
    elif failed_labels:
        conclusion = (
            f"可稍后重试失败阶段并复核降级说明：{'、'.join(failed_labels)}；"
            "其余阶段结果可用。"
        )
        evidence = "；".join(
            f"{stage.label}：{stage.degradation_note}"
            for stage in stages
            if stage.status is StageStatus.FAILED
        )
        confidence = "Medium"
    elif score_result is not None and not getattr(score_result, "complete", False):
        missing_labels = []
        for entry in score_result.entries:
            if not entry.available:
                missing_labels.append(
                    f"{entry.label}（{entry.missing_reason or '缺项'}）"
                )
        conclusion = (
            f"请补充缺失输入或维度后重新评估：{'、'.join(missing_labels) or '缺项'}；"
            "缺项补齐前不出综合推荐。"
        )
        evidence = getattr(score_result, "decision_advice", "")
        confidence = "Low"
    else:
        conclusion = (
            "人工复核综合评分与利润测算，确认定价与供应链后再决策；"
            "推荐动作仅供人工决策，不触发采购或投放。"
        )
        evidence = "九阶段已完成，评分与利润结果需人工复核"
        confidence = "High"

    updated = _updated(score_stage)
    rows: list[tuple[object, ...]] = [
        (conclusion, "FR-003 / FR-013", evidence, confidence, updated)
    ]
    lines = ["## 下一步行动建议", ""]
    lines.extend(_table(rows))
    lines.append("")
    return lines


_EN_SECTIONS = {
    StageKey.MARKET_OVERVIEW: "Market overview",
    StageKey.TREND: "Trend analysis",
    StageKey.COMPETITORS: "Competitor analysis",
    StageKey.PROFIT: "Profit estimate",
    StageKey.KEYWORDS: "Keyword strategy",
    StageKey.REVIEWS: "Review insights",
    StageKey.SUPPLIERS: "Supplier information",
    StageKey.SCORE: "Score and recommendation",
}


def _english_finding(stage: StageRecord) -> tuple[str, str, str, str]:
    r = stage.result
    source = (getattr(r, "data_source", None) or getattr(r, "source", None)
              or getattr(r, "data_label", None) or "Offline sample")
    confidence = _conf(getattr(r, "confidence", None))
    if stage.status is StageStatus.SKIPPED:
        return "Missing data", source, "Stage skipped after early termination", "Low"
    if r is None or stage.status is StageStatus.FAILED:
        return "Missing data", source, stage.degradation_note or "No result", "Low"
    if not getattr(r, "available", True) or getattr(r, "empty", False):
        reason = getattr(r, "reason", None) or getattr(r, "message", None)
        return "Missing data", source, reason or "No observations", "Low"

    if stage.key is StageKey.MARKET_OVERVIEW:
        return (f"{r.total_product_count} products across {r.brand_count} brands", source,
                f"{r.sample_note}. Invalid records excluded: {r.invalid_item_count}", confidence)
    if stage.key is StageKey.TREND:
        peaks = ", ".join(f"{p.month} ({_dec(p.value)})" for p in r.peak_months)
        return (f"Sample trend: {r.direction}", source,
                f"Half-period means: {_dec(r.first_half_mean)}, {_dec(r.second_half_mean)}. "
                f"Ratio: {_dec(r.ratio)}. Peak months: {peaks or 'none'}", confidence)
    if stage.key is StageKey.COMPETITORS:
        if not r.competitor_count:
            return "Missing data", source, "No matching products", "Low"
        return (f"{r.competitor_count} competitors", source,
                f"ASINs: {', '.join(r.asins)}. Average rating: {_dec(r.avg_rating)}", confidence)
    if stage.key is StageKey.PROFIT:
        source = r.fee_table_source or "Offline fee table"
        if not r.complete:
            return ("Missing inputs. Supply the required fields.", source,
                    ", ".join(r.missing_fields) or "Incomplete fee data", "Low")
        prefix = "Example only. " if r.example_only else ""
        return (f"{prefix}Net profit: {_money(r.net_profit)} {r.currency}. "
                f"Margin: {_pct(r.profit_margin_percent)}", source,
                f"Price: {_money(r.price)}, cost: {_money(r.cost)}, fees: {_money(r.total_fees)}",
                "Low" if r.example_only else "High")
    if stage.key is StageKey.KEYWORDS:
        return (f"{len(r.keywords)} keywords, including {len(r.groups.core)} core terms",
                source, ", ".join(str(item.keyword) for item in r.keywords[:5]), confidence)
    if stage.key is StageKey.REVIEWS:
        if not r.analyzed_review_count:
            return "Missing data", source, "No valid reviews", "Low"
        return (f"Average rating: {_dec(r.avg_rating)} from {r.analyzed_review_count} reviews",
                source, f"Rating distribution: {dict(r.rating_distribution)}", confidence)
    if stage.key is StageKey.SUPPLIERS:
        return (f"{len(r.suppliers)} matching suppliers", source,
                f"Comparison: {r.comparison_mode}. {r.message}", confidence)
    if not r.complete:
        missing = ", ".join(e.label for e in r.entries if not e.available)
        return "Missing inputs. No recommendation.", r.score_version, missing or "Incomplete", "Low"
    return (f"Overall score: {_dec(r.overall_score)}. Grade: {r.grade.value}. "
            f"Recommendation: {r.recommendation.value}", r.score_version,
            ", ".join(f"{e.label} {_dec(e.score)}" for e in r.entries), "High")


def _english_report(
    keyword: str, site: str, stages: Sequence[StageRecord], termination: Termination | None
) -> str:
    stage_map = {stage.key: stage for stage in stages}
    lines = [f"# Product research: {_cell(keyword)} ({_cell(site)})", ""]

    def chapter(title: str, finding: tuple[str, str, str, str], stage: StageRecord) -> None:
        updated = getattr(stage.result, "data_updated_at", None) or stage.data_updated_at
        row = (*finding, updated or "Not provided")
        lines.extend([
            f"## {title}", "",
            "| Conclusion | Source | Evidence | Confidence | Data updated |",
            _TABLE_SEPARATOR,
            "| " + " | ".join(_cell(value or "Not provided") for value in row) + " |", "",
        ])

    score = stage_map[StageKey.SCORE]
    reference = score
    if termination:
        reference = stage_map[termination.stage_key]
        action = ("Recommend abandoning this category" if termination.kind == TERMINATION_TREND_DOWN
                  else "Adjust pricing or abandon this product")
        evidence = f"Trigger: {termination.trigger_value}. Basis: {termination.basis}"
        summary = ("Research stopped early", termination.threshold_source or "FR-003",
                   evidence, _conf(getattr(reference.result, "confidence", None)))
    else:
        summary = _english_finding(score)
        action = ("Review pricing, suppliers and the score before making a decision."
                  if getattr(score.result, "complete", False)
                  else "Supply missing inputs and rerun the assessment before deciding.")
    chapter("Executive summary", summary, reference)
    for stage in stages:
        label = _EN_SECTIONS.get(stage.key, "Category analysis")
        lines.append(f"- {label}: {stage.status.name.lower()}")
    lines.append("")
    for key, title in _EN_SECTIONS.items():
        stage = stage_map[key]
        chapter(title, _english_finding(stage), stage)
    chapter("Next steps", (action, *summary[1:]), reference)
    return "\n".join(lines)


def render_markdown_report(
    *,
    keyword: str,
    site: str,
    stages: Sequence[StageRecord],
    termination: Termination | None,
    language: str = "zh",
) -> str:
    """生成十个章节的 Markdown 调研报告（FR-013）。"""
    stage_map = {stage.key: stage for stage in stages}
    if language == "en":
        return _english_report(keyword, site, stages, termination)
    lines: list[str] = [f"# 选品调研报告：{keyword}（站点：{site}）", ""]
    lines.extend(_executive_summary(stages, termination))
    lines.extend(_market_section(stage_map[StageKey.MARKET_OVERVIEW]))
    lines.extend(_trend_section(stage_map[StageKey.TREND]))
    lines.extend(_competitor_section(stage_map[StageKey.COMPETITORS]))
    lines.extend(_profit_section(stage_map[StageKey.PROFIT]))
    lines.extend(_keyword_section(stage_map[StageKey.KEYWORDS]))
    lines.extend(_review_section(stage_map[StageKey.REVIEWS]))
    lines.extend(_supplier_section(stage_map[StageKey.SUPPLIERS]))
    lines.extend(_score_section(stage_map[StageKey.SCORE]))
    lines.extend(_next_steps_section(stages, termination))
    return "\n".join(lines).rstrip() + "\n"


__all__ = [
    "build_degraded_summary",
    "render_markdown_report",
    "serialize_result",
]
