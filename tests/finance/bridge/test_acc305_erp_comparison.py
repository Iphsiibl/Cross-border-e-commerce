"""ACC-305：Agent 贡献利润与 ERP 口径并排对照，差额仅在该假设下成立。

验收原文（specs/assets/FR-043.yaml）：
输入 ERP 对照样例的假设值，输出 Agent 贡献利润 300 与 ERP 口径 530 并排，
差额 230 标注等于履约 80 加广告 150 且注明仅在该假设下成立。
"""

from decimal import Decimal

import pytest

from finance.basis import AmountField
from finance.bridge import calculate_profit_bridge, render_bridge_report


def test_acc305_erp_sample_side_by_side(erp_amounts):
    result = calculate_profit_bridge(erp_amounts, as_of="2026-09-01")
    assert result.status == "computed"
    assert result.net_sales == Decimal("850")
    assert result.contribution_profit == Decimal("300")
    assert result.contribution_rate == "35.29%"
    erp = result.erp_comparison
    assert erp is not None
    assert erp.agent_contribution_profit == Decimal("300")
    assert erp.agent_contribution_profit_display == "300.00"
    assert erp.erp_contribution_profit == Decimal("530")
    assert erp.erp_contribution_profit_display == "530.00"
    assert erp.difference == Decimal("230")
    assert erp.difference_display == "230.00"
    assert erp.comparable is True
    assert [component.name for component in erp.components] == ["履约费", "广告费"]
    assert [component.display for component in erp.components] == ["80.00", "150.00"]
    assert sum(component.amount for component in erp.components) == erp.difference
    assert "仅在该假设下成立" in erp.assumption_note
    assert "230.00" in erp.assumption_note
    assert "履约费" in erp.assumption_note
    assert "广告费" in erp.assumption_note


def test_acc305_works_with_cny_cost_and_saved_rate(cny_amounts, sample_rate):
    amounts = [*cny_amounts, AmountField("已收款", "950", "USD", "支付网关")]
    result = calculate_profit_bridge(amounts, sample_rate, as_of="2026-09-01")
    erp = result.erp_comparison
    assert erp is not None
    assert result.contribution_profit == Decimal("300")
    assert erp.erp_contribution_profit == Decimal("530")
    assert erp.difference == Decimal("230")


def test_acc305_json_and_text_report(erp_amounts):
    result = calculate_profit_bridge(erp_amounts, as_of="2026-09-01")
    data = result.to_dict()
    erp = data["erp_comparison"]
    assert erp["agent_contribution_profit"] == "300.00"
    assert erp["erp_contribution_profit"] == "530.00"
    assert erp["difference"] == "230.00"
    assert erp["components"] == [
        {"name": "履约费", "amount": "80.00"},
        {"name": "广告费", "amount": "150.00"},
    ]
    assert "仅在该假设下成立" in erp["assumption_note"]
    text = render_bridge_report(result)
    for expected in ("300.00", "530.00", "230.00", "履约费", "广告费", "仅在该假设下成立"):
        assert expected in text
    assert "None" not in text


def test_without_received_amount_has_no_erp_comparison(usd_amounts):
    result = calculate_profit_bridge(usd_amounts, as_of="2026-09-01")
    assert result.erp_comparison is None
    assert result.to_dict()["erp_comparison"] is None
    assert "未输出对照" in render_bridge_report(result)


@pytest.mark.parametrize("received", ["900", "1000"])
def test_received_differs_from_discounted_price_marks_not_comparable(usd_amounts, received):
    amounts = [
        *usd_amounts,
        AmountField("已收款", received, "USD", "支付网关"),
    ]
    result = calculate_profit_bridge(amounts, as_of="2026-09-01")
    erp = result.erp_comparison
    assert erp is not None
    # 已收款变化不影响 Agent 口径（Q-046）
    assert result.contribution_profit == Decimal("300")
    assert erp.erp_contribution_profit == Decimal(received) - Decimal("420")
    assert erp.comparable is False
    assert "不可仅归因" in erp.assumption_note
    assert "待核对" in erp.assumption_note
    assert "仅在该假设下成立" not in erp.assumption_note
    assert erp.difference != sum(component.amount for component in erp.components)
