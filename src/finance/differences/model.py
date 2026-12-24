"""差异表与回溯数据模型（FR-049 / FR-050 / T-105）。

金额沿用 ADR-0002 契约：裸 int 按分币整数解释，文本与 Decimal 按主单位解释，
拒绝浮点；展示统一 ROUND_HALF_UP 两位。差异表只列非零差额，每条必须带原单号、
原记录 ID（结算明细记录 ID）与订单明细记录 ID，证据来源只能是可回溯的记录键
与来源字段，不接受纯语言解释作为证据。
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Any
from urllib.parse import urlencode

from finance.match import MatchedDetail, OrderDetail, SettlementDetail
from finance.precision import MoneyFormatError, money_result, parse_amount, parse_text

PENDING_REVIEW_MARK = "待核对"
MISSING_DETAIL_MARK = "缺明细"
UNGROUNDED_CONFIDENCE_MARK = "置信度无依据，不参与排序"
MISSING_DETAIL_TABLE_NOTE = "存在缺明细订单：不按 0 计算利润，需补齐经济明细后复核"

_QUERY_ORDER = ("order_no", "record_id", "order_record_id", "settlement_record_id")


def _require_text(value: object, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label} 必须是非空字符串")
    return value


def _optional_text(value: object, label: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError(f"{label} 必须是字符串或 null")
    stripped = value.strip()
    return stripped or None


def _normalize_version(value: object, label: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError(f"{label} 必须是字符串或 null")
    stripped = value.strip()
    return stripped or None


def _parse_money(value: object, label: str) -> Decimal:
    try:
        return parse_amount(value).exact  # type: ignore[arg-type]
    except MoneyFormatError as exc:
        raise ValueError(f"{label} 无效：{exc}") from exc


def _validate_deadline(value: object) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError("解决期限 deadline 必须是 YYYY-MM-DD 字符串或 null")
    try:
        if date.fromisoformat(value).isoformat() != value:
            raise ValueError
    except ValueError:
        raise ValueError("解决期限 deadline 须为有效的 YYYY-MM-DD 日期") from None
    return value


def _validate_evidence_completeness(value: object) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError("证据完整度 evidence_completeness 必须是 0～100 的整数或 null")
    if not 0 <= value <= 100:
        raise ValueError("证据完整度 evidence_completeness 必须在 0～100 之间")
    return value


def _validate_confidence(value: object) -> Decimal | None:
    if value is None:
        return None
    if isinstance(value, bool) or isinstance(value, (int, float)):
        raise ValueError("置信度 confidence 只接受十进制文本或 Decimal，不接受数字或浮点")
    if isinstance(value, str):
        try:
            parsed = parse_text(value).exact
        except MoneyFormatError as exc:
            raise ValueError(f"置信度 confidence 无效：{exc}") from exc
    elif isinstance(value, Decimal):
        if not value.is_finite():
            raise ValueError("置信度 confidence 必须是有限值")
        parsed = value
    else:
        raise ValueError("置信度 confidence 只接受十进制文本或 Decimal")
    if not Decimal("0") <= parsed <= Decimal("1"):
        raise ValueError("置信度 confidence 必须在 0～1 之间")
    return parsed


def _decimal_plain(value: Decimal) -> str:
    return format(value, "f")


@dataclass(frozen=True)
class EvidenceSource:
    """差异的证据来源：只能由可回溯的原记录键、费率版本与来源字段构成。"""

    order_no: str
    order_record_id: str
    settlement_record_id: str
    rate_version: str | None = None
    order_rate_version: str | None = None
    settlement_rate_version: str | None = None
    rate_evidence: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        _require_text(self.order_no, "证据来源 order_no")
        _require_text(self.order_record_id, "证据来源 order_record_id")
        _require_text(self.settlement_record_id, "证据来源 settlement_record_id")
        for label, value in (
            ("rate_version", self.rate_version),
            ("order_rate_version", self.order_rate_version),
            ("settlement_rate_version", self.settlement_rate_version),
        ):
            _normalize_version(value, f"证据来源 {label}")
        evidence = self.rate_evidence
        if evidence is None:
            evidence = ()
        if isinstance(evidence, (str, bytes)):
            raise ValueError("证据来源 rate_evidence 必须是字符串序列")
        normalized: list[str] = []
        for item in evidence:
            _require_text(item, "证据来源 rate_evidence 项")
            normalized.append(item)
        object.__setattr__(self, "rate_evidence", tuple(normalized))

    @property
    def references(self) -> tuple[str, ...]:
        """结构化证据引用：始终包含订单与结算原记录键，禁止只给纯语言解释。"""
        refs = [
            f"order:{self.order_no}/{self.order_record_id}",
            f"settlement:{self.order_no}/{self.settlement_record_id}",
        ]
        if self.rate_version:
            refs.append(f"rate_version:{self.rate_version}")
        for text in self.rate_evidence:
            refs.append(f"rate_evidence:{text}")
        return tuple(refs)

    def to_dict(self) -> dict[str, Any]:
        return {
            "references": list(self.references),
            "order_no": self.order_no,
            "order_record_id": self.order_record_id,
            "settlement_record_id": self.settlement_record_id,
            "rate_version": self.rate_version,
            "order_rate_version": self.order_rate_version,
            "settlement_rate_version": self.settlement_rate_version,
            "rate_evidence": list(self.rate_evidence),
        }


@dataclass(frozen=True)
class DifferenceMetadata:
    """单条差异的补充输入：影响规模、证据完整度、期限、置信度与财务确认。"""

    order_no: str
    record_id: str
    impact_amount: Decimal | int | str | None = None
    evidence_completeness: int | None = None
    deadline: str | None = None
    confidence: Decimal | str | None = None
    confidence_basis: str | None = None
    confirmed_cause: str | None = None
    confirmed_by: str | None = None
    hypothesis: str | None = None
    next_evidence: str | None = None

    def __post_init__(self) -> None:
        _require_text(self.order_no, "差异元数据 order_no")
        _require_text(self.record_id, "差异元数据 record_id")

        if self.impact_amount is not None:
            parsed = _parse_money(self.impact_amount, "金额影响 impact_amount")
            if parsed < 0:
                raise ValueError("金额影响 impact_amount 不能为负数")
            object.__setattr__(self, "impact_amount", parsed)

        completeness = _validate_evidence_completeness(self.evidence_completeness)
        object.__setattr__(self, "evidence_completeness", completeness)
        object.__setattr__(self, "deadline", _validate_deadline(self.deadline))

        confidence = _validate_confidence(self.confidence)
        object.__setattr__(self, "confidence", confidence)
        object.__setattr__(
            self, "confidence_basis", _optional_text(self.confidence_basis, "置信度依据")
        )

        confirmed_cause = _optional_text(self.confirmed_cause, "已证实原因 confirmed_cause")
        confirmed_by = _optional_text(self.confirmed_by, "财务确认依据 confirmed_by")
        if confirmed_cause is not None and confirmed_by is None:
            raise ValueError("已证实原因 confirmed_cause 必须附财务确认依据 confirmed_by")
        object.__setattr__(self, "confirmed_cause", confirmed_cause)
        object.__setattr__(self, "confirmed_by", confirmed_by)
        object.__setattr__(self, "hypothesis", _optional_text(self.hypothesis, "待验证假设"))
        object.__setattr__(
            self, "next_evidence", _optional_text(self.next_evidence, "下一步取证")
        )


@dataclass(frozen=True)
class DifferenceEntry:
    """差异表的一行：可回溯字段、证据三类字段与排序依据。"""

    source_order_no: str
    source_record_id: str
    order_record_id: str
    settlement_record_id: str
    transaction_type: str
    currency: str
    period: str
    expected: Decimal
    actual: Decimal
    difference: Decimal
    unit: str
    rate_version: str | None
    order_rate_version: str | None
    settlement_rate_version: str | None
    pending_review: bool
    marks: tuple[str, ...]
    missing_detail: bool
    missing_items: tuple[str, ...]
    missing_detail_note: str | None
    evidence_source: EvidenceSource
    confirmed_cause: str | None
    hypothesis: str
    next_evidence: str
    impact_amount: Decimal
    evidence_completeness: int
    deadline: str | None
    confidence: Decimal | None
    confidence_basis: str | None
    confidence_note: str | None

    def __post_init__(self) -> None:
        _require_text(self.source_order_no, "差异 source_order_no")
        _require_text(self.source_record_id, "差异 source_record_id")
        _require_text(self.order_record_id, "差异 order_record_id")
        _require_text(self.settlement_record_id, "差异 settlement_record_id")
        _require_text(self.transaction_type, "差异 transaction_type")
        _require_text(self.currency, "差异 currency")
        _require_text(self.period, "差异 period")
        _require_text(self.unit, "差异 unit")
        if not isinstance(self.evidence_source, EvidenceSource):
            raise ValueError("差异证据来源必须包含可回溯的原记录键，不能只有文字说明")
        if (
            self.evidence_source.order_no != self.source_order_no
            or self.evidence_source.order_record_id != self.order_record_id
            or self.evidence_source.settlement_record_id != self.settlement_record_id
        ):
            raise ValueError("差异证据来源的记录键与差异记录不一致")
        if self.difference == 0:
            raise ValueError("差异表仅列非零差额，双零记录不生成差异项")

        marks = self.marks
        if isinstance(marks, (str, bytes)):
            raise ValueError("差异 marks 必须是字符串序列")
        normalized_marks: list[str] = []
        for item in marks:
            _require_text(item, "差异 mark")
            normalized_marks.append(item)
        object.__setattr__(self, "marks", tuple(normalized_marks))

        items = self.missing_items
        if isinstance(items, (str, bytes)):
            raise ValueError("缺明细项必须是字符串序列")
        normalized_items: list[str] = []
        for item in items:
            _require_text(item, "缺明细项")
            normalized_items.append(item)
        object.__setattr__(self, "missing_items", tuple(normalized_items))

        confirmed_cause = _optional_text(self.confirmed_cause, "已证实原因")
        object.__setattr__(self, "confirmed_cause", confirmed_cause)
        if not isinstance(self.hypothesis, str):
            raise ValueError("待验证假设必须是字符串")
        if not isinstance(self.next_evidence, str):
            raise ValueError("下一步取证必须是字符串")
        if confirmed_cause is None and (
            not self.hypothesis.strip() or not self.next_evidence.strip()
        ):
            raise ValueError("confirmed_cause 为空时 hypothesis 与 next_evidence 必须非空")

        if not isinstance(self.impact_amount, Decimal) or not self.impact_amount.is_finite():
            raise ValueError("金额影响必须是有限的 Decimal")
        if self.impact_amount < 0:
            raise ValueError("金额影响不能为负数")
        completeness = _validate_evidence_completeness(self.evidence_completeness)
        if completeness is None:
            raise ValueError("证据完整度不能为空")
        object.__setattr__(self, "evidence_completeness", completeness)
        object.__setattr__(self, "deadline", _validate_deadline(self.deadline))
        object.__setattr__(self, "confidence", _validate_confidence(self.confidence))
        object.__setattr__(
            self, "confidence_basis", _optional_text(self.confidence_basis, "置信度依据")
        )
        object.__setattr__(
            self, "confidence_note", _optional_text(self.confidence_note, "置信度标注")
        )
        object.__setattr__(
            self,
            "missing_detail_note",
            _optional_text(self.missing_detail_note, "缺明细说明"),
        )

    @property
    def mark(self) -> str | None:
        return "；".join(self.marks) if self.marks else None

    @property
    def rate_evidence(self) -> tuple[str, ...]:
        return self.evidence_source.rate_evidence

    @property
    def expected_display(self) -> str:
        return money_result(self.expected).display

    @property
    def actual_display(self) -> str:
        return money_result(self.actual).display

    @property
    def difference_display(self) -> str:
        return money_result(self.difference).display

    @property
    def impact_display(self) -> str:
        return money_result(self.impact_amount).display

    @property
    def record_key(self) -> str:
        return f"{self.source_order_no}/{self.source_record_id}"

    @property
    def order_record_key(self) -> str:
        return f"{self.source_order_no}/{self.order_record_id}"

    @property
    def settlement_record_key(self) -> str:
        return f"{self.source_order_no}/{self.settlement_record_id}"

    @property
    def query(self) -> dict[str, str]:
        return {
            "order_no": self.source_order_no,
            "record_id": self.source_record_id,
            "order_record_id": self.order_record_id,
            "settlement_record_id": self.settlement_record_id,
        }

    @property
    def query_string(self) -> str:
        return urlencode([(name, self.query[name]) for name in _QUERY_ORDER])

    def to_dict(self) -> dict[str, Any]:
        return {
            "source_order_no": self.source_order_no,
            "source_record_id": self.source_record_id,
            "order_record_id": self.order_record_id,
            "settlement_record_id": self.settlement_record_id,
            "transaction_type": self.transaction_type,
            "currency": self.currency,
            "period": self.period,
            "expected": self.expected_display,
            "expected_cents": money_result(self.expected).cents,
            "actual": self.actual_display,
            "actual_cents": money_result(self.actual).cents,
            "difference": self.difference_display,
            "difference_cents": money_result(self.difference).cents,
            "unit": self.unit,
            "fee_rate_version": self.rate_version,
            "rate_version": self.rate_version,
            "order_rate_version": self.order_rate_version,
            "settlement_rate_version": self.settlement_rate_version,
            "pending_review": self.pending_review,
            "mark": self.mark,
            "marks": list(self.marks),
            "missing_detail": self.missing_detail,
            "missing_items": list(self.missing_items),
            "missing_detail_note": self.missing_detail_note,
            "evidence_source": self.evidence_source.to_dict(),
            "confirmed_cause": self.confirmed_cause,
            "hypothesis": self.hypothesis,
            "next_evidence": self.next_evidence,
            "impact": self.impact_display,
            "impact_cents": money_result(self.impact_amount).cents,
            "evidence_completeness": self.evidence_completeness,
            "deadline": self.deadline,
            "confidence": (
                _decimal_plain(self.confidence) if self.confidence is not None else None
            ),
            "confidence_basis": self.confidence_basis,
            "confidence_note": self.confidence_note,
            "record_key": self.record_key,
            "order_record_key": self.order_record_key,
            "settlement_record_key": self.settlement_record_key,
            "query": self.query,
            "query_string": self.query_string,
        }


@dataclass(frozen=True)
class DifferenceTable:
    """排序后的差异表与缺明细 / 待核对订单范围。"""

    snapshot_id: str
    cutoff: str
    status: str
    entries: tuple[DifferenceEntry, ...]
    stop_reasons: tuple[str, ...] = ()
    required_items: tuple[str, ...] = ()
    missing_detail_orders: tuple[str, ...] = ()
    missing_detail_items: tuple[str, ...] = ()
    missing_details: tuple[tuple[str, tuple[str, ...]], ...] = ()
    pending_rate_orders: tuple[str, ...] = ()
    required_order_scope: tuple[str, ...] = ()
    missing_detail_entry_count: int = 0
    excluded_zero_count: int = 0
    missing_detail_note: str | None = None

    @property
    def missing_detail_order_count(self) -> int:
        return len(self.missing_detail_orders)

    def to_dict(self) -> dict[str, Any]:
        return {
            "snapshot_id": self.snapshot_id,
            "cutoff": self.cutoff,
            "status": self.status,
            "total": len(self.entries),
            "differences": [entry.to_dict() for entry in self.entries],
            "excluded_zero_count": self.excluded_zero_count,
            "missing_detail_orders": list(self.missing_detail_orders),
            "missing_detail_items": list(self.missing_detail_items),
            "missing_details": {
                order_no: list(items) for order_no, items in self.missing_details
            },
            "missing_detail_entry_count": self.missing_detail_entry_count,
            "missing_detail_order_count": self.missing_detail_order_count,
            "missing_detail_note": self.missing_detail_note,
            "pending_rate_orders": list(self.pending_rate_orders),
            "required_order_scope": list(self.required_order_scope),
            "stop_reasons": list(self.stop_reasons),
            "required_items": list(self.required_items),
        }


@dataclass(frozen=True)
class SourceRecordTrace:
    """按原单号与记录 ID 回溯到的原始订单 / 结算明细及匹配上下文。"""

    order: OrderDetail
    settlement: SettlementDetail
    matched: MatchedDetail
    query_order_no: str
    query_record_id: str

    def __post_init__(self) -> None:
        if not isinstance(self.order, OrderDetail):
            raise TypeError("回溯结果 order 必须是 finance.match.OrderDetail")
        if not isinstance(self.settlement, SettlementDetail):
            raise TypeError("回溯结果 settlement 必须是 finance.match.SettlementDetail")
        if not isinstance(self.matched, MatchedDetail):
            raise TypeError("回溯结果 matched 必须是 finance.match.MatchedDetail")
        _require_text(self.query_order_no, "查询 order_no")
        _require_text(self.query_record_id, "查询 record_id")

    @property
    def query(self) -> dict[str, str]:
        return {
            "order_no": self.query_order_no,
            "record_id": self.query_record_id,
            "order_record_id": self.order.record_id,
            "settlement_record_id": self.settlement.record_id,
        }

    @property
    def query_string(self) -> str:
        return urlencode([(name, self.query[name]) for name in _QUERY_ORDER])

    @property
    def record_key(self) -> str:
        return f"{self.query_order_no}/{self.settlement.record_id}"

    def to_dict(self) -> dict[str, Any]:
        order_result = money_result(self.order.expected_amount)
        amount_result = money_result(self.settlement.amount)
        return {
            "record_key": self.record_key,
            "query": self.query,
            "query_string": self.query_string,
            "order": {
                "record_id": self.order.record_id,
                "order_no": self.order.order_no,
                "transaction_type": self.order.transaction_type,
                "currency": self.order.currency,
                "period": self.order.period,
                "expected_amount": order_result.display,
                "expected_amount_cents": order_result.cents,
                "rate_version": self.order.rate_version,
                "detail_id": self.order.detail_id,
                "rate_evidence": self.order.rate_evidence,
            },
            "settlement": {
                "record_id": self.settlement.record_id,
                "order_no": self.settlement.order_no,
                "transaction_type": self.settlement.transaction_type,
                "currency": self.settlement.currency,
                "period": self.settlement.period,
                "amount": amount_result.display,
                "amount_cents": amount_result.cents,
                "sign_semantics": self.settlement.sign_semantics,
                "rate_version": self.settlement.rate_version,
                "detail_id": self.settlement.detail_id,
                "rate_evidence": self.settlement.rate_evidence,
            },
            "matched": {
                "order_record_id": self.matched.order_record_id,
                "settlement_record_id": self.matched.settlement_record_id,
                "expected": self.matched.expected_display,
                "actual": self.matched.actual_display,
                "difference": self.matched.difference_display,
                "unit": self.matched.unit,
                "rate_version": self.matched.rate_version,
                "pending_review": self.matched.pending_review,
            },
        }
