"""FR-044 历史汇率复算：ACC-029、ACC-040、ACC-306、ACC-307、ACC-308。

- CNY 成本按订单保存汇率折算为 USD，输出方向、日期、来源；
- 缺来源、缺日期、汇率无效、币种不明时停止，不使用今天汇率、不默认按 1；
- 原生 USD 成本无需汇率；未来汇率配置不改变历史订单；
- 汇率变化时标注成本与贡献利润的汇率变动影响。
"""

from decimal import Decimal

import pytest

from finance.basis import AmountField, ExchangeRate
from finance.bridge import calculate_profit_bridge, convert_cost, render_bridge_report


def _cost_field(amount="1400", currency="CNY"):
    return AmountField("商品成本", amount, currency, "ERP")


# ---------------------------------------------------------------------------
# ACC-029　1400 CNY ÷ 7 = 200 USD，返回方向、日期、来源；缺来源/日期即停
# ---------------------------------------------------------------------------


def test_acc029_converts_cny_cost_with_saved_rate(sample_rate):
    conversion = convert_cost(_cost_field(), sample_rate)
    assert conversion.ok is True
    assert conversion.usd_cost == Decimal("200")
    assert conversion.usd_cost_display == "200.00"
    assert conversion.currency == "USD"
    assert conversion.native_usd is False
    assert conversion.original_amount == Decimal("1400")
    assert conversion.original_currency == "CNY"
    assert conversion.metadata is not None
    assert conversion.metadata.rate == Decimal("7")
    assert conversion.metadata.direction == "1 USD = rate CNY"
    assert conversion.metadata.date == "2026-09-01"
    assert conversion.metadata.source == "订单保存汇率"
    data = conversion.to_dict()
    assert data["usd_cost"] == "200.00"
    assert data["metadata"] == {
        "rate": "7",
        "direction": "1 USD = rate CNY",
        "date": "2026-09-01",
        "source": "订单保存汇率",
    }


@pytest.mark.parametrize(
    ("source", "day", "missing_reason", "required"),
    [
        (None, "2026-09-01", "汇率来源缺失", "汇率来源"),
        ("订单保存汇率", None, "汇率日期缺失", "汇率日期"),
    ],
)
def test_acc029_missing_rate_evidence_stops_without_usd_cost(
    source, day, missing_reason, required
):
    rate = ExchangeRate("7", source, day)
    conversion = convert_cost(_cost_field(), rate)
    assert conversion.ok is False
    assert conversion.usd_cost is None
    assert conversion.usd_cost_display is None
    assert conversion.currency is None
    assert conversion.metadata is None
    assert any(missing_reason in reason for reason in conversion.stop_reasons)
    assert required in conversion.required_items


# ---------------------------------------------------------------------------
# ACC-040　缺来源/日期不读今日汇率不按 1 换算；汇率 1 且无来源同样停止
# ---------------------------------------------------------------------------


def test_acc040_missing_source_ignores_today_rate_config():
    today = ExchangeRate("7.1", "今日汇率配置", "2026-12-24")
    rate = ExchangeRate("7", None, "2026-09-01")
    conversion = convert_cost(_cost_field(), rate, today_rate_config=today)
    assert conversion.ok is False
    assert conversion.usd_cost is None
    assert any("汇率来源缺失" in reason for reason in conversion.stop_reasons)
    assert "汇率来源" in conversion.required_items
    # 不读取今日汇率配置：既不给 1400 ÷ 7.1，也不给 1400 ÷ 7
    assert conversion.usd_cost is None


def test_acc040_missing_date_ignores_today_rate_config():
    today = ExchangeRate("7.1", "今日汇率配置", "2026-12-24")
    rate = ExchangeRate("7", "订单保存汇率", None)
    conversion = convert_cost(_cost_field(), rate, today_rate_config=today)
    assert conversion.ok is False
    assert conversion.usd_cost is None
    assert any("汇率日期缺失" in reason for reason in conversion.stop_reasons)
    assert "汇率日期" in conversion.required_items


def test_acc040_unit_rate_without_source_still_stops():
    rate = ExchangeRate("1", None, "2026-09-01")
    conversion = convert_cost(_cost_field(), rate)
    assert conversion.ok is False
    assert conversion.usd_cost is None
    assert any("汇率来源缺失" in reason for reason in conversion.stop_reasons)


def test_acc040_no_rate_at_all_does_not_use_today_or_one():
    today = ExchangeRate("7.1", "今日汇率配置", "2026-12-24")
    conversion = convert_cost(_cost_field(), None, today_rate_config=today)
    assert conversion.ok is False
    assert conversion.usd_cost is None
    assert any("历史汇率" in reason for reason in conversion.stop_reasons)
    assert "订单历史汇率" in conversion.required_items


# ---------------------------------------------------------------------------
# ACC-306　USD 成本无需汇率；币种缺失停止并提示币种不明
# ---------------------------------------------------------------------------


def test_acc306_usd_cost_needs_no_rate_and_matches_acc028(usd_amounts):
    conversion = convert_cost(_cost_field("200", "USD"), None)
    assert conversion.ok is True
    assert conversion.native_usd is True
    assert conversion.usd_cost == Decimal("200")
    assert conversion.usd_cost_display == "200.00"
    assert conversion.metadata is None
    assert not conversion.stop_reasons

    result = calculate_profit_bridge(usd_amounts, as_of="2026-09-01")
    assert result.net_sales == Decimal("850")
    assert result.contribution_profit == Decimal("300")
    assert result.contribution_rate == "35.29%"


def test_acc306_missing_cost_currency_stops_with_currency_unknown():
    conversion = convert_cost(_cost_field("1400", None), None)
    assert conversion.ok is False
    assert conversion.usd_cost is None
    assert any("币种不明" in reason for reason in conversion.stop_reasons)
    assert "成本币种" in conversion.required_items


def test_acc306_bridge_stops_when_cost_currency_missing(usd_amounts):
    amounts = [
        AmountField("商品成本", "1400", None, "ERP") if field.name == "商品成本" else field
        for field in usd_amounts
    ]
    result = calculate_profit_bridge(amounts, as_of="2026-09-01")
    assert result.status == "stopped"
    assert result.cost_conversion.usd_cost is None
    assert any("币种不明" in reason for reason in result.stop_reasons)
    assert "成本币种" in result.required_items
    assert result.contribution_profit is None
    assert result.contribution_rate is None
    assert "不认定" in result.confidence
    assert "None" not in render_bridge_report(result)


def test_unknown_cost_currency_stops_without_conversion():
    conversion = convert_cost(_cost_field("1400", "EUR"), None)
    assert conversion.ok is False
    assert conversion.usd_cost is None
    assert any("EUR" in reason and "不支持" in reason for reason in conversion.stop_reasons)


# ---------------------------------------------------------------------------
# ACC-307　汇率改为 6.5：USD 成本 215.38、贡献利润 284.62、差额 15.38 标注影响
# ---------------------------------------------------------------------------


def test_acc307_rate_change_updates_cost_profit_and_marks_impact(
    cny_amounts, sample_rate
):
    rate_650 = ExchangeRate("6.5", "订单保存汇率", "2026-09-01")
    result = calculate_profit_bridge(cny_amounts, rate_650, baseline_rate="7", as_of="2026-09-01")
    conversion = result.cost_conversion
    assert conversion.usd_cost_display == "215.38"
    assert Decimal("215.38") < conversion.usd_cost < Decimal("215.39")
    assert result.contribution_profit_display == "284.62"
    assert Decimal("284.61") < result.contribution_profit < Decimal("284.62")
    assert result.net_sales == Decimal("850")
    impact = result.rate_impact
    assert impact is not None
    assert impact.label == "汇率变动影响"
    assert impact.baseline_rate == Decimal("7")
    assert impact.current_rate == Decimal("6.5")
    assert impact.baseline_usd_cost_display == "200.00"
    assert impact.current_usd_cost_display == "215.38"
    assert impact.cost_difference_display == "15.38"
    assert impact.profit_difference_display == "15.38"
    data = result.to_dict()
    assert data["cost_conversion"]["usd_cost"] == "215.38"
    assert data["contribution_profit"] == "284.62"
    assert data["rate_impact"]["label"] == "汇率变动影响"
    assert data["rate_impact"]["cost_difference"] == "15.38"
    assert data["rate_impact"]["profit_difference"] == "15.38"
    text = render_bridge_report(result)
    assert "汇率变动影响" in text
    assert "15.38" in text
    assert "215.38" in text
    assert "284.62" in text


def test_without_baseline_rate_no_rate_impact(cny_amounts):
    rate_650 = ExchangeRate("6.5", "订单保存汇率", "2026-09-01")
    result = calculate_profit_bridge(cny_amounts, rate_650, as_of="2026-09-01")
    assert result.rate_impact is None
    assert result.to_dict()["rate_impact"] is None


@pytest.mark.parametrize("bad", ["0", "-1"])
def test_invalid_baseline_rate_is_rejected(cny_amounts, sample_rate, bad):
    with pytest.raises(ValueError):
        calculate_profit_bridge(cny_amounts, sample_rate, baseline_rate=bad, as_of="2026-09-01")


# ---------------------------------------------------------------------------
# ACC-308　未来汇率配置改变不改变历史订单；汇率 0 与 -1 均停止
# ---------------------------------------------------------------------------


def test_acc308_future_rate_change_keeps_saved_rate_result(cny_amounts, sample_rate):
    first = calculate_profit_bridge(
        cny_amounts,
        sample_rate,
        future_rate_config=ExchangeRate("7.2", "未来汇率配置", "2026-12-31"),
        as_of="2026-09-01",
    )
    second = calculate_profit_bridge(
        cny_amounts,
        sample_rate,
        future_rate_config=ExchangeRate("6.5", "未来汇率配置", "2027-01-01"),
        as_of="2026-09-01",
    )
    for result in (first, second):
        assert result.cost_conversion.usd_cost == Decimal("200")
        assert result.cost_conversion.usd_cost_display == "200.00"
    assert first.to_dict() == second.to_dict()


@pytest.mark.parametrize("bad_rate", ["0", "-1"])
def test_acc308_zero_or_negative_rate_stops(bad_rate):
    rate = ExchangeRate(bad_rate, "订单保存汇率", "2026-09-01")
    conversion = convert_cost(_cost_field(), rate)
    assert conversion.ok is False
    assert conversion.usd_cost is None
    assert conversion.metadata is None
    assert any("汇率无效" in reason for reason in conversion.stop_reasons)
    assert any("汇率" in item for item in conversion.required_items)


@pytest.mark.parametrize("bad_rate", ["0", "-1"])
def test_acc308_zero_or_negative_rate_stops_bridge(cny_amounts, bad_rate):
    rate = ExchangeRate(bad_rate, "订单保存汇率", "2026-09-01")
    result = calculate_profit_bridge(cny_amounts, rate, as_of="2026-09-01")
    assert result.status == "stopped"
    assert result.cost_conversion.usd_cost is None
    assert result.contribution_profit is None
    assert result.contribution_rate is None
    assert any("汇率无效" in reason for reason in result.stop_reasons)
    assert "None" not in render_bridge_report(result)


def test_invalid_rate_date_stops():
    rate = ExchangeRate("7", "订单保存汇率", "2026-02-30")
    conversion = convert_cost(_cost_field(), rate)
    assert conversion.ok is False
    assert conversion.usd_cost is None
    assert any("汇率日期无效" in reason for reason in conversion.stop_reasons)


def test_non_usd_order_amount_stops_instead_of_silent_misuse():
    amounts = [
        AmountField("标价销售", "1000", "CNY", "订单系统"),
        AmountField("折扣", "50", "USD", "订单系统"),
        AmountField("退款", "100", "USD", "订单系统"),
        AmountField("商品成本", "200", "USD", "ERP"),
        AmountField("平台费", "120", "USD", "平台结算"),
        AmountField("履约费", "80", "USD", "履约系统"),
        AmountField("广告费", "150", "USD", "广告系统"),
    ]
    result = calculate_profit_bridge(amounts, as_of="2026-09-01")
    assert result.status == "stopped"
    assert result.net_sales is None
    assert result.contribution_profit is None
    assert any("USD" in reason for reason in result.stop_reasons)
    assert "USD 订单金额" in result.required_items
