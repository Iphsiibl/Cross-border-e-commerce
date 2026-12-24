"""T-401 / FR-057 流量漏斗指标（ACC-033、ACC-042、ACC-401）。

先于实现编写：运行 ``python -m pytest -q tests/ads/metrics`` 应先失败，
实现后全部通过。比率内部保存为小数比值（CTR=0.02 展示 2.00%），
金额与百分数展示沿用 T-101 的 ROUND_HALF_UP 两位口径（Q-031）。
"""

from decimal import Decimal

import pytest

from ads.metrics import InvalidMetricInput, compute_funnel

# ---------------------------------------------------------------------------
# ACC-033　10000/200/20/10000 分/80000 分 → CTR 2%、CPC 0.50、CVR 10%、
#          ACOS 12.5%、ROAS 8
# ---------------------------------------------------------------------------


def test_acc033_funnel_metrics_example():
    result = compute_funnel(
        impressions=10000,
        clicks=200,
        attributed_orders=20,
        spend_cents=10000,
        attributed_sales_cents=80000,
    )
    assert result.ctr == Decimal("0.02")
    assert result.cpc == Decimal("0.50")
    assert result.cvr == Decimal("0.1")
    assert result.acos == Decimal("0.125")
    assert result.roas == Decimal("8")
    assert result.null_flag is False
    assert result.display == {
        "ctr": "2.00%",
        "cpc": "0.50",
        "cvr": "10.00%",
        "acos": "12.50%",
        "roas": "8.00",
    }
    assert result.reciprocal_note is not None
    assert "互为倒数" in result.reciprocal_note


def test_display_rounds_half_up_two_places_via_t101_conventions():
    # CPC = 0.01 / 2 = 0.005 → 0.01
    cpc_mid = compute_funnel(
        impressions=100,
        clicks=2,
        attributed_orders=1,
        spend_cents=1,
        attributed_sales_cents=100,
    )
    assert cpc_mid.cpc == Decimal("0.005")
    assert cpc_mid.display["cpc"] == "0.01"

    # ACOS = 35295 / 100000 = 35.295% → 35.30%
    acos_mid = compute_funnel(
        impressions=1000,
        clicks=100,
        attributed_orders=10,
        spend_cents=35295,
        attributed_sales_cents=100000,
    )
    assert acos_mid.acos == Decimal("0.35295")
    assert acos_mid.display["acos"] == "35.30%"


# ---------------------------------------------------------------------------
# ACC-042　曝光 0、点击 0、归因销售 0 三组输入分别使 CTR、CVR 与 CPC、
#          ACOS 返回 null 且 null_flag=true，输出不出现 0% 或无穷大
# ---------------------------------------------------------------------------


def test_acc042_zero_impressions_returns_null_ctr():
    result = compute_funnel(
        impressions=0,
        clicks=200,
        attributed_orders=20,
        spend_cents=10000,
        attributed_sales_cents=80000,
    )
    assert result.ctr is None
    assert result.display["ctr"] is None
    assert result.null_flag is True
    assert result.cpc is not None
    assert "∞" not in str(result.display)
    assert "Infinity" not in str(result.display)


def test_acc042_zero_clicks_returns_null_cvr_and_cpc():
    result = compute_funnel(
        impressions=10000,
        clicks=0,
        attributed_orders=0,
        spend_cents=10000,
        attributed_sales_cents=80000,
    )
    assert result.cvr is None
    assert result.cpc is None
    assert result.display["cvr"] is None
    assert result.display["cpc"] is None
    assert result.null_flag is True
    assert result.cvr is not Decimal("0")
    assert result.cpc is not Decimal("0")
    assert "∞" not in str(result.display)
    assert "Infinity" not in str(result.display)


def test_acc042_zero_attributed_sales_returns_null_acos():
    result = compute_funnel(
        impressions=10000,
        clicks=200,
        attributed_orders=20,
        spend_cents=10000,
        attributed_sales_cents=0,
    )
    assert result.acos is None
    assert result.display["acos"] is None
    assert result.roas is None
    assert result.null_flag is True
    assert result.acos is not Decimal("0")
    assert "∞" not in str(result.display)
    assert "Infinity" not in str(result.display)


def test_acc042_all_zero_outputs_no_percent_or_infinity():
    result = compute_funnel(
        impressions=0,
        clicks=0,
        attributed_orders=0,
        spend_cents=0,
        attributed_sales_cents=0,
    )
    assert result.ctr is None
    assert result.cpc is None
    assert result.cvr is None
    assert result.acos is None
    assert result.roas is None
    assert result.null_flag is True
    assert all(value is None for value in result.display.values())
    assert "0%" not in str(result.display)
    assert "∞" not in str(result.display)
    assert "Infinity" not in str(result.display)


def test_null_flag_false_when_all_metrics_computable():
    result = compute_funnel(1000, 100, 10, 10000, 50000)
    assert result.null_flag is False


# ---------------------------------------------------------------------------
# ACC-401　ROAS × ACOS = 1；归因销售为 0 时 ROAS 为 null 且不出现互为倒数；
#          归因销售为负时不计算 ROAS 并说明输入非法
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("spend_cents", "sales_cents"),
    [(100, 800), (10000, 80000)],
)
def test_acc401_roas_times_acos_equals_one_when_both_amounts_positive(
    spend_cents, sales_cents
):
    result = compute_funnel(
        impressions=10000,
        clicks=200,
        attributed_orders=20,
        spend_cents=spend_cents,
        attributed_sales_cents=sales_cents,
    )
    assert result.roas is not None
    assert result.acos is not None
    assert result.roas * result.acos == Decimal("1")
    assert result.reciprocal_note is not None
    assert "互为倒数" in result.reciprocal_note


def test_acc401_zero_sales_roas_null_and_no_reciprocal_wording():
    result = compute_funnel(
        impressions=10000,
        clicks=200,
        attributed_orders=20,
        spend_cents=10000,
        attributed_sales_cents=0,
    )
    assert result.roas is None
    assert result.acos is None
    assert result.reciprocal_note is None
    assert "互为倒数" not in repr(result)
    assert "互为倒数" not in str(result.display)


def test_acc401_negative_sales_rejected_with_invalid_input_explanation():
    with pytest.raises(InvalidMetricInput) as excinfo:
        compute_funnel(
            impressions=10000,
            clicks=200,
            attributed_orders=20,
            spend_cents=10000,
            attributed_sales_cents=-1,
        )
    message = str(excinfo.value)
    assert "输入非法" in message
    assert "归因销售" in message


def test_zero_spend_is_not_reciprocal_and_roas_is_null():
    result = compute_funnel(
        impressions=10000,
        clicks=200,
        attributed_orders=20,
        spend_cents=0,
        attributed_sales_cents=80000,
    )
    assert result.roas is None
    assert result.acos == Decimal("0")
    assert result.display["acos"] == "0.00%"
    assert result.reciprocal_note is None
    assert result.null_flag is True


# ---------------------------------------------------------------------------
# 输入校验：任一输入为负数时拒绝计算并说明；非法类型不按 0 处理
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "field",
    ["impressions", "clicks", "attributed_orders", "spend_cents", "attributed_sales_cents"],
)
def test_negative_input_rejected_with_field_name(field):
    labels = {
        "impressions": "曝光",
        "clicks": "点击",
        "attributed_orders": "归因订单",
        "spend_cents": "花费",
        "attributed_sales_cents": "归因销售",
    }
    kwargs = {
        "impressions": 10000,
        "clicks": 200,
        "attributed_orders": 20,
        "spend_cents": 10000,
        "attributed_sales_cents": 80000,
    }
    kwargs[field] = -1
    with pytest.raises(InvalidMetricInput) as excinfo:
        compute_funnel(**kwargs)
    message = str(excinfo.value)
    assert "输入非法" in message
    assert labels[field] in message


@pytest.mark.parametrize(
    ("field", "bad_value"),
    [
        ("impressions", True),
        ("clicks", 1.5),
        ("attributed_orders", "20"),
        ("spend_cents", 1.5),
        ("spend_cents", True),
        ("attributed_sales_cents", "80000"),
    ],
)
def test_invalid_input_types_rejected(field, bad_value):
    kwargs = {
        "impressions": 10000,
        "clicks": 200,
        "attributed_orders": 20,
        "spend_cents": 10000,
        "attributed_sales_cents": 80000,
    }
    kwargs[field] = bad_value
    with pytest.raises(InvalidMetricInput) as excinfo:
        compute_funnel(**kwargs)
    assert "输入非法" in str(excinfo.value)
