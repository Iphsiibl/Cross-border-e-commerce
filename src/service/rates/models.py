"""退货率与样本可信度的只读数据模型（FR-076 / T-503）。

口径事项：
- 数量退货率 = 退货数量 ÷ 同口径履约数量，分子分母窗口必须完全一致
  （RET-001）；窗口错位时拒绝计算，不以现有履约数作分母（ACC-505）。
- 分母缺失（None）或为 0 时退货率标「未知」，不补 0、不输出 0% 或无穷大；
  分子缺失同样标「未知」，退货件数不得替代履约分母（C-04、Q-032）。
- 低置信门槛（Q-032、D-003）：同口径履约件数不足 30 件，或适用退货期未满，
  则标「低置信」。退货件数超过履约件数时保留比值，标低置信并提示人工复核（Q-189）。
- 适用退货期是否已满按调用方传入的观察截点（业务日期）与履约窗口结束日的
  自然日差判定：``(observation_cutoff - fulfillment_window.end).days >=
  return_period_days`` 当日即算已满；缺少观察截点无法确认，保守按未满标低置信。
  本模块没有站点时区字段，不做时区解析，因此不执行 T-401／Q-058「时区不明
  不得判成熟」的约束：观察截点由调用方按站点业务时区解析后传入，调用方无法
  确定站点业务日期时传空，模块按未满标低置信（Q-184）。
  适用退货期天数由调用方按站点口径传入（Q-032：试行统一门槛，站点例外另行确认）。
- 低样本时不得把短期波动判为质量问题（RET-002），本模块不输出质量问题结论；
  停售、批量退款、供应商追责需人工确认和更多证据（RET-003），以公开常量提醒。
- 所有对象不可变，只读纯函数，可安全并发重入。
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Any

_STRICT_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

# ---------------------------------------------------------------------------
# FR-076 口径常量
# ---------------------------------------------------------------------------

MIN_FULFILLED_QTY = 30
LOW_CONFIDENCE = "低置信"
CONFIDENCE_NORMAL = "正常"
UNKNOWN_MARK = "未知"
MANUAL_CONFIRMATION_NOTE = "停售、批量退款、供应商追责需人工确认和更多证据（RET-003）"

QUALITY_ISSUE_BLOCK_NOTE = "不得将短期波动判为质量问题（RET-002）"


class RatesError(ValueError):
    """退货率与样本可信度处理的业务错误基类。"""


class RateInputError(RatesError):
    """退货率输入字段非法或类型不符（FR-076）。错误消息不回显原始值。"""


def _parse_strict_date(
    field_name: str, value: object, *, allow_none: bool = False
) -> date | None:
    """接受 date 或严格 YYYY-MM-DD 文本；拒绝 datetime、非法文本与其他类型。"""
    if value is None:
        if allow_none:
            return None
        raise RateInputError(f"{field_name} 必须提供，不能为空")
    if isinstance(value, datetime):
        raise RateInputError(f"{field_name} 必须是严格日期，不接受带时间的 datetime")
    if isinstance(value, str):
        if not _STRICT_DATE.fullmatch(value):
            raise RateInputError(f"{field_name} 必须是严格 YYYY-MM-DD 日期文本")
        try:
            return date.fromisoformat(value)
        except ValueError:
            raise RateInputError(f"{field_name} 不是有效日期") from None
    if isinstance(value, date):
        return value
    raise RateInputError(f"{field_name} 必须是严格日期或 YYYY-MM-DD 日期文本")


def _validate_quantity(field_name: str, value: object) -> None:
    if value is None:
        return
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise RateInputError(f"{field_name} 必须是非负整数或 None")


@dataclass(frozen=True)
class TimeWindow:
    """业务时间窗口（含起止日），只接受严格日期。"""

    start: date
    end: date

    def __post_init__(self) -> None:
        start = _parse_strict_date("窗口开始日", self.start)
        end = _parse_strict_date("窗口结束日", self.end)
        assert start is not None and end is not None
        if start > end:
            raise RateInputError("时间窗口开始日不能晚于结束日")
        object.__setattr__(self, "start", start)
        object.__setattr__(self, "end", end)

    def to_dict(self) -> dict[str, str]:
        return {"start": self.start.isoformat(), "end": self.end.isoformat()}


@dataclass(frozen=True)
class ReturnRateRequest:
    """一条数量退货率的输入（§14.1.5：sku、style、size、batch、site、window、
    returned_qty、fulfilled_qty）。

    - ``returned_qty``：退货件数；None 表示缺失。
    - ``fulfilled_qty``：同口径履约件数；None 表示分母缺失。
    - ``return_window`` 与 ``fulfillment_window``：分子与分母的业务时间窗口。
    - ``return_period_days``：适用退货期天数（非负整数，显式传入）。
    - ``observation_cutoff``：观察截点（业务日期）；None 表示无法确认退货期是否已满。
    """

    returned_qty: int | None
    fulfilled_qty: int | None
    return_window: TimeWindow
    fulfillment_window: TimeWindow
    return_period_days: int
    observation_cutoff: date | str | None = None
    sku: str | None = None
    style: str | None = None
    size: str | None = None
    batch: str | None = None
    site: str | None = None

    def __post_init__(self) -> None:
        _validate_quantity("returned_qty", self.returned_qty)
        _validate_quantity("fulfilled_qty", self.fulfilled_qty)
        if not isinstance(self.return_window, TimeWindow):
            raise RateInputError("return_window 必须是 TimeWindow")
        if not isinstance(self.fulfillment_window, TimeWindow):
            raise RateInputError("fulfillment_window 必须是 TimeWindow")
        days = self.return_period_days
        if isinstance(days, bool) or not isinstance(days, int) or days < 0:
            raise RateInputError("return_period_days 必须是非负整数")
        cutoff = _parse_strict_date(
            "observation_cutoff", self.observation_cutoff, allow_none=True
        )
        object.__setattr__(self, "observation_cutoff", cutoff)
        for field_name in ("sku", "style", "size", "batch", "site"):
            value = getattr(self, field_name)
            if value is not None and (
                not isinstance(value, str) or not value.strip()
            ):
                raise RateInputError(f"{field_name} 必须是非空白文本或 None")


@dataclass(frozen=True)
class ReturnRateResult:
    """数量退货率、低置信标记与「未知」标注的输出。

    - ``return_rate``：小数比值（如 5% 为 Decimal('0.05')）；未知或拒绝计算时为 None。
    - ``return_rate_display``：两位百分数展示（如 '5.00%'）；未知时为 None。
    - ``return_rate_mark``：分母缺失或拒绝计算时的「未知」标注；正常计算时为 None。
    - ``confidence``：'低置信'、'正常'，或无法计算时的 '未知'。
    - ``window``：分子分母窗口一致时保留匹配窗口；错位时为 None。
    - ``quality_judgment``：始终为 None，本模块不据退货率判质量问题（RET-002）。
    """

    sku: str | None
    style: str | None
    size: str | None
    batch: str | None
    site: str | None
    window: TimeWindow | None
    return_window: TimeWindow
    fulfillment_window: TimeWindow
    returned_qty: int | None
    fulfilled_qty: int | None
    return_rate: Decimal | None
    return_rate_display: str | None
    return_rate_mark: str | None
    confidence: str
    low_confidence: bool
    unknown: bool
    window_mismatch: bool
    return_period_mature: bool | None
    observation_cutoff: date | None
    reasons: tuple[str, ...]
    notes: tuple[str, ...]
    quality_judgment: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "sku": self.sku,
            "style": self.style,
            "size": self.size,
            "batch": self.batch,
            "site": self.site,
            "window": None if self.window is None else self.window.to_dict(),
            "return_window": self.return_window.to_dict(),
            "fulfillment_window": self.fulfillment_window.to_dict(),
            "returned_qty": self.returned_qty,
            "fulfilled_qty": self.fulfilled_qty,
            "return_rate": (
                self.return_rate_display
                if self.return_rate_display is not None
                else UNKNOWN_MARK
            ),
            "return_rate_display": self.return_rate_display,
            "return_rate_mark": self.return_rate_mark,
            "confidence": self.confidence,
            "low_confidence": self.low_confidence,
            "unknown": self.unknown,
            "window_mismatch": self.window_mismatch,
            "return_period_mature": self.return_period_mature,
            "observation_cutoff": (
                None
                if self.observation_cutoff is None
                else self.observation_cutoff.isoformat()
            ),
            "reasons": list(self.reasons),
            "notes": list(self.notes),
            "quality_judgment": self.quality_judgment,
        }
