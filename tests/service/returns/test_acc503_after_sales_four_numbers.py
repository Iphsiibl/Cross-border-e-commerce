"""T-502 / FR-074 售后四数字（ACC-503）。

依据：specs/assets/FR-074.yaml、specs/index.yaml T-502、
S-001 §8.5.2 FR-074（L2238-2257）、§14.1.5（L3165）、C-04。

业务口径（FR-074 rules）：
- 退货申请数来自客户申请，不代表已退回件数；
- 实收退货件数来自仓库收货，不代表全部可再次销售；
- 退款金额来自资金退款，不代表退货件数；
- 关闭工单数来自客服状态，不代表客户必然满意；
- 某来源缺失时该数字为空并标注「来源缺失」，不以其他数字代替。
"""

from __future__ import annotations

import json
from decimal import Decimal

import pytest

from service.returns import (
    MISSING_SOURCE_MARK,
    NOT_REPRESENTING_CLOSED_TICKETS,
    NOT_REPRESENTING_RECEIVED_RETURNS,
    NOT_REPRESENTING_REFUND_AMOUNT,
    NOT_REPRESENTING_RETURN_REQUESTS,
    SOURCE_CUSTOMER_APPLICATION,
    SOURCE_CUSTOMER_SERVICE_STATUS,
    SOURCE_FUNDING_REFUND,
    SOURCE_WAREHOUSE_RECEIPT,
    AfterSalesInputError,
    AfterSalesSources,
    FundingRefund,
    summarize_after_sales,
)
from returns_support import acc503_sources


# ---------------------------------------------------------------------------
# ACC-503 主断言：四个数字各附来源与「不代表」说明
# ---------------------------------------------------------------------------


def test_acc503_four_numbers_with_sources_and_not_representing():
    """申请 12 条、仓库收货 9 件、退款 300 USD、关闭工单 10 条 → 四项指标与来源说明。"""
    summary = summarize_after_sales(acc503_sources())

    assert summary.return_requests.value == 12
    assert summary.return_requests.display == "12"
    assert summary.return_requests.currency is None
    assert summary.received_returns.value == 9
    assert summary.received_returns.display == "9"
    assert summary.received_returns.currency is None
    assert summary.refund_amount.value == Decimal("300")
    assert summary.refund_amount.currency == "USD"
    assert summary.refund_amount.display == "300.00 USD"
    assert summary.closed_tickets.value == 10
    assert summary.closed_tickets.display == "10"
    assert summary.closed_tickets.currency is None

    expected_sources = [
        (summary.return_requests, SOURCE_CUSTOMER_APPLICATION, NOT_REPRESENTING_RETURN_REQUESTS),
        (summary.received_returns, SOURCE_WAREHOUSE_RECEIPT, NOT_REPRESENTING_RECEIVED_RETURNS),
        (summary.refund_amount, SOURCE_FUNDING_REFUND, NOT_REPRESENTING_REFUND_AMOUNT),
        (summary.closed_tickets, SOURCE_CUSTOMER_SERVICE_STATUS, NOT_REPRESENTING_CLOSED_TICKETS),
    ]
    for metric, source, not_representing in expected_sources:
        assert metric.source_fact == source
        assert metric.not_representing == not_representing
        assert metric.not_representing.startswith("不代表")
        assert metric.missing_source is False
        assert metric.note is None
        assert MISSING_SOURCE_MARK not in metric.source_fact

    payload = summary.to_dict()
    assert payload["return_requests"] == {
        "value": "12",
        "currency": None,
        "source_fact": "客户申请",
        "not_representing": "不代表已退回件数",
        "missing_source": False,
        "note": None,
    }
    assert payload["received_returns"]["value"] == "9"
    assert payload["received_returns"]["source_fact"] == "仓库收货"
    assert payload["refund_amount"]["value"] == "300.00 USD"
    assert payload["refund_amount"]["currency"] == "USD"
    assert payload["refund_amount"]["source_fact"] == "资金退款"
    assert payload["closed_tickets"]["value"] == "10"
    assert payload["closed_tickets"]["not_representing"] == "不代表客户必然满意"
    assert json.loads(json.dumps(payload, ensure_ascii=False)) == payload


# ---------------------------------------------------------------------------
# ACC-503 缺失资金来源：金额为空并标注「来源缺失」
# ---------------------------------------------------------------------------


def test_acc503_missing_funding_source_leaves_refund_empty_and_marked():
    """删除资金来源后 refund_amount 为空并标注「来源缺失」，其他三个数字不变。"""
    summary = summarize_after_sales(acc503_sources(refund=None))
    refund = summary.refund_amount
    assert refund.value is None
    assert refund.display is None
    assert refund.currency is None
    assert refund.missing_source is True
    assert refund.source_fact == MISSING_SOURCE_MARK
    assert MISSING_SOURCE_MARK in refund.source_fact
    assert MISSING_SOURCE_MARK in refund.note
    assert "资金退款" in refund.note
    assert refund.not_representing == NOT_REPRESENTING_REFUND_AMOUNT

    assert summary.return_requests.value == 12
    assert summary.received_returns.value == 9
    assert summary.closed_tickets.value == 10
    assert summary.return_requests.missing_source is False
    assert summary.received_returns.missing_source is False
    assert summary.closed_tickets.missing_source is False

    payload = summary.to_dict()
    assert payload["refund_amount"]["value"] is None
    assert payload["refund_amount"]["currency"] is None
    assert payload["refund_amount"]["missing_source"] is True
    assert MISSING_SOURCE_MARK in payload["refund_amount"]["source_fact"]
    assert MISSING_SOURCE_MARK in payload["refund_amount"]["note"]


def test_deleting_funding_source_from_input_defaults_to_missing():
    """输入只保留申请、收货与工单来源（不传资金）时，退款金额同样为空并标注来源缺失。"""
    sources = AfterSalesSources(
        return_requests=12,
        received_returns=9,
        closed_tickets=10,
    )
    summary = summarize_after_sales(sources)
    assert summary.refund_amount.value is None
    assert summary.refund_amount.missing_source is True
    assert MISSING_SOURCE_MARK in summary.refund_amount.note


@pytest.mark.parametrize(
    ("field", "metric_name", "dataset"),
    [
        ("return_requests", "return_requests", "客户申请"),
        ("received_returns", "received_returns", "仓库收货"),
        ("refund", "refund_amount", "资金退款"),
        ("closed_tickets", "closed_tickets", "客服状态"),
    ],
)
def test_each_missing_source_is_null_and_marked_without_substitution(
    field, metric_name, dataset
):
    """任一来源缺失时该项为空并标注来源缺失，其他三项保留原值，不以其他数字代替。"""
    kwargs = {
        "return_requests": 12,
        "received_returns": 9,
        "refund": FundingRefund(amount=Decimal("300"), currency="USD"),
        "closed_tickets": 10,
    }
    kwargs[field] = None
    summary = summarize_after_sales(AfterSalesSources(**kwargs))
    metric = getattr(summary, metric_name)
    assert metric.value is None
    assert metric.display is None
    assert metric.currency is None
    assert metric.missing_source is True
    assert metric.source_fact == MISSING_SOURCE_MARK
    assert MISSING_SOURCE_MARK in metric.note
    assert dataset in metric.note
    assert metric.not_representing

    other_names = {
        "return_requests",
        "received_returns",
        "refund_amount",
        "closed_tickets",
    } - {metric_name}
    for other_name in other_names:
        other = getattr(summary, other_name)
        assert other.value is not None
        assert other.missing_source is False
        assert other.note is None or MISSING_SOURCE_MARK not in other.note


def test_all_sources_missing_returns_all_empty_with_notes():
    """四个来源全部缺失时四项均为空并逐项标注来源缺失，不报错也不补 0。"""
    summary = summarize_after_sales(AfterSalesSources())
    assert len(summary.metrics) == 4
    for metric in summary.metrics:
        assert metric.value is None
        assert metric.display is None
        assert metric.currency is None
        assert metric.missing_source is True
        assert metric.source_fact == MISSING_SOURCE_MARK
        assert MISSING_SOURCE_MARK in metric.note
        assert metric.not_representing.startswith("不代表")


def test_zero_values_are_real_values_not_missing_sources():
    """零值代表来源存在且数值为零，不标注来源缺失。"""
    summary = summarize_after_sales(
        AfterSalesSources(
            return_requests=0,
            received_returns=0,
            refund=FundingRefund(amount=Decimal("0"), currency="USD"),
            closed_tickets=0,
        )
    )
    assert summary.return_requests.value == 0
    assert summary.return_requests.display == "0"
    assert summary.return_requests.missing_source is False
    assert summary.received_returns.value == 0
    assert summary.received_returns.missing_source is False
    assert summary.refund_amount.value == Decimal("0")
    assert summary.refund_amount.display == "0.00 USD"
    assert summary.refund_amount.missing_source is False
    assert summary.refund_amount.source_fact == SOURCE_FUNDING_REFUND
    assert summary.closed_tickets.value == 0
    assert summary.closed_tickets.missing_source is False


# ---------------------------------------------------------------------------
# 金额口径与输入校验
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("amount", "exact", "display"),
    [
        (Decimal("300"), Decimal("300"), "300.00"),
        ("300.5", Decimal("300.5"), "300.50"),
        (30000, Decimal("300.00"), "300.00"),
        ("0.005", Decimal("0.005"), "0.01"),
    ],
)
def test_refund_amount_uses_money_contract(amount, exact, display):
    """退款金额遵循 ADR-0002：int 为分币整数，文本与 Decimal 为主单位，展示两位。"""
    summary = summarize_after_sales(
        acc503_sources(refund=FundingRefund(amount=amount, currency="USD"))
    )
    assert summary.refund_amount.value == exact
    assert summary.refund_amount.display == f"{display} USD"


@pytest.mark.parametrize(
    "amount",
    [float(300), float("nan"), True, None, "TEST_SECRET", "1e2", "-1"],
)
def test_funding_rejects_invalid_amount_without_echo(amount):
    """浮点、NaN、布尔、None、非法金额文本与负文本金额拒绝，且不回显传入内容。"""
    with pytest.raises(AfterSalesInputError) as excinfo:
        FundingRefund(amount=amount, currency="USD")
    assert "TEST_SECRET" not in str(excinfo.value)


def test_funding_rejects_negative_amount_and_blank_currency():
    """负数金额与空白币种拒绝。"""
    with pytest.raises(AfterSalesInputError):
        FundingRefund(amount=-1, currency="USD")
    with pytest.raises(AfterSalesInputError):
        FundingRefund(amount=Decimal("-1"), currency="USD")
    for currency in ("", "   ", "\t\n", None, 123):
        with pytest.raises(AfterSalesInputError, match="currency"):
            FundingRefund(amount=Decimal("300"), currency=currency)


@pytest.mark.parametrize("field", ["return_requests", "received_returns", "closed_tickets"])
@pytest.mark.parametrize(
    "invalid", [-1, True, False, "12", "TEST_SECRET", 1.5, Decimal("12")]
)
def test_counts_reject_negative_bool_and_non_integer(field, invalid):
    """申请数、实收件数、关闭工单数必须是非负整数；非法值拒绝且不回显。"""
    with pytest.raises(AfterSalesInputError) as excinfo:
        AfterSalesSources(**{field: invalid})
    assert field in str(excinfo.value)
    assert "TEST_SECRET" not in str(excinfo.value)


def test_refund_field_requires_funding_refund_type():
    """资金退款来源必须是 FundingRefund 或 None，不能用字典或裸数字冒充。"""
    with pytest.raises(AfterSalesInputError, match="refund"):
        AfterSalesSources(refund={"amount": Decimal("300"), "currency": "USD"})
    with pytest.raises(AfterSalesInputError, match="refund"):
        AfterSalesSources(refund=300)


@pytest.mark.parametrize("bad", [None, {"return_requests": 12}, "TEST_SECRET", 12])
def test_summarize_rejects_wrong_input_without_echo(bad):
    """summarize_after_sales 只接受 AfterSalesSources；非法输入不泄露传入内容。"""
    with pytest.raises(AfterSalesInputError) as excinfo:
        summarize_after_sales(bad)
    assert "TEST_SECRET" not in str(excinfo.value)
