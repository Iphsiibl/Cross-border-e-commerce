"""规则适用性核验（FR-078、ACC-045、ACC-506、ACC-507）。

规则可用须同时满足：可信元数据状态为 published、版本与来源可核验、
有效期可用严格日期表达且当前生效、平台、地区与类目匹配。正文自报「已发布」
不构成发布证据，本模块不读取正文判定发布状态（C-10、C-11）。

日期口径：
- 只接受 ``datetime.date`` 或严格 ``YYYY-MM-DD`` 文本；其他形态、
  缺失、9999 年占位日期与起止倒置均无法用严格日期表达，标记
  ``needs_review``，不以 9999 年或任意日期绕过（FR-078）。
- 生效区间含起止日，即 ``effective_from <= as_of <= effective_to``。
- 缺失地区或类目不得当作全局规则，按范围不匹配过滤。
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime
from enum import Enum

from .errors import SearchInputError

__all__ = [
    "Rule",
    "RuleAssessment",
    "RuleDecision",
    "RuleFilterResult",
    "evaluate_rule",
    "filter_rules",
    "validate_context",
]

_STRICT_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


class RuleDecision(Enum):
    """单条规则的适用性结论。"""

    AVAILABLE = "available"
    FILTERED = "filtered"
    NEEDS_REVIEW = "needs_review"


@dataclass(frozen=True)
class Rule:
    """规则元数据与可选正文（S-001 §14.1.5、FR-078）。

    缺失状态、版本、来源、有效期或范围字段时允许构造，由适用性核验
    按规则过滤或标 needs_review；正文仅用于展示与检索，不参与发布判定。
    """

    rule_id: str
    status: str | None = None
    effective_from: date | str | None = None
    effective_to: date | str | None = None
    region: str | None = None
    category: str | None = None
    version: str | None = None
    source: str | None = None
    text: str = ""
    platform: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.rule_id, str) or not self.rule_id.strip():
            raise SearchInputError("规则 rule_id 必须是非空白文本")
        if not isinstance(self.text, str):
            raise SearchInputError("规则 text 必须是字符串")


@dataclass(frozen=True)
class RuleAssessment:
    """单条规则的评估结果：结论与可读原因。"""

    rule: Rule
    decision: RuleDecision
    reasons: tuple[str, ...]


@dataclass(frozen=True)
class RuleFilterResult:
    """规则集合的适用性过滤结果。"""

    available: tuple[Rule, ...]
    excluded: tuple[RuleAssessment, ...]

    @property
    def needs_review(self) -> tuple[RuleAssessment, ...]:
        return tuple(
            item
            for item in self.excluded
            if item.decision is RuleDecision.NEEDS_REVIEW
        )

    @property
    def filtered(self) -> tuple[RuleAssessment, ...]:
        return tuple(
            item
            for item in self.excluded
            if item.decision is RuleDecision.FILTERED
        )


def validate_context(*, as_of: date, region: str, category: str, platform: str) -> None:
    """校验检索/核验上下文：严格日期与非空白平台、地区、类目。"""
    if not isinstance(as_of, date) or isinstance(as_of, datetime):
        raise SearchInputError("as_of 必须是严格日期 date")
    if not isinstance(platform, str) or not platform.strip():
        raise SearchInputError("platform 必须是非空白文本")
    if not isinstance(region, str) or not region.strip():
        raise SearchInputError("region 必须是非空白文本")
    if not isinstance(category, str) or not category.strip():
        raise SearchInputError("category 必须是非空白文本")


def _is_non_blank_text(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _parse_strict_date(
    field_name: str, value: object
) -> tuple[date | None, str | None]:
    if value is None:
        return None, (
            f"{field_name} 缺失，无法确认有效期，标记 needs_review"
        )
    if isinstance(value, datetime):
        return None, (
            f"{field_name} 不是严格日期，无法确认有效期，标记 needs_review"
        )
    if isinstance(value, str):
        if not _STRICT_DATE.fullmatch(value):
            return None, (
                f"{field_name} 无法用严格日期表达（{value!r}），"
                "标记 needs_review"
            )
        try:
            parsed = date.fromisoformat(value)
        except ValueError:
            return None, (
                f"{field_name} 无法用严格日期表达（{value!r}），"
                "标记 needs_review"
            )
    elif isinstance(value, date):
        parsed = value
    else:
        return None, (
            f"{field_name} 无法用严格日期表达，标记 needs_review"
        )
    if parsed.year >= 9999:
        return None, (
            f"{field_name} 为占位日期 {parsed.isoformat()}，"
            "无法确认有效期，标记 needs_review"
        )
    return parsed, None


def evaluate_rule(
    rule: Rule, *, as_of: date, region: str, category: str, platform: str
) -> RuleAssessment:
    """按 FR-078 评估单条规则是否可用，并说明过滤或待复核原因。"""
    validate_context(as_of=as_of, region=region, category=category, platform=platform)
    if not isinstance(rule, Rule):
        raise SearchInputError("规则必须是 Rule 实例")

    reasons: list[str] = []
    definitely_unusable = False
    needs_review = False

    # 状态只来自可信元数据；正文自述不参与判定。
    status = rule.status
    if not isinstance(status, str) or not status.strip():
        reasons.append("缺少 status，非 published 规则不可用")
        definitely_unusable = True
    elif status != "published":
        reasons.append(f"status 为 {status}，非 published 规则不可用")
        definitely_unusable = True

    # 版本与来源可核验（BR-007）。
    if not _is_non_blank_text(rule.version):
        reasons.append("版本不可核验：缺少 version")
        definitely_unusable = True
    if not _is_non_blank_text(rule.source):
        reasons.append("来源不可核验：缺少 source")
        definitely_unusable = True

    # 生效日期须严格可表达且当前生效。
    effective_from, from_problem = _parse_strict_date(
        "effective_from", rule.effective_from
    )
    effective_to, to_problem = _parse_strict_date(
        "effective_to", rule.effective_to
    )
    if from_problem is not None:
        reasons.append(from_problem)
        needs_review = True
    if to_problem is not None:
        reasons.append(to_problem)
        needs_review = True
    if effective_from is not None and effective_to is not None:
        if effective_from > effective_to:
            reasons.append(
                "有效期区间无效：effective_from 晚于 effective_to，"
                "标记 needs_review"
            )
            needs_review = True
        else:
            if as_of < effective_from:
                reasons.append(
                    f"尚未生效：effective_from {effective_from.isoformat()}"
                )
                definitely_unusable = True
            if as_of > effective_to:
                reasons.append(
                    f"已过期：effective_to {effective_to.isoformat()}"
                )
                definitely_unusable = True

    if not _is_non_blank_text(rule.platform) or rule.platform != platform:
        reasons.append("平台不匹配或缺少 platform")
        definitely_unusable = True
    if not _is_non_blank_text(rule.region):
        reasons.append("范围不可核验：缺少 region")
        definitely_unusable = True
    elif rule.region != region:
        reasons.append(f"地区不匹配：规则 {rule.region}，目标 {region}")
        definitely_unusable = True
    if not _is_non_blank_text(rule.category):
        reasons.append("范围不可核验：缺少 category")
        definitely_unusable = True
    elif rule.category != category:
        reasons.append(f"类目不匹配：规则 {rule.category}，目标 {category}")
        definitely_unusable = True

    if definitely_unusable:
        decision = RuleDecision.FILTERED
    elif needs_review:
        decision = RuleDecision.NEEDS_REVIEW
    else:
        decision = RuleDecision.AVAILABLE
    return RuleAssessment(
        rule=rule, decision=decision, reasons=tuple(reasons)
    )


def filter_rules(
    rules: list[Rule] | tuple[Rule, ...],
    *,
    as_of: date,
    region: str,
    category: str,
    platform: str,
) -> RuleFilterResult:
    """过滤规则集合，返回可用规则与被排除规则的原因（只读）。"""
    validate_context(as_of=as_of, region=region, category=category, platform=platform)
    if isinstance(rules, (str, bytes, dict)) or not isinstance(
        rules, (list, tuple)
    ):
        raise SearchInputError("规则集合必须是规则列表或元组")
    snapshot = tuple(rules)
    for rule in snapshot:
        if not isinstance(rule, Rule):
            raise SearchInputError("规则集合只能包含 Rule 实例")
    assessments = [
        evaluate_rule(rule, as_of=as_of, region=region, category=category, platform=platform)
        for rule in snapshot
    ]
    return RuleFilterResult(
        available=tuple(
            item.rule
            for item in assessments
            if item.decision is RuleDecision.AVAILABLE
        ),
        excluded=tuple(
            item
            for item in assessments
            if item.decision is not RuleDecision.AVAILABLE
        ),
    )
