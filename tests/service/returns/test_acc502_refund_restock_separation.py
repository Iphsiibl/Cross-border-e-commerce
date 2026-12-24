"""T-502 / FR-073 退款与库存回补分离（ACC-502）。

依据：specs/assets/FR-073.yaml、specs/index.yaml T-502、
S-001 §8.5.1 FR-073（L2234-2236）、§14.1.5（L3164）、C-04。

业务口径（FR-073 rules）：
- 退款与库存回补是两类不同动作，分别记录、分别统计；
- 不得把退款金额折算为回补件数；
- 缺少动作记录时状态为空并说明，不推断；
- 金额遵循 ADR-0002：int 按分币整数，文本与 Decimal 按主单位，拒绝浮点。
"""

from __future__ import annotations

import json
from decimal import Decimal

import pytest

from service.returns import (
    RmaInputError,
    RmaRefundRecord,
    RmaRestockRecord,
    track_rma,
)
from returns_support import acc502_rma


# ---------------------------------------------------------------------------
# ACC-502 主断言：退款 30 USD 与不补货为两条分离记录
# ---------------------------------------------------------------------------


def test_acc502_refund_and_restock_are_two_separated_records():
    """已退款 30 USD 但未回补库存 → refund_amount=30 USD 与 restock_action=无 分离输出。"""
    result = track_rma(acc502_rma())
    assert result.refund_amount == Decimal("30")
    assert result.refund_currency == "USD"
    assert result.refund is not None
    assert result.restock is not None
    assert result.refund.display == "30.00 USD"
    assert result.refund.source_fact == "资金退款"
    assert result.restock_action == "无"
    assert result.restock.action == "无"
    assert result.restock.quantity == 0
    # 两类记录结构上分离：退款记录没有件数字段，回补记录没有金额字段。
    assert type(result.refund) is not type(result.restock)
    assert not hasattr(result.refund, "quantity")
    assert not hasattr(result.restock, "amount")
    assert result.notes == ()

    payload = result.to_dict()
    assert payload["refund_amount"] == "30.00 USD"
    assert payload["restock_action"] == "无"
    assert payload["refund"] == {
        "amount": "30.00",
        "currency": "USD",
        "display": "30.00 USD",
        "source_fact": "资金退款",
    }
    assert payload["restock"] == {
        "action": "无",
        "quantity": 0,
        "source_fact": "库存回补",
    }
    assert json.loads(json.dumps(payload, ensure_ascii=False)) == payload


def test_acc502_refund_amount_is_never_converted_into_restock_quantity():
    """退款金额取任意大小都不会折算成回补件数；不补货时回补件数恒为 0。"""
    for amount in (Decimal("30"), Decimal("300"), Decimal("0.01"), Decimal("0")):
        result = track_rma(acc502_rma(refund=RmaRefundRecord(amount=amount, currency="USD")))
        assert result.restock is not None
        assert result.restock.action == "无"
        assert result.restock.quantity == 0


def test_restock_quantity_comes_only_from_explicit_restock_record():
    """回补件数只取自显式回补记录，不取自退款金额；补货动作与金额互不影响。"""
    result = track_rma(acc502_rma(restock=RmaRestockRecord(action="回补", quantity=2)))
    assert result.refund_amount == Decimal("30")
    assert result.restock is not None
    assert result.restock.action == "回补"
    assert result.restock.quantity == 2


# ---------------------------------------------------------------------------
# 异常与边界：缺失动作记录为空并说明，不推断
# ---------------------------------------------------------------------------


def test_missing_refund_record_leaves_refund_empty_with_explanation():
    """缺少退款记录时退款金额为空并说明，不影响库存回补记录。"""
    result = track_rma(acc502_rma(refund=None))
    assert result.refund is None
    assert result.refund_amount is None
    assert result.refund_currency is None
    assert result.restock is not None
    assert result.restock_action == "无"
    assert any("退款" in note and "为空" in note for note in result.notes)
    payload = result.to_dict()
    assert payload["refund"] is None
    assert payload["refund_amount"] is None
    assert payload["restock_action"] == "无"


def test_missing_restock_record_leaves_restock_empty_with_explanation():
    """缺少库存回补记录时回补状态为空并说明，不把退款金额推定为回补件数。"""
    result = track_rma(acc502_rma(restock=None))
    assert result.restock is None
    assert result.restock_action is None
    assert result.refund_amount == Decimal("30")
    assert any("库存回补" in note and "为空" in note for note in result.notes)
    payload = result.to_dict()
    assert payload["restock"] is None
    assert payload["restock_action"] is None
    assert payload["refund_amount"] == "30.00 USD"


# ---------------------------------------------------------------------------
# 金额口径与输入校验
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "exact", "display"),
    [
        (Decimal("300"), Decimal("300"), "300.00"),
        ("30.5", Decimal("30.5"), "30.50"),
        ("30.005", Decimal("30.005"), "30.01"),
        (3000, Decimal("30.00"), "30.00"),
        (0, Decimal("0.00"), "0.00"),
    ],
)
def test_refund_amount_follows_money_contract(raw, exact, display):
    """退款金额按 ADR-0002：int 为分币整数，文本与 Decimal 为主单位，展示两位 ROUND_HALF_UP。"""
    record = RmaRefundRecord(amount=raw, currency="USD")
    assert record.amount == exact
    result = track_rma(acc502_rma(refund=record))
    assert result.refund is not None
    assert result.refund.amount == exact
    assert result.refund.display == f"{display} USD"


@pytest.mark.parametrize(
    "amount",
    [float(30.0), float("nan"), True, None, "TEST_SECRET", "NaN", "1e3", "-1"],
)
def test_refund_invalid_amount_rejected_without_echo(amount):
    """浮点、NaN、布尔、None、非法文本与负文本金额均拒绝，且不回显传入内容。"""
    with pytest.raises(RmaInputError) as excinfo:
        RmaRefundRecord(amount=amount, currency="USD")
    assert "TEST_SECRET" not in str(excinfo.value)


def test_negative_refund_amount_is_rejected():
    """负数退款金额（负分币整数或负 Decimal）拒绝。"""
    with pytest.raises(RmaInputError):
        RmaRefundRecord(amount=-1, currency="USD")
    with pytest.raises(RmaInputError):
        RmaRefundRecord(amount=Decimal("-0.01"), currency="USD")


@pytest.mark.parametrize("currency", ["", "   ", "\t\n", None, 123])
def test_refund_currency_must_be_non_blank_text(currency):
    """退款币种必须是非空白文本。"""
    with pytest.raises(RmaInputError, match="currency"):
        RmaRefundRecord(amount=Decimal("30"), currency=currency)


@pytest.mark.parametrize("action", ["TEST_SECRET", "", "   ", None, 123, "已回补"])
def test_restock_action_must_be_supported_value(action):
    """库存回补动作仅支持明确登记的动作值，非法值拒绝且不回显。"""
    with pytest.raises(RmaInputError) as excinfo:
        RmaRestockRecord(action=action)
    assert "TEST_SECRET" not in str(excinfo.value)


def test_restock_action_none_requires_zero_quantity():
    """回补动作为「无」时件数只能是缺省或 0；填正数、负数、布尔或非整数均拒绝。"""
    assert RmaRestockRecord(action="无").quantity == 0
    assert RmaRestockRecord(action="无", quantity=0).quantity == 0
    for bad in (1, 3, -1, True, "0", 0.0):
        with pytest.raises(RmaInputError):
            RmaRestockRecord(action="无", quantity=bad)


def test_restock_action_restock_requires_positive_integer_quantity():
    """回补动作为「回补」时件数必须是正整数。"""
    assert RmaRestockRecord(action="回补", quantity=1).quantity == 1
    for bad in (None, 0, -1, True, "2", 2.5):
        with pytest.raises(RmaInputError):
            RmaRestockRecord(action="回补", quantity=bad)
