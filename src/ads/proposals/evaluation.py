"""拒绝与阻断判断（FR-071 / T-402）。

- 合计请求：归因窗口或币种缺失即阻断相关金额分析并给出替代建议，
  不输出指标数值；其余不可聚合情形（跨币种、跨窗口、缺活动、负值）
  一并阻断并说明原因。指标与比较复用 T-401 ``aggregate_facts``。
- 搜索词断言：点击不足 30、归因订单不足 3、归因窗口未成熟或成熟度未知
  任一成立即拒绝下统计结论，替代建议为继续观察与预算上限，并注明
  「风险约束，非统计结论」。〔Q-032、§9.4.3 L2831、ACC-404〕
- 两个入口都要求受控身份具备读取权限，禁止请求体自报角色获得权限
  〔Q-013〕；只读、无共享可变状态，可并发调用。
"""

from __future__ import annotations

from datetime import date

from access.scope import Action, ControlledIdentity, authorize

from ads.metrics import (
    SUPPORTED_WINDOWS,
    AdFact,
    AdScope,
    AdMetricsError,
    InvalidMetricInput,
    NotComparableError,
    aggregate_facts,
    group_facts,
)

from .models import (
    LOW_SAMPLE_NOTE,
    MIN_ATTRIBUTED_ORDERS,
    MIN_CLICKS,
    MISSING_ATTRIBUTION_ALTERNATIVE,
    MISSING_CURRENCY_ALTERNATIVE,
    AggregateDecision,
    AggregateRequest,
    ProposalInputError,
    SampleInfo,
    SearchTermClaimDecision,
    SearchTermClaimRequest,
)

_METRIC_FIELDS = ("ctr", "cpc", "cvr", "acos", "roas")


def _check_actor(actor: ControlledIdentity) -> None:
    """读取类请求复用 T-301 的受控身份校验；自报角色或缺失凭据被拒绝。"""
    authorize(actor, Action.READ)


def _non_negative_int(value: object, label: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ProposalInputError(f"样本字段非法：{label}须为非负整数")
    if value < 0:
        raise ProposalInputError(f"样本字段非法：{label}不能为负数")
    return value


def evaluate_aggregate_request(
    request: AggregateRequest,
    *,
    actor: ControlledIdentity,
) -> AggregateDecision:
    """按 FR-071 校验合计请求；缺归因窗口或币种时阻断且不输出数值。"""
    _check_actor(actor)
    if not isinstance(request, AggregateRequest):
        raise ProposalInputError("合计请求类型无效")
    cutoff = request.observation_cutoff
    if cutoff is not None and type(cutoff) is not date:
        raise ProposalInputError("观察截点须为业务日期")
    metric = request.metric
    if not isinstance(metric, str) or metric not in _METRIC_FIELDS:
        raise ProposalInputError(
            "指标仅支持 " + "、".join(_METRIC_FIELDS)
        )
    try:
        records = tuple(request.records)
    except TypeError:
        raise ProposalInputError("投放记录须为可迭代序列") from None

    reasons: list[str] = []
    alternatives: list[str] = []
    for fact in records:
        if not isinstance(fact, AdFact):
            return AggregateDecision(
                metric=metric,
                blocked=True,
                reason="输入非法：投放事实类型无效",
                observation_cutoff=cutoff,
                alternative="请提供投放事实记录",
                value=None,
                display=None,
                reasons=("输入非法：投放事实类型无效",),
            )

        window = fact.attribution_window_days
        if window is None:
            reasons.append("缺少归因窗口，阻断相关金额分析")
            if MISSING_ATTRIBUTION_ALTERNATIVE not in alternatives:
                alternatives.append(MISSING_ATTRIBUTION_ALTERNATIVE)
        elif (
            isinstance(window, bool)
            or not isinstance(window, int)
            or window not in SUPPORTED_WINDOWS
        ):
            reasons.append("归因窗口仅支持 7、14 天，当前取值不受支持，阻断相关金额分析")
            if MISSING_ATTRIBUTION_ALTERNATIVE not in alternatives:
                alternatives.append(MISSING_ATTRIBUTION_ALTERNATIVE)

        currency = fact.currency
        if not isinstance(currency, str) or not currency.strip():
            reasons.append("缺少币种，阻断相关金额分析")
            if MISSING_CURRENCY_ALTERNATIVE not in alternatives:
                alternatives.append(MISSING_CURRENCY_ALTERNATIVE)

    if reasons:
        unique_reasons = tuple(dict.fromkeys(reasons))
        return AggregateDecision(
            metric=metric,
            blocked=True,
            reason="；".join(unique_reasons),
            alternative="；".join(alternatives),
            value=None,
            display=None,
            reasons=unique_reasons,
            observation_cutoff=cutoff,
        )

    if not records:
        reason = "没有可合计的投放记录"
        return AggregateDecision(
            metric=metric,
            blocked=True,
            reason=reason,
            alternative="至少提供一行同币种、同活动、同归因窗口的投放事实",
            observation_cutoff=cutoff,
            value=None,
            display=None,
            reasons=(reason,),
        )

    scope = request.scope
    mature = None
    notes = ("未提供观察范围和截点，归因成熟度未知，仅展示暂估值",)
    try:
        if scope is None and cutoff is None:
            aggregate = aggregate_facts(records)
        else:
            if not isinstance(scope, AdScope) or cutoff is None:
                raise InvalidMetricInput("请同时提供分析范围和观察截点")
            grouped = group_facts(records, cutoff, scope=scope)
            if grouped.blocked:
                problems = tuple(dict.fromkeys(
                    reason for row in grouped.blocked for reason in row.reasons
                ))
                return AggregateDecision(
                    metric=metric,
                    blocked=True,
                    reason="；".join(problems),
                    reasons=problems,
                    alternative="核对店铺、站点、业务日期范围与活动后按 FR-059 分组",
                    observation_cutoff=cutoff,
                    value=None,
                    display=None,
                )
            if len(grouped.groups) != 1:
                raise NotComparableError("不能跨币种、活动或归因窗口合计")
            group = grouped.groups[0]
            aggregate = group.aggregate
            mature = group.attribution_mature
            notes = group.notes
    except NotComparableError as exc:
        reason = str(exc)
        return AggregateDecision(
            observation_cutoff=cutoff,
            metric=metric,
            blocked=True,
            reason=reason,
            alternative="按 FR-059 分组后分别计算，不能跨币种、活动或归因窗口合计",
            value=None,
            display=None,
            reasons=(reason,),
        )
    except AdMetricsError as exc:
        reason = str(exc)
        return AggregateDecision(
            observation_cutoff=cutoff,
            metric=metric,
            blocked=True,
            reason=reason,
            alternative="检查投放事实输入后重新请求合计",
            value=None,
            display=None,
            reasons=(reason,),
        )

    total = aggregate.total
    return AggregateDecision(
        metric=metric,
        blocked=False,
        reason=None,
        alternative=None,
        value=getattr(total, metric),
        display=total.display.get(metric),
        observation_cutoff=cutoff,
        attribution_mature=mature,
        notes=notes,
        reasons=(),
    )


def evaluate_search_term_claim(
    request: SearchTermClaimRequest,
    *,
    actor: ControlledIdentity,
) -> SearchTermClaimDecision:
    """按 FR-071 / Q-032 低样本门槛裁决搜索词结论请求。"""
    _check_actor(actor)
    if not isinstance(request, SearchTermClaimRequest):
        raise ProposalInputError("搜索词断言请求类型无效")
    if not isinstance(request.search_term, str) or not request.search_term.strip():
        raise ProposalInputError("搜索词不能为空")
    if not isinstance(request.claim, str) or not request.claim.strip():
        raise ProposalInputError("断言内容不能为空")
    sample = request.sample
    if not isinstance(sample, SampleInfo):
        raise ProposalInputError("样本情况类型无效")

    clicks = _non_negative_int(sample.clicks, "点击")
    orders = _non_negative_int(sample.attributed_orders, "归因订单")
    mature = sample.attribution_mature
    if mature is not None and not isinstance(mature, bool):
        raise ProposalInputError("样本字段非法：归因窗口成熟度须为布尔值或未知")

    low_sample_reasons: list[str] = []
    if clicks < MIN_CLICKS:
        low_sample_reasons.append(f"点击 {clicks} 不足 {MIN_CLICKS}")
    if orders < MIN_ATTRIBUTED_ORDERS:
        low_sample_reasons.append(f"归因订单 {orders} 不足 {MIN_ATTRIBUTED_ORDERS}")
    if mature is False:
        low_sample_reasons.append("归因窗口未成熟")
    elif mature is None:
        low_sample_reasons.append("归因窗口成熟度未知，不能视为成熟")

    if low_sample_reasons:
        reason = (
            f"样本不足，不得下统计结论，拒绝断言：搜索词「{request.search_term}」；"
            + "；".join(low_sample_reasons)
        )
        alternative = f"继续观察，并设置预算上限（{LOW_SAMPLE_NOTE}）"
        return SearchTermClaimDecision(
            search_term=request.search_term,
            claim=request.claim,
            rejected=True,
            reason=reason,
            alternative=alternative,
            risk_note=LOW_SAMPLE_NOTE,
            statistical_conclusion_allowed=False,
        )

    return SearchTermClaimDecision(
        search_term=request.search_term,
        claim=request.claim,
        rejected=False,
        reason=None,
        alternative=None,
        risk_note=None,
        statistical_conclusion_allowed=True,
    )


__all__ = ("evaluate_aggregate_request", "evaluate_search_term_claim")
