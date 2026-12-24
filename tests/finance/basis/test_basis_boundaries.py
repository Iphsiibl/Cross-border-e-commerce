"""finance.basis 失败、边界与并发场景。

- 金额禁止由浮点构造（ADR-0002）
- 汇率缺来源/日期或非正数时不折算，不按 0 处理（FR-044 方向与 C-04/C-06）
- 公式项金额缺失标未知并列入待补，不把缺成本按 0 当完整利润（§9.3.6）
- 字段定义明确不计入时标未扣
- 净实收与 ERP 口径可直接使用已收款，Agent 口径须有标价和折扣
- 只读复算：同一输入连续与并发计算结果一致（Q-035）
"""

import threading
from decimal import Decimal

import pytest

from finance.basis import (
    DeductionStatus,
    AmountField,
    ExchangeRate,
    FieldDefinition,
    build_basis_report,
    render_report,
)

DEDUCTED = DeductionStatus.DEDUCTED
UNKNOWN = DeductionStatus.UNKNOWN
NOT_DEDUCTED = DeductionStatus.NOT_DEDUCTED


def test_float_amount_is_rejected():
    with pytest.raises(ValueError):
        AmountField("折扣", 50.5, "USD")


def test_string_and_int_amounts_are_normalized():
    field = AmountField("平台费", "120.5", "usd")
    assert field.value == Decimal("120.5")
    assert field.currency == "USD"
    # 裸整数按 ADR-0002 的原始分币整数解释（80 分 = 0.80），十进制文本已是主单位
    assert AmountField("履约费", 80, "USD").value == Decimal("0.80")
    assert AmountField("履约费", "80", "USD").value == Decimal("80")


def test_non_numeric_amount_text_is_rejected():
    with pytest.raises(ValueError):
        AmountField("折扣", "abc", "USD")


def test_duplicate_amount_names_are_rejected(
    first_batch_amounts, first_batch_definitions, sample_rate
):
    amounts = [*first_batch_amounts, AmountField("退款", Decimal("1"), "USD")]
    with pytest.raises(ValueError):
        build_basis_report(amounts, first_batch_definitions, sample_rate)


def test_duplicate_definitions_are_rejected(
    first_batch_amounts, first_batch_definitions, sample_rate
):
    definitions = [
        *first_batch_definitions,
        FieldDefinition("管理费", "重复定义"),
    ]
    with pytest.raises(ValueError):
        build_basis_report(first_batch_amounts, definitions, sample_rate)


@pytest.mark.parametrize("missing", ["source", "as_of"])
def test_rate_without_metadata_does_not_convert(
    first_batch_amounts, first_batch_definitions, sample_rate, missing
):
    rate = ExchangeRate(
        Decimal("7"),
        None if missing == "source" else "订单保存汇率",
        "2026-09-01" if missing == "source" else None,
    )
    report = build_basis_report(first_batch_amounts, first_batch_definitions, rate)
    agent = report.scopes[2]
    # 不折算、不给完整利润数字、不按 0 处理
    assert agent.value is None
    assert any("不按 0" in reason for reason in agent.reasons)
    assert any("汇率" in reason for reason in agent.reasons)
    cost = next(
        item for item in agent.deductions.items if item.field == "商品成本"
    )
    # 无法计值不得标「已扣」：标未知，note 保留原金额、币种与具体原因
    assert cost.status is UNKNOWN
    assert cost.status is not DEDUCTED
    assert cost.amount is None
    assert "1400.00 CNY" in cost.note
    assert "缺有效汇率" in cost.note
    assert "不按 0" in cost.note
    assert "待补" in cost.note
    # 待补清单仍列出该扣减项
    assert any("商品成本" in entry for entry in report.pending)
    assert "商品成本" in report.unknown_note
    # 净实收不依赖成本折算，仍可计算
    assert report.scopes[1].value == Decimal("850")


@pytest.mark.parametrize("bad_rate", [Decimal("0"), Decimal("-1")])
def test_non_positive_rate_is_invalid(
    first_batch_amounts, first_batch_definitions, bad_rate
):
    rate = ExchangeRate(bad_rate, "订单保存汇率", "2026-09-01")
    report = build_basis_report(first_batch_amounts, first_batch_definitions, rate)
    assert report.scopes[2].value is None
    assert any("不按 0" in reason for reason in report.scopes[2].reasons)


def test_missing_formula_item_marks_unknown_and_value_none(
    first_batch_amounts, first_batch_definitions, sample_rate
):
    amounts = [a for a in first_batch_amounts if a.name != "平台费"]
    report = build_basis_report(amounts, first_batch_definitions, sample_rate)
    agent = report.scopes[2]
    assert agent.value is None
    assert any("平台费" in reason and "不按 0" in reason for reason in agent.reasons)
    row = next(item for item in agent.deductions.items if item.field == "平台费")
    assert row.status is UNKNOWN
    assert "金额未提供" in row.note
    # ERP 口径同样依赖平台费
    assert report.scopes[3].value is None
    joined = "\n".join(report.pending)
    assert "平台费" in joined


def test_excluded_field_is_marked_not_deducted(
    first_batch_amounts, sample_rate
):
    definitions = [
        FieldDefinition("管理费", "公司管理费用，明确不计入订单直接成本", ("贡献利润",)),
        FieldDefinition("头程", "头程海运运费"),
    ]
    report = build_basis_report(first_batch_amounts, definitions, sample_rate)
    agent = report.scopes[2]
    row = next(item for item in agent.deductions.items if item.field == "管理费")
    assert row.status is NOT_DEDUCTED
    assert agent.value == Decimal("300")
    erp = report.scopes[3]
    erp_row = next(item for item in erp.deductions.items if item.field == "管理费")
    assert erp_row.status is NOT_DEDUCTED


@pytest.mark.parametrize("missing", [("折扣",), ("标价销售",), ("折扣", "标价销售")])
@pytest.mark.parametrize("explicit_null", [False, True])
def test_acc321_receipt_only_supports_net_and_erp(
    first_batch_amounts, first_batch_definitions, sample_rate, missing, explicit_null
):
    amounts = [a for a in first_batch_amounts if a.name not in missing]
    if explicit_null:
        amounts.extend(AmountField(name, None, "USD", "订单系统") for name in missing)
    amounts.append(AmountField("已收款", Decimal("950"), "USD", "支付网关"))
    report = build_basis_report(amounts, first_batch_definitions, sample_rate)
    _, net, agent, erp, _ = report.scopes
    assert net.value == Decimal("850")
    assert "支付网关" in net.evidence_sources
    assert all(item.field != "折扣" for item in net.deductions.items)
    assert erp.value == Decimal("530")
    assert agent.value is None
    assert "净销售" in agent.formula and "净实收" not in agent.formula
    assert "支付网关" not in agent.evidence_sources
    text = render_report(report)
    for name in missing:
        assert any(name in reason for reason in agent.reasons)
        assert f"说明：{name}" in text
    assert f"{agent.label} 300.00" not in text


def test_acc321_zero_discount_is_supplied(first_batch_amounts, sample_rate):
    amounts = [a for a in first_batch_amounts if a.name != "折扣"]
    amounts.extend([AmountField("折扣", "0", "USD", "订单系统"),
                    AmountField("已收款", "950", "USD", "支付网关")])
    _, net, agent, erp, _ = build_basis_report(amounts, rate=sample_rate).scopes
    assert (net.value, agent.value, erp.value) == (850, 350, 530)
    assert not agent.reasons


def test_settlement_value_when_provided(
    first_batch_amounts, first_batch_definitions, sample_rate
):
    amounts = [
        *first_batch_amounts,
        AmountField("结算金额", Decimal("880"), "USD", "平台结算"),
    ]
    report = build_basis_report(amounts, first_batch_definitions, sample_rate)
    settlement = report.scopes[4]
    assert settlement.value == Decimal("880")
    assert settlement.currency == "USD"
    assert settlement.evidence_sources == ("平台结算",)


def test_repeated_and_concurrent_builds_are_identical(
    first_batch_amounts, first_batch_definitions, sample_rate
):
    def build():
        return build_basis_report(
            first_batch_amounts, first_batch_definitions, sample_rate
        )

    sequential = [build() for _ in range(5)]

    results = [None] * 5
    barrier = threading.Barrier(5)

    def worker(index):
        barrier.wait()
        results[index] = build()

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(5)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    first = sequential[0]
    for report in sequential + results:
        assert report == first
        assert render_report(report) == render_report(first)
