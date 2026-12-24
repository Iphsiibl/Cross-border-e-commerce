"""按币种、活动与归因窗口分组并阻断缺维度记录（FR-059 / ACC-035、ACC-403）。

先分组再聚合，不同窗口或币种不相加，不输出跨组合计；归因窗口或币种
缺失/不受支持、活动缺失时阻断相关金额分析并输出原因与观察截点；
观察截点未覆盖最后事件的完整归因窗时输出「归因未成熟」标记，不下统计结论。
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, tzinfo
from typing import Iterable

from .aggregate import aggregate_facts, validate_fact_metrics
from .models import (
    SUPPORTED_WINDOWS,
    AdFact,
    BlockedRecord,
    GroupResult,
    GroupedMetrics,
    InvalidMetricInput,
)


@dataclass(frozen=True)
class AdScope:
    """日期区间含两端，截点为站点当地已完整结束的业务日。"""

    store_id: str
    site_id: str
    start: date
    end: date
    site_timezone: tzinfo | None

    def __post_init__(self) -> None:
        if not all(isinstance(x, str) and x.strip() for x in (self.store_id, self.site_id)):
            raise InvalidMetricInput("须指定店铺与站点")
        if type(self.start) is not date or type(self.end) is not date or self.start > self.end:
            raise InvalidMetricInput("业务日期范围无效")
        if self.site_timezone is not None and not isinstance(self.site_timezone, tzinfo):
            raise InvalidMetricInput("站点时区无效")


def _validate_cutoff(observation_cutoff: object) -> date:
    if not isinstance(observation_cutoff, date) or isinstance(
        observation_cutoff, datetime
    ):
        raise InvalidMetricInput("输入非法：观察截点须为 date 类型")
    return observation_cutoff


def _validate_business_date(fact: AdFact) -> None:
    if fact.business_date is None:
        return
    if not isinstance(fact.business_date, date) or isinstance(
        fact.business_date, datetime
    ):
        raise InvalidMetricInput("输入非法：业务日期须为 date 类型")


def _missing_reasons(fact: AdFact) -> list[str]:
    reasons: list[str] = []
    if not isinstance(fact.currency, str) or not fact.currency.strip():
        reasons.append("缺少币种，阻断相关金额分析")

    window = fact.attribution_window_days
    if window is None:
        reasons.append("缺少归因窗口，阻断相关金额分析")
    elif (
        isinstance(window, bool)
        or not isinstance(window, int)
        or window not in SUPPORTED_WINDOWS
    ):
        reasons.append("归因窗口仅支持 7、14 天，当前取值不受支持，阻断相关金额分析")

    if not isinstance(fact.campaign_id, str) or not fact.campaign_id.strip():
        reasons.append("缺少活动，阻断相关金额分析")
    return reasons


def group_facts(
    records: Iterable[AdFact],
    observation_cutoff: date,
    *,
    scope: AdScope,
) -> GroupedMetrics:
    """按币种 + 活动 + 归因窗分组，先分组再聚合；返回阻断记录与观察截点。"""
    cutoff = _validate_cutoff(observation_cutoff)
    last_day = min(scope.end, cutoff)
    grouped: dict[tuple[str, str, int], list[AdFact]] = {}
    blocked: list[BlockedRecord] = []
    for index, fact in enumerate(records):
        if not isinstance(fact, AdFact):
            raise InvalidMetricInput("输入非法：投放事实类型无效")
        if fact.store_id != scope.store_id or fact.site_id != scope.site_id:
            blocked.append(BlockedRecord(index, None, ("店铺或站点缺失或超出范围",), cutoff))
            continue

        _validate_business_date(fact)
        if fact.business_date is None:
            blocked.append(BlockedRecord(index, None, ("缺业务日期，归因成熟度未知",), cutoff))
            continue
        if not scope.start <= fact.business_date <= last_day:
            blocked.append(BlockedRecord(index, None, ("业务日期超出观察范围",), cutoff))
            continue

        validate_fact_metrics(fact)
        reasons = _missing_reasons(fact)
        if reasons:
            blocked.append(
                BlockedRecord(
                    index=index,
                    fact=fact,
                    reasons=tuple(reasons),
                    observation_cutoff=cutoff,
                )
            )
            continue
        key = (
            fact.currency.strip(),  # type: ignore[union-attr]
            fact.campaign_id,  # type: ignore[arg-type]
            fact.attribution_window_days,  # type: ignore[arg-type]
        )
        grouped.setdefault(key, []).append(fact)

    groups: list[GroupResult] = []
    for key in sorted(grouped):
        currency, campaign_id, window = key
        group_items = grouped[key]
        aggregate = aggregate_facts(group_items)
        last_business_date = max(f.business_date for f in group_items if f.business_date is not None)
        mature: bool | None = None
        maturity_flag = None
        if scope.site_timezone is None:
            notes = ("站点时区未知，归因成熟度未知，仅展示暂估值",)
        else:
            mature = (cutoff - last_business_date).days >= window
            notes = ()
            if not mature:
                maturity_flag = "归因未成熟"
                notes = (
                    f"归因未成熟：观察截点 {cutoff.isoformat()} 未覆盖最后事件 "
                    f"{last_business_date.isoformat()} 的完整 {window} 天归因窗，仅展示暂估值，不下统计结论",
                )
        groups.append(
            GroupResult(
                currency=currency,
                campaign_id=campaign_id,
                attribution_window_days=window,
                aggregate=aggregate,
                last_business_date=last_business_date,
                observation_cutoff=cutoff,
                attribution_mature=mature,
                maturity_flag=maturity_flag,
                statistical_conclusion=None,
                notes=notes,
            )
        )

    return GroupedMetrics(
        groups=tuple(groups),
        blocked=tuple(blocked),
        observation_cutoff=cutoff,
    )
