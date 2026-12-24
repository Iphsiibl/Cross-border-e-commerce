"""结算匹配快照与双口径并排比较的数据模型（FR-048 / T-104）。

金额遵循 ADR-0002：整数金额按原始分币整数解释（60000 → 600.00），
十进制文本与 Decimal 按主单位解释，拒绝浮点；展示统一 ROUND_HALF_UP 两位。
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from finance.precision import MoneyFormatError, money_result, parse_amount

SIGN_RECEIPT = "收"
SIGN_DEDUCTION = "扣"
VALID_SIGN_SEMANTICS = (SIGN_RECEIPT, SIGN_DEDUCTION)
MATCH_KEY_FIELDS = ("order_no", "transaction_type", "currency", "period")
PENDING_REVIEW_MARK = "待核对"
INCOMPARABLE_MARK = "不可比，待核对"


def _parse_amount(value: object, label: str) -> Decimal:
    try:
        return parse_amount(value).exact
    except MoneyFormatError as exc:
        raise ValueError(f"{label} 无效：{exc}") from exc


def _validate_text(value: object, label: str) -> None:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label} 必须是非空字符串")


def _validate_optional_text(value: object, label: str) -> None:
    if value is not None and not isinstance(value, str):
        raise ValueError(f"{label} 必须是字符串或 null")


@dataclass(frozen=True)
class OrderDetail:
    """订单明细：一条预期结算记录，按匹配键与结算明细逐条对应。"""

    record_id: str
    order_no: str | None
    transaction_type: str | None
    currency: str | None
    period: str | None
    expected_amount: Decimal
    rate_version: str | None = None
    detail_id: str | None = None
    rate_evidence: str | None = None

    def __post_init__(self) -> None:
        _validate_optional_text(self.detail_id, "共同明细标识")
        _validate_optional_text(self.rate_evidence, "费率适用依据")
        _validate_text(self.record_id, "订单明细 record_id")
        parsed = _parse_amount(self.expected_amount, "订单明细 expected_amount")
        if self.transaction_type == "退款" and parsed > 0:
            raise ValueError("退款预期金额须为负数或零")
        object.__setattr__(self, "expected_amount", parsed)
        _validate_optional_text(self.rate_version, "订单明细 rate_version")


@dataclass(frozen=True)
class SettlementDetail:
    """结算明细：一条实际结算记录，金额为大小，方向由 sign_semantics 表示。"""

    record_id: str
    order_no: str | None
    transaction_type: str | None
    currency: str | None
    period: str | None
    amount: Decimal
    sign_semantics: str | None = None
    rate_version: str | None = None
    detail_id: str | None = None
    rate_evidence: str | None = None

    def __post_init__(self) -> None:
        _validate_optional_text(self.detail_id, "共同明细标识")
        _validate_optional_text(self.rate_evidence, "费率适用依据")
        _validate_text(self.record_id, "结算明细 record_id")
        parsed = _parse_amount(self.amount, "结算明细 amount")
        if parsed < 0:
            raise ValueError("结算明细 amount 为金额大小，须非负；方向由 sign_semantics 表示")
        object.__setattr__(self, "amount", parsed)
        _validate_optional_text(self.sign_semantics, "结算明细 sign_semantics")
        _validate_optional_text(self.rate_version, "结算明细 rate_version")


@dataclass(frozen=True)
class ReconciliationSnapshot:
    """按观察截点固定的一致性快照；创建后不可变。"""

    snapshot_id: str
    cutoff: str
    orders: tuple[OrderDetail, ...]
    settlements: tuple[SettlementDetail, ...]


class _ComparisonFields:
    """共享两个对账行的原值展示与序列化规则。"""

    order_no: str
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
    def expected_cents(self) -> int:
        return money_result(self.expected).cents

    @property
    def actual_cents(self) -> int:
        return money_result(self.actual).cents

    @property
    def difference_cents(self) -> int:
        return money_result(self.difference).cents

    def _common_fields(self) -> dict[str, Any]:
        return {
            "order_no": self.order_no,
            "order_record_id": self.order_record_id,
            "settlement_record_id": self.settlement_record_id,
            "transaction_type": self.transaction_type,
            "currency": self.currency,
            "period": self.period,
            "expected": self.expected_display,
            "expected_cents": self.expected_cents,
            "actual": self.actual_display,
            "actual_cents": self.actual_cents,
            "difference": self.difference_display,
            "difference_cents": self.difference_cents,
            "unit": self.unit,
            "rate_version": self.rate_version,
            "order_rate_version": self.order_rate_version,
            "settlement_rate_version": self.settlement_rate_version,
            "pending_review": self.pending_review,
        }


@dataclass(frozen=True)
class MatchedDetail(_ComparisonFields):
    """一条匹配成功的订单明细与结算明细对比。"""

    order_no: str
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
    pending_review: bool
    order_rate_version: str | None = None
    settlement_rate_version: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return self._common_fields()


@dataclass(frozen=True)
class DifferenceRow(_ComparisonFields):
    """差异表的一行，保留原单号、原记录 ID、预期、实际、差额、单位与费率版本。"""

    order_no: str
    record_id: str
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
    mark: str | None
    pending_review: bool
    order_rate_version: str | None = None
    settlement_rate_version: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {**self._common_fields(), "record_id": self.record_id, "mark": self.mark}


@dataclass(frozen=True)
class UnmatchedDetail:
    """未匹配项：缺匹配键或找不到对应明细，带原因说明。"""

    side: str
    record_id: str
    order_no: str | None
    transaction_type: str | None
    currency: str | None
    period: str | None
    amount: Decimal | None
    reasons: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "side": self.side,
            "record_id": self.record_id,
            "order_no": self.order_no,
            "transaction_type": self.transaction_type,
            "currency": self.currency,
            "period": self.period,
            "amount": (
                money_result(self.amount).display if self.amount is not None else None
            ),
            "reasons": list(self.reasons),
        }


@dataclass(frozen=True)
class RowExpansionEntry:
    """行膨胀检查结果：同一订单对应多条预期或结算明细。"""

    order_no: str
    order_count: int
    settlement_count: int
    note: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "order_no": self.order_no,
            "order_count": self.order_count,
            "settlement_count": self.settlement_count,
            "note": self.note,
        }


@dataclass(frozen=True)
class ReconciliationResult:
    """对账结果：匹配结果、未匹配项、行膨胀检查结果与差异表。"""

    snapshot_id: str
    cutoff: str
    status: str  # reconciled | stopped
    matched: tuple[MatchedDetail, ...]
    unmatched: tuple[UnmatchedDetail, ...]
    row_expansion_flag: bool
    row_expansion: tuple[RowExpansionEntry, ...]
    differences: tuple[DifferenceRow, ...]
    stop_reasons: tuple[str, ...]
    required_items: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "snapshot_id": self.snapshot_id,
            "cutoff": self.cutoff,
            "status": self.status,
            "matched": [item.to_dict() for item in self.matched],
            "unmatched": [item.to_dict() for item in self.unmatched],
            "row_expansion_flag": self.row_expansion_flag,
            "row_expansion": [item.to_dict() for item in self.row_expansion],
            "differences": [item.to_dict() for item in self.differences],
            "stop_reasons": list(self.stop_reasons),
            "required_items": list(self.required_items),
        }


@dataclass(frozen=True)
class ErpProfitSummary:
    """ERP 销售利润汇总输入（同周期对照 Agent 利润桥）。"""

    period: str
    currency: str
    sales_profit: Decimal
    received_amount: Decimal | None = None
    refund_periods: tuple[tuple[str, str], ...] = ()
    refund_attribution_evidence: str | None = None

    def __post_init__(self) -> None:
        _validate_optional_text(self.refund_attribution_evidence, "退款归属依据")
        periods = []
        for pair in self.refund_periods:
            if not isinstance(pair, (tuple, list)) or len(pair) != 2:
                raise ValueError("退款须提供原交易周期和结算周期")
            original, settled = pair
            _validate_text(original, "原交易周期")
            _validate_text(settled, "结算周期")
            periods.append((original, settled))
        object.__setattr__(self, "refund_periods", tuple(periods))
        _validate_text(self.period, "ERP 汇总 period")
        _validate_text(self.currency, "ERP 汇总 currency")
        parsed_profit = _parse_amount(self.sales_profit, "ERP 汇总 sales_profit")
        object.__setattr__(self, "sales_profit", parsed_profit)
        if self.received_amount is not None:
            parsed_received = _parse_amount(self.received_amount, "ERP 汇总 received_amount")
            object.__setattr__(self, "received_amount", parsed_received)


@dataclass(frozen=True)
class BasisColumn:
    """并排展示中的一列。"""

    basis: str
    amount: Decimal | None
    display: str | None
    cents: int | None
    currency: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "basis": self.basis,
            "value": self.display,
            "currency": self.currency,
        }


@dataclass(frozen=True)
class BasisComponent:
    """双口径差额组成项。"""

    name: str
    amount: Decimal
    display: str

    def to_dict(self) -> dict[str, Any]:
        return {"name": self.name, "amount": self.display}


@dataclass(frozen=True)
class ProfitBasisComparison:
    """Agent 贡献利润与 ERP 销售利润汇总并排比较结果（ACC-315）。"""

    period: str
    currency: str
    columns: tuple[BasisColumn, ...]
    agent_profit: Decimal | None
    agent_profit_display: str | None
    agent_profit_cents: int | None
    erp_profit: Decimal
    erp_profit_display: str
    erp_profit_cents: int
    difference: Decimal | None
    difference_display: str | None
    difference_cents: int | None
    comparable: bool
    mark: str | None
    explanation: str
    components: tuple[BasisComponent, ...]
    refund_periods: tuple[tuple[str, str], ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "period": self.period,
            "currency": self.currency,
            "columns": [column.to_dict() for column in self.columns],
            "difference": self.difference_display,
            "difference_cents": self.difference_cents,
            "comparable": self.comparable,
            "mark": self.mark,
            "explanation": self.explanation,
            "components": [component.to_dict() for component in self.components],
            "refund_periods": [list(pair) for pair in self.refund_periods],
        }
