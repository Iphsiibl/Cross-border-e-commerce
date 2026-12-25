"""T-203 / FR-005 趋势分析：离线复算方向、增长率、同比增速与峰值月份。

规则：
- 数据来源 Google Trends，首版仅使用获准离线样本（Q-016）；
- 趋势方向由近半段均值与前半段均值比值判定：比值 > 1.1 为 up，
  比值 < 0.9 为 down，其余为 stable（严格不等号，边界值 1.1、0.9 为
  stable；ACC-107）；
- 序列不足、存在缺失值、前半段均值为零、来源不可用或输入本身是
  stable + Low 回退时，一律返回 direction=stable、confidence=Low 与
  原因说明，增长率、同比增速与峰值月份不输出数值，不误判为趋势下行
  （ACC-108、Q-017、FR-012 回退不可作为有效观测）；
- 趋势描述仅基于样本序列如实呈现，不作因果推断（FR-013 L1033）。
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from decimal import Decimal
from fractions import Fraction

from finance.precision import fraction_decimal
from research.config import validate_site
from research.score import TrendPoint, TrendSeries

from ._values import (
    is_missing,
    optional_text,
    parse_decimal,
    require_text,
)
from .models import (
    Confidence,
    InvalidMarketInput,
    PEAK_MONTH_LIMIT,
    PeakMonth,
    TREND_DATA_SOURCE,
    TrendAnalysisResult,
    TrendDirection,
)

_MONTH_PATTERN = re.compile(r"^(\d{4})-(0[1-9]|1[0-2])$")

_UP_THRESHOLD = Fraction(11, 10)
_DOWN_THRESHOLD = Fraction(9, 10)
_YOY_MONTHS = 24
_HALF_MONTHS = 12


def _month_index(value: object) -> int:
    if not isinstance(value, str):
        raise InvalidMarketInput("趋势月份无效：须为 YYYY-MM 文本")
    matched = _MONTH_PATTERN.fullmatch(value.strip())
    if not matched:
        raise InvalidMarketInput(
            f"趋势月份无效：{value!r} 须为 YYYY-MM"
        )
    year, month = int(matched.group(1)), int(matched.group(2))
    return year * 12 + (month - 1)


def _decimal(value: Fraction) -> Decimal:
    return fraction_decimal(value)


def _fallback(
    *,
    keyword: str,
    marketplace: str,
    start_month: str | None,
    end_month: str | None,
    data_source: str,
    data_updated_at: str | None,
    reason: str,
    trend_data: Iterable[TrendPoint] = (),
) -> TrendAnalysisResult:
    description = (
        f"趋势数据不可获取（{reason}）：direction=stable，confidence=Low；"
        "增长率与峰值月份不输出数值，不据此判定趋势下行。"
    )
    return TrendAnalysisResult(
        keyword=keyword,
        marketplace=marketplace,
        start_month=start_month,
        end_month=end_month,
        direction=TrendDirection.STABLE,
        growth_rate=None,
        yoy_growth=None,
        peak_months=(),
        trend_data=tuple(trend_data),
        data_source=data_source,
        confidence=Confidence.LOW,
        data_updated_at=data_updated_at,
        available=False,
        first_half_mean=None,
        second_half_mean=None,
        ratio=None,
        reason=reason,
        description=description,
        notes=(reason,),
    )


def analyze_trend(
    keyword: object,
    marketplace: object = "US",
    series: TrendSeries | None = None,
    *,
    start_month: object = None,
    end_month: object = None,
    data_source: object = None,
    data_updated_at: object = None,
) -> TrendAnalysisResult:
    """计算趋势方向、增长率、同比增速、峰值月份与样本序列（FR-005）。

    ``series`` 使用 FR-012 的五维原始指标趋势输入模型 ``TrendSeries``，
    便于同一份样本同时供趋势分析与综合评分使用。数据不可获取或序列不足
    时返回 stable + Low 与原因说明，不抛异常；非法输入抛
    ``InvalidMarketInput``，不受支持的站点由 ``ConfigError`` 拒绝。
    """
    keyword_text = require_text(keyword, "关键词")
    marketplace_text = validate_site(marketplace, item="站点")
    source_text = optional_text(data_source, "数据来源") or TREND_DATA_SOURCE
    updated_at = optional_text(data_updated_at, "数据更新时间")

    if (start_month is None) != (end_month is None):
        raise InvalidMarketInput("时间范围无效：须同时提供起始月份与结束月份")
    start_index: int | None = None
    end_index: int | None = None
    start_text: str | None = None
    end_text: str | None = None
    if start_month is not None and end_month is not None:
        start_index = _month_index(start_month)
        end_index = _month_index(end_month)
        if start_index > end_index:
            raise InvalidMarketInput("时间范围无效：起始月份不能晚于结束月份")
        start_text = start_month.strip()
        end_text = end_month.strip()

    if series is None:
        return _fallback(
            keyword=keyword_text,
            marketplace=marketplace_text,
            start_month=start_text,
            end_month=end_text,
            data_source=source_text,
            data_updated_at=updated_at,
            reason="Google Trends 数据源不可用，未提供离线趋势样本",
        )
    if not isinstance(series, TrendSeries):
        raise InvalidMarketInput("趋势样本无效：须为 TrendSeries 或 None")
    if not isinstance(series.available, bool):
        raise InvalidMarketInput("趋势样本无效：available 须为布尔值")
    if not isinstance(series.fallback, bool):
        raise InvalidMarketInput("趋势样本无效：fallback 须为布尔值")
    if isinstance(series.points, (str, bytes, bytearray)) or not isinstance(
        series.points, Iterable
    ):
        raise InvalidMarketInput("趋势样本无效：points 须为观测序列")
    series_reason = optional_text(series.reason, "趋势原因")
    series_confidence = optional_text(series.confidence, "趋势置信度")
    series_direction = optional_text(series.direction, "趋势方向")

    if series.available is False:
        reason = (
            f"Google Trends 数据源不可用：{series_reason}"
            if series_reason
            else "Google Trends 数据源不可用"
        )
        return _fallback(
            keyword=keyword_text,
            marketplace=marketplace_text,
            start_month=start_text,
            end_month=end_text,
            data_source=source_text,
            data_updated_at=updated_at,
            reason=reason,
        )
    if series.fallback is True or (
        series_confidence is not None
        and series_confidence.casefold() == "low"
        and series_direction is not None
        and series_direction.casefold() == "stable"
    ):
        reason = (
            series_reason
            or "趋势来源为 stable + Low 回退，不可作为有效趋势观测，不误判为趋势下行"
        )
        return _fallback(
            keyword=keyword_text,
            marketplace=marketplace_text,
            start_month=start_text,
            end_month=end_text,
            data_source=source_text,
            data_updated_at=updated_at,
            reason=reason,
        )

    raw_count = 0
    seen_months: set[int] = set()
    has_missing_value = False
    collected: list[tuple[int, str, Decimal]] = []
    for point in series.points:
        if not isinstance(point, TrendPoint):
            raise InvalidMarketInput("趋势样本无效：观测项须为 TrendPoint")
        month_index = _month_index(point.month)
        if month_index in seen_months:
            raise InvalidMarketInput(f"趋势月份重复：{point.month}")
        seen_months.add(month_index)
        raw_count += 1
        if start_index is not None and not (
            start_index <= month_index <= end_index
        ):
            continue
        if is_missing(point.value):
            has_missing_value = True
            continue
        value = parse_decimal(point.value, "趋势值")
        if value < 0:
            raise InvalidMarketInput("趋势值无效：不能为负")
        collected.append(
            (month_index, point.month.strip(), _decimal(Fraction(value)))
        )

    collected.sort(key=lambda entry: entry[0])
    parsed_points = tuple(
        TrendPoint(month, value) for _, month, value in collected
    )
    resolved_start = start_text if start_text is not None else (
        collected[0][1] if collected else None
    )
    resolved_end = end_text if end_text is not None else (
        collected[-1][1] if collected else None
    )

    if has_missing_value:
        return _fallback(
            keyword=keyword_text,
            marketplace=marketplace_text,
            start_month=resolved_start,
            end_month=resolved_end,
            data_source=source_text,
            data_updated_at=updated_at,
            reason="趋势序列存在缺失值，视同数据不可获取",
            trend_data=parsed_points,
        )
    if len(collected) < 2:
        if raw_count == 0:
            reason = "趋势序列为空，无法计算前后半段均值"
        elif not collected:
            reason = "时间范围内无趋势数据，视同数据不可获取"
        else:
            reason = (
                f"趋势序列不足（仅 {len(collected)} 个数据点），无法计算前后半段均值"
            )
        return _fallback(
            keyword=keyword_text,
            marketplace=marketplace_text,
            start_month=resolved_start,
            end_month=resolved_end,
            data_source=source_text,
            data_updated_at=updated_at,
            reason=reason,
            trend_data=parsed_points,
        )

    count = len(collected)
    half = count // 2
    first_half = collected[:half]
    second_half = collected[half:]
    first_mean = sum(
        (Fraction(value) for _, _, value in first_half), Fraction(0)
    ) / len(first_half)
    second_mean = sum(
        (Fraction(value) for _, _, value in second_half), Fraction(0)
    ) / len(second_half)
    if first_mean == 0:
        return _fallback(
            keyword=keyword_text,
            marketplace=marketplace_text,
            start_month=resolved_start,
            end_month=resolved_end,
            data_source=source_text,
            data_updated_at=updated_at,
            reason="前半段均值为零，无法计算趋势比值，视同数据不可获取",
            trend_data=parsed_points,
        )

    ratio = second_mean / first_mean
    if ratio > _UP_THRESHOLD:
        direction = TrendDirection.UP
    elif ratio < _DOWN_THRESHOLD:
        direction = TrendDirection.DOWN
    else:
        direction = TrendDirection.STABLE
    growth_rate = _decimal((ratio - 1) * 100)

    notes: list[str] = []
    yoy_growth: Decimal | None
    # 已按月份升序去重，首尾跨度可判定最近两年是否缺月。
    consecutive = (
        count >= _YOY_MONTHS
        and collected[-1][0] - collected[-_YOY_MONTHS][0] == _YOY_MONTHS - 1
    )
    if consecutive:
        latest = collected[-_YOY_MONTHS:]
        previous_mean = sum(
            (Fraction(value) for _, _, value in latest[:_HALF_MONTHS]),
            Fraction(0),
        ) / _HALF_MONTHS
        latest_mean = sum(
            (Fraction(value) for _, _, value in latest[_HALF_MONTHS:]),
            Fraction(0),
        ) / _HALF_MONTHS
        if previous_mean > 0:
            yoy_growth = _decimal(
                (latest_mean - previous_mean) / previous_mean * 100
            )
        else:
            yoy_growth = None
            notes.append("最近 24 个月的前 12 个月均值为零，无法计算同比增速")
    elif count >= _YOY_MONTHS:
        yoy_growth = None
        notes.append("最近 24 个观测月份不连续，不计算同比增速")
    else:
        yoy_growth = None
        notes.append("序列不足 24 个月，不计算同比增速")

    ordered_peaks = sorted(
        collected, key=lambda entry: (-Fraction(entry[2]), entry[0])
    )[:PEAK_MONTH_LIMIT]
    peak_months = tuple(
        PeakMonth(rank=rank, month=month, value=value)
        for rank, (_, month, value) in enumerate(ordered_peaks, start=1)
    )

    confidence = Confidence.HIGH if consecutive else Confidence.MEDIUM
    first_mean_decimal = _decimal(first_mean)
    second_mean_decimal = _decimal(second_mean)
    ratio_decimal = _decimal(ratio)
    peaks_text = "、".join(
        f"{peak.month}（{format(peak.value, 'f')}）" for peak in peak_months
    ) or "无"
    description = (
        f"基于 {resolved_start} 至 {resolved_end} 的 {count} 个月样本序列："
        f"趋势方向 {direction.value}，前半段均值 {format(first_mean_decimal, 'f')}，"
        f"后半段均值 {format(second_mean_decimal, 'f')}，比值 "
        f"{format(ratio_decimal, 'f')}，增长率 {format(growth_rate, 'f')}%；"
        f"峰值月份：{peaks_text}。以上仅描述样本序列，不作因果推断。"
    )

    return TrendAnalysisResult(
        keyword=keyword_text,
        marketplace=marketplace_text,
        start_month=resolved_start,
        end_month=resolved_end,
        direction=direction,
        growth_rate=growth_rate,
        yoy_growth=yoy_growth,
        peak_months=peak_months,
        trend_data=parsed_points,
        data_source=source_text,
        confidence=confidence,
        data_updated_at=updated_at,
        available=True,
        first_half_mean=first_mean_decimal,
        second_half_mean=second_mean_decimal,
        ratio=ratio_decimal,
        reason=None,
        description=description,
        notes=tuple(notes),
    )


__all__ = ["analyze_trend"]
