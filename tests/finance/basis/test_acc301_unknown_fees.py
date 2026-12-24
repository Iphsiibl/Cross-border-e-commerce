"""ACC-301：扣费范围表中未提供定义的「其他费用」标为未知而非 0，
贡献利润数值不受其影响，但输出附带「未知项未计入」说明。
"""

from decimal import Decimal

from finance.basis import (
    DeductionStatus,
    AmountField,
    build_basis_report,
    render_report,
)

UNKNOWN = DeductionStatus.UNKNOWN
DEDUCTED = DeductionStatus.DEDUCTED


def test_unknown_other_fee_is_unknown_and_not_deducted(
    first_batch_amounts, first_batch_definitions, sample_rate
):
    baseline = build_basis_report(first_batch_amounts, first_batch_definitions, sample_rate)
    with_other = build_basis_report(
        [
            *first_batch_amounts,
            AmountField("其他费用", Decimal("30"), "USD", "平台结算"),
        ],
        first_batch_definitions,
        sample_rate,
    )
    agent_baseline = baseline.scopes[2]
    agent_with = with_other.scopes[2]

    # 贡献利润数值不受未知项影响
    assert agent_baseline.value == Decimal("300")
    assert agent_with.value == Decimal("300")

    # 标为未知而非 0，金额如实展示但不计入
    table = agent_with.deductions
    assert table is not None
    row = next(item for item in table.items if item.field == "其他费用")
    assert row.status is UNKNOWN
    assert row.status is not DEDUCTED
    assert row.amount == Decimal("30")
    assert row.currency == "USD"
    note = row.note
    assert note is not None
    assert "未计入" in note
    # 不补零：金额如实保留原值，说明写明未计入且不按 0 处理
    assert "不按 0" in note
    assert "按 0 处理" not in note.replace("不按 0 处理", "")

    # 已扣清单不包含其他费用
    deducted = {
        item.field
        for item in table.items
        if item.status is DEDUCTED
    }
    assert "其他费用" not in deducted

    # 输出附带「未知项未计入」说明
    assert with_other.unknown_note is not None
    assert "未知项未计入" in with_other.unknown_note
    assert "其他费用" in with_other.unknown_note


def test_unknown_fee_does_not_affect_either_contribution_variant(
    first_batch_amounts, first_batch_definitions, sample_rate
):
    baseline = build_basis_report(first_batch_amounts, first_batch_definitions, sample_rate)
    with_other = build_basis_report(
        [
            *first_batch_amounts,
            AmountField("其他费用", Decimal("30"), "USD", "平台结算"),
        ],
        first_batch_definitions,
        sample_rate,
    )
    assert with_other.scopes[3].value == baseline.scopes[3].value == Decimal("530")
    assert with_other.scopes[1].value == baseline.scopes[1].value == Decimal("850")


def test_unknown_fee_appears_in_rendered_table_and_note(
    first_batch_amounts, first_batch_definitions, sample_rate
):
    report = build_basis_report(
        [
            *first_batch_amounts,
            AmountField("其他费用", Decimal("30"), "USD", "平台结算"),
        ],
        first_batch_definitions,
        sample_rate,
    )
    text = render_report(report)
    assert "其他费用 30.00 USD 未知" in text
    assert "未知项未计入：其他费用" in text
    # 待补清单必须含本项，不能只靠基线已有的待补项满足
    assert any("其他费用" in entry for entry in report.pending)
