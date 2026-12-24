"""退货流程与售后四数字的只读数据模型（FR-073、FR-074 / T-502）。

口径事项：
- RMA 阶段固定为申请 → 授权 → 收货 → 检验 → 处置；缺少某阶段记录时状态为空
  并说明，不推断已完成（FR-073、C-04）。
- 退款与库存回补是两类不同动作，使用彼此独立的数据类分别记录，退款金额
  不参与任何回补件数计算（FR-073、ACC-502）。
- 售后四数字来源不同，互不代表；来源缺失时该数字为空并标注「来源缺失」
  （FR-074、ACC-503）。
- 金额遵循 ADR-0002：int 按分币整数解释，文本与 Decimal 按主单位解释，
  拒绝浮点；展示统一 ROUND_HALF_UP 两位。
- 所有对象不可变，可安全并发只读使用。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

from finance.precision import Money, MoneyFormatError, money_result, parse_amount

# ---------------------------------------------------------------------------
# FR-073 RMA 口径常量
# ---------------------------------------------------------------------------

RMA_STAGES = ("申请", "授权", "收货", "检验", "处置")
STAGE_DONE = "完成"
STAGE_PENDING = "待处理"
VALID_STAGE_STATUSES = (STAGE_DONE, STAGE_PENDING)

RESTOCK_RESTOCK = "回补"
RESTOCK_NONE = "无"
VALID_RESTOCK_ACTIONS = (RESTOCK_RESTOCK, RESTOCK_NONE)

SOURCE_FUNDING_REFUND = "资金退款"
SOURCE_STOCK_RESTOCK = "库存回补"

# ---------------------------------------------------------------------------
# FR-074 售后四数字口径常量
# ---------------------------------------------------------------------------

MISSING_SOURCE_MARK = "来源缺失"
SOURCE_CUSTOMER_APPLICATION = "客户申请"
SOURCE_WAREHOUSE_RECEIPT = "仓库收货"
SOURCE_CUSTOMER_SERVICE_STATUS = "客服状态"

NOT_REPRESENTING_RETURN_REQUESTS = "不代表已退回件数"
NOT_REPRESENTING_RECEIVED_RETURNS = "不代表全部可再次销售"
NOT_REPRESENTING_REFUND_AMOUNT = "不代表退货件数"
NOT_REPRESENTING_CLOSED_TICKETS = "不代表客户必然满意"

MoneyInput = Decimal | str | int


class ReturnsError(ValueError):
    """退货与售后数据处理的业务错误基类。"""


class RmaInputError(ReturnsError):
    """RMA 输入字段非法或类型不符（FR-073）。"""


class RmaConflictError(ReturnsError):
    """同一 RMA 阶段存在互相冲突的记录（FR-073：停止并说明）。"""


class AfterSalesInputError(ReturnsError):
    """售后四数字输入字段非法或类型不符（FR-074）。"""


def _require_text(field: str, value: object, error_cls: type[ReturnsError]) -> None:
    """只检查是否是含非空白内容的文本；错误消息不回显传入值。"""
    if not isinstance(value, str) or not value.strip():
        raise error_cls(f"{field} 必须是非空白文本")


def _parse_non_negative_money(
    value: object, label: str, error_cls: type[ReturnsError]
) -> Money:
    """按 ADR-0002 解析金额并拒绝负数；错误消息不回显原始输入。"""
    try:
        parsed = parse_amount(value)  # type: ignore[arg-type]
    except MoneyFormatError as exc:
        raise error_cls(f"{label}无效：{exc}") from None
    if parsed.exact < 0:
        raise error_cls(f"{label}不能为负")
    return parsed


def _require_non_negative_int(
    field: str, value: object, error_cls: type[ReturnsError]
) -> None:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise error_cls(f"{field} 必须是非负整数")


# ---------------------------------------------------------------------------
# FR-073 输入模型
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class RmaStageRecord:
    """一条 RMA 阶段记录；状态只能是完成或待处理。"""

    stage: str
    status: str

    def __post_init__(self) -> None:
        if self.stage not in RMA_STAGES:
            raise RmaInputError(f"RMA 阶段非法，仅支持：{'、'.join(RMA_STAGES)}")
        if self.status not in VALID_STAGE_STATUSES:
            raise RmaInputError(
                f"RMA 阶段状态非法，仅支持：{'、'.join(VALID_STAGE_STATUSES)}"
            )


@dataclass(frozen=True)
class RmaRefundRecord:
    """退款动作记录：金额与币种；与库存回补记录分开。"""

    amount: MoneyInput
    currency: str
    money: Money = field(init=False, repr=False)

    def __post_init__(self) -> None:
        _require_text("refund.currency", self.currency, RmaInputError)
        parsed = _parse_non_negative_money(self.amount, "退款金额", RmaInputError)
        object.__setattr__(self, "money", parsed)
        object.__setattr__(self, "amount", parsed.exact)


@dataclass(frozen=True)
class RmaRestockRecord:
    """库存回补动作记录：动作与件数；不从退款金额折算件数。"""

    action: str
    quantity: int | None = None

    def __post_init__(self) -> None:
        if self.action not in VALID_RESTOCK_ACTIONS:
            raise RmaInputError(
                f"库存回补动作非法，仅支持：{'、'.join(VALID_RESTOCK_ACTIONS)}"
            )
        if self.action == RESTOCK_NONE:
            if self.quantity is None:
                object.__setattr__(self, "quantity", 0)
            elif (
                isinstance(self.quantity, bool)
                or not isinstance(self.quantity, int)
                or self.quantity != 0
            ):
                raise RmaInputError("库存回补动作为「无」时回补件数只能是 0 或缺省")
        elif (
            isinstance(self.quantity, bool)
            or not isinstance(self.quantity, int)
            or self.quantity <= 0
        ):
            raise RmaInputError("库存回补动作为「回补」时回补件数必须是正整数")


@dataclass(frozen=True)
class RmaRecord:
    """一条 RMA 记录（§14.1.5：rma_id、order_no、return_no、stage、refund_action、
    restock_action、inspection_record）。订单与退货数据由本地模拟 ERP 解析后传入。"""

    rma_id: str
    order_no: str
    return_no: str
    stages: tuple[RmaStageRecord, ...] = ()
    inspection_record: str | None = None
    refund: RmaRefundRecord | None = None
    restock: RmaRestockRecord | None = None

    def __post_init__(self) -> None:
        _require_text("rma_id", self.rma_id, RmaInputError)
        _require_text("order_no", self.order_no, RmaInputError)
        _require_text("return_no", self.return_no, RmaInputError)
        if self.inspection_record is not None:
            _require_text("inspection_record", self.inspection_record, RmaInputError)
        if self.stages is None or not isinstance(self.stages, (list, tuple)):
            raise RmaInputError("stages 必须是阶段记录列表或元组")
        for item in self.stages:
            if not isinstance(item, RmaStageRecord):
                raise RmaInputError("stages 只能包含 RmaStageRecord 阶段记录")
        object.__setattr__(self, "stages", tuple(self.stages))
        if self.refund is not None and not isinstance(self.refund, RmaRefundRecord):
            raise RmaInputError("refund 必须是 RmaRefundRecord 或 None")
        if self.restock is not None and not isinstance(self.restock, RmaRestockRecord):
            raise RmaInputError("restock 必须是 RmaRestockRecord 或 None")


# ---------------------------------------------------------------------------
# FR-073 输出模型
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class RmaStageStatus:
    """单个 RMA 阶段状态；记录缺失时 status 为 None 并在 note 说明。"""

    stage: str
    status: str | None
    note: str | None = None


@dataclass(frozen=True)
class RmaRefundAction:
    """分离的退款动作记录；只包含金额与币种，不包含回补件数。"""

    amount: Decimal
    currency: str
    display: str
    source_fact: str = SOURCE_FUNDING_REFUND

    def to_dict(self) -> dict[str, Any]:
        return {
            "amount": money_result(self.amount).display,
            "currency": self.currency,
            "display": self.display,
            "source_fact": self.source_fact,
        }


@dataclass(frozen=True)
class RmaRestockAction:
    """分离的库存回补动作记录；只来自显式回补记录，不含退款金额。"""

    action: str
    quantity: int
    source_fact: str = SOURCE_STOCK_RESTOCK

    def to_dict(self) -> dict[str, Any]:
        return {
            "action": self.action,
            "quantity": self.quantity,
            "source_fact": self.source_fact,
        }


@dataclass(frozen=True)
class RmaTrackingResult:
    """RMA 各阶段状态、订单与质检关联、退款与库存回补的分离记录。"""

    rma_id: str
    order_no: str
    return_no: str
    inspection_record: str | None
    link_complete: bool
    missing_links: tuple[str, ...]
    stages: tuple[RmaStageStatus, ...]
    refund: RmaRefundAction | None
    restock: RmaRestockAction | None
    notes: tuple[str, ...]

    @property
    def stage_map(self) -> dict[str, str | None]:
        return {item.stage: item.status for item in self.stages}

    @property
    def refund_amount(self) -> Decimal | None:
        return None if self.refund is None else self.refund.amount

    @property
    def refund_currency(self) -> str | None:
        return None if self.refund is None else self.refund.currency

    @property
    def restock_action(self) -> str | None:
        return None if self.restock is None else self.restock.action

    def to_dict(self) -> dict[str, Any]:
        links = {
            "rma_id": self.rma_id,
            "order_no": self.order_no,
            "return_no": self.return_no,
            "inspection_record": self.inspection_record,
        }
        return {
            "rma_id": self.rma_id,
            "order_no": self.order_no,
            "return_no": self.return_no,
            "inspection_record": self.inspection_record,
            "links": links,
            "link_complete": self.link_complete,
            "missing_links": list(self.missing_links),
            "stages": [
                {"stage": item.stage, "status": item.status, "note": item.note}
                for item in self.stages
            ],
            "refund": None if self.refund is None else self.refund.to_dict(),
            "restock": None if self.restock is None else self.restock.to_dict(),
            "refund_amount": None if self.refund is None else self.refund.display,
            "restock_action": None if self.restock is None else self.restock.action,
            "notes": list(self.notes),
        }


# ---------------------------------------------------------------------------
# FR-074 输入与输出模型
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class FundingRefund:
    """资金退款来源：金额与币种，遵循 ADR-0002 金额口径。"""

    amount: MoneyInput
    currency: str
    money: Money = field(init=False, repr=False)

    def __post_init__(self) -> None:
        _require_text("funding.currency", self.currency, AfterSalesInputError)
        parsed = _parse_non_negative_money(
            self.amount, "退款金额", AfterSalesInputError
        )
        object.__setattr__(self, "money", parsed)
        object.__setattr__(self, "amount", parsed.exact)


@dataclass(frozen=True)
class AfterSalesSources:
    """售后四类来源输入；字段为 None 表示该来源缺失，不以其他来源代替。"""

    return_requests: int | None = None
    received_returns: int | None = None
    refund: FundingRefund | None = None
    closed_tickets: int | None = None

    def __post_init__(self) -> None:
        for field in ("return_requests", "received_returns", "closed_tickets"):
            value = getattr(self, field)
            if value is not None:
                _require_non_negative_int(field, value, AfterSalesInputError)
        if self.refund is not None and not isinstance(self.refund, FundingRefund):
            raise AfterSalesInputError(
                "refund 必须是 FundingRefund 资金退款来源或 None"
            )


@dataclass(frozen=True)
class AfterSalesMetric:
    """单项售后指标：数值、来源事实与「不代表什么」说明。"""

    name: str
    value: int | Decimal | None
    currency: str | None
    display: str | None
    source_fact: str
    not_representing: str
    missing_source: bool
    note: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "value": self.display,
            "currency": self.currency,
            "source_fact": self.source_fact,
            "not_representing": self.not_representing,
            "missing_source": self.missing_source,
            "note": self.note,
        }


@dataclass(frozen=True)
class AfterSalesSummary:
    """售后四数字：退货申请数、实收退货件数、退款金额、关闭工单数。"""

    return_requests: AfterSalesMetric
    received_returns: AfterSalesMetric
    refund_amount: AfterSalesMetric
    closed_tickets: AfterSalesMetric

    @property
    def metrics(self) -> tuple[AfterSalesMetric, ...]:
        return (
            self.return_requests,
            self.received_returns,
            self.refund_amount,
            self.closed_tickets,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "return_requests": self.return_requests.to_dict(),
            "received_returns": self.received_returns.to_dict(),
            "refund_amount": self.refund_amount.to_dict(),
            "closed_tickets": self.closed_tickets.to_dict(),
        }
