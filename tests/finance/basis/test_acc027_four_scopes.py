"""ACC-027：首批样例输出订单额、净实收、贡献利润、结算四类口径的定义、证据来源与扣费范围表。

验收原文（specs/assets/FR-042.yaml）：
输入首批样例（标价 1000 USD、折扣 50、退款 100、商品成本 1400 CNY、汇率 7、
平台费 120、履约费 80、广告费 150）及字段定义，输出四类口径的定义与证据来源；
贡献利润的扣费范围表标注折扣、退款、商品成本、平台费、履约费、广告费为已扣，
管理费与头程为未知。
"""

from decimal import Decimal

from finance.basis import (
    FAMILY_AGENT,
    FAMILY_ERP,
    DeductionStatus,
    build_basis_report,
    render_report,
)

DEDUCTED = DeductionStatus.DEDUCTED
NOT_DEDUCTED = DeductionStatus.NOT_DEDUCTED
UNKNOWN = DeductionStatus.UNKNOWN


def _build(first_batch_amounts, first_batch_definitions, sample_rate):
    return build_basis_report(first_batch_amounts, first_batch_definitions, sample_rate)


def test_outputs_four_scopes_in_order_with_definitions(
    first_batch_amounts, first_batch_definitions, sample_rate
):
    report = _build(first_batch_amounts, first_batch_definitions, sample_rate)
    assert [(s.scope, s.variant) for s in report.scopes] == [
        ("订单额", None),
        ("净实收", None),
        ("贡献利润", FAMILY_AGENT),
        ("贡献利润", FAMILY_ERP),
        ("结算", None),
    ]
    order_amount = report.scopes[0]
    assert "商品交易规模" in order_amount.definition
    assert "净实收" in order_amount.definition
    assert "银行到账" in order_amount.definition


def test_order_amount_value_and_evidence(
    first_batch_amounts, first_batch_definitions, sample_rate
):
    report = _build(first_batch_amounts, first_batch_definitions, sample_rate)
    order_amount = report.scopes[0]
    assert order_amount.value == Decimal("1000")
    assert order_amount.currency == "USD"
    assert order_amount.evidence_sources == ("订单系统",)


def test_net_received_definition_value_and_evidence(
    first_batch_amounts, first_batch_definitions, sample_rate
):
    report = _build(first_batch_amounts, first_batch_definitions, sample_rate)
    net = report.scopes[1]
    assert "收款" in net.definition
    assert "退款" in net.definition
    # 收款未提供时按标价销售 − 折扣推算：1000 − 50 − 100 = 850
    assert net.value == Decimal("850")
    assert net.currency == "USD"
    assert net.evidence_sources == ("订单系统",)
    # 净实收扣费范围表：折扣与退款已扣
    statuses = {item.field: item.status for item in net.deductions.items}
    assert statuses == {"折扣": DEDUCTED, "退款": DEDUCTED}


def test_agent_contribution_value_and_deduction_table(
    first_batch_amounts, first_batch_definitions, sample_rate
):
    report = _build(first_batch_amounts, first_batch_definitions, sample_rate)
    agent = report.scopes[2]
    # 850 − 200（1400 CNY ÷ 7）− 120 − 80 − 150 = 300
    assert agent.value == Decimal("300")
    assert agent.currency == "USD"
    table = agent.deductions
    assert table is not None
    statuses = {item.field: item.status for item in table.items}
    assert statuses == {
        "折扣": DEDUCTED,
        "退款": DEDUCTED,
        "商品成本": DEDUCTED,
        "平台费": DEDUCTED,
        "履约费": DEDUCTED,
        "广告费": DEDUCTED,
        "管理费": UNKNOWN,
        "头程": UNKNOWN,
    }
    cost = next(item for item in table.items if item.field == "商品成本")
    assert cost.amount == Decimal("200")
    assert cost.currency == "USD"
    assert "1400.00 CNY" in cost.note
    assert "订单保存汇率" in cost.note
    assert "2026-09-01" in cost.note
    assert table.unknown_fields == ("管理费", "头程")
    assert report.unknown_note == "未知项未计入：管理费、头程"


def test_agent_contribution_evidence_sources(
    first_batch_amounts, first_batch_definitions, sample_rate
):
    report = _build(first_batch_amounts, first_batch_definitions, sample_rate)
    agent = report.scopes[2]
    assert set(agent.evidence_sources) == {
        "订单系统",
        "ERP",
        "平台结算",
        "履约系统",
        "广告系统",
        "订单保存汇率",
    }
    # 证据来源不得重复：字段来源与汇率来源同名时也只出现一次
    assert len(agent.evidence_sources) == len(set(agent.evidence_sources))


def test_erp_contribution_keeps_separate_definition_and_table(
    first_batch_amounts, first_batch_definitions, sample_rate
):
    report = _build(first_batch_amounts, first_batch_definitions, sample_rate)
    agent = report.scopes[2]
    erp = report.scopes[3]
    # 名称相似不足以互推：两套口径各自定义、各自扣费范围表
    assert agent.definition != erp.definition
    assert agent.formula != erp.formula
    assert erp.deductions is not None and agent.deductions is not None
    assert erp.deductions.title != agent.deductions.title
    # Q-036 假设：已收款 950 − 退款 100 − 平台费 120 − 成本 200 = 530
    assert erp.value == Decimal("530")
    statuses = {item.field: item.status for item in erp.deductions.items}
    assert statuses["退款"] == DEDUCTED
    assert statuses["平台费"] == DEDUCTED
    assert statuses["商品成本"] == DEDUCTED
    assert statuses["履约费"] == NOT_DEDUCTED
    assert statuses["广告费"] == NOT_DEDUCTED
    assert statuses["管理费"] == NOT_DEDUCTED
    assert statuses["头程"] == NOT_DEDUCTED


def test_settlement_scope_reports_pending_when_absent(
    first_batch_amounts, first_batch_definitions, sample_rate
):
    report = _build(first_batch_amounts, first_batch_definitions, sample_rate)
    settlement = report.scopes[4]
    assert "平台应付" in settlement.definition or "实付" in settlement.definition
    assert settlement.value is None
    assert settlement.evidence_sources == ()
    assert any("待补" in reason for reason in settlement.reasons)
    joined = "\n".join(report.pending)
    assert "结算" in joined


def test_rendered_report_carries_prefixed_values_and_tables(
    first_batch_amounts, first_batch_definitions, sample_rate
):
    report = _build(first_batch_amounts, first_batch_definitions, sample_rate)
    text = render_report(report)
    assert "订单额 1000.00 USD" in text
    assert "净实收 850.00 USD" in text
    assert "贡献利润（Agent 口径） 300.00 USD" in text
    assert "贡献利润（ERP 口径） 530.00 USD" in text
    assert "未知项未计入：管理费、头程" in text
    assert "扣费范围表（贡献利润·Agent 口径）" in text
    assert "扣费范围表（贡献利润·ERP 口径）" in text
