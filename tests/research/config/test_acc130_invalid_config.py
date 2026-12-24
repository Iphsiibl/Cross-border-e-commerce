"""T-201 / FR-018 ACC-130 非法配置值在执行前被拒绝并指出具体配置项。

缓存 TTL 为 abc、目标利润率为 150、站点为 UK 三种情况均抛 ConfigError，
消息包含具体环境变量名与可读中文说明；不得静默使用默认值继续。
"""

from decimal import Decimal

import pytest

from research.config import ConfigError, load_config


def test_acc130_non_numeric_ttl_is_rejected_with_item_name():
    with pytest.raises(ConfigError) as excinfo:
        load_config({"RESEARCH_CACHE_TTL_HOURS": "abc"})
    error = excinfo.value
    assert error.item == "RESEARCH_CACHE_TTL_HOURS"
    message = str(error)
    assert "RESEARCH_CACHE_TTL_HOURS" in message
    assert "TTL" in message
    assert "abc" in message


def test_acc130_margin_150_is_rejected_out_of_range():
    with pytest.raises(ConfigError) as excinfo:
        load_config({"RESEARCH_TARGET_MARGIN": "150"})
    error = excinfo.value
    assert error.item == "RESEARCH_TARGET_MARGIN"
    message = str(error)
    assert "RESEARCH_TARGET_MARGIN" in message
    assert "利润率" in message
    assert "0" in message and "100" in message
    assert "150" in message


def test_acc130_site_uk_is_rejected_before_execution():
    with pytest.raises(ConfigError) as excinfo:
        load_config({"RESEARCH_SITE": "UK"})
    error = excinfo.value
    assert error.item == "RESEARCH_SITE"
    message = str(error)
    assert "RESEARCH_SITE" in message
    assert "UK" in message
    assert "US" in message
    assert "站点" in message


@pytest.mark.parametrize(
    "raw",
    ["-1", "100.01", "abc", "", "   ", "NaN", "Infinity", "-0.01"],
)
def test_invalid_margins_are_rejected_not_defaulted(raw):
    with pytest.raises(ConfigError) as excinfo:
        load_config({"RESEARCH_TARGET_MARGIN": raw})
    assert excinfo.value.item == "RESEARCH_TARGET_MARGIN"
    assert "利润率" in str(excinfo.value)


@pytest.mark.parametrize(
    "raw",
    ["0", "-1", "-0.5", "abc", "", "   ", "NaN", "Infinity", "6h", "六"],
)
def test_invalid_ttls_are_rejected_not_defaulted(raw):
    with pytest.raises(ConfigError) as excinfo:
        load_config({"RESEARCH_CACHE_TTL_HOURS": raw})
    assert excinfo.value.item == "RESEARCH_CACHE_TTL_HOURS"
    assert "TTL" in str(excinfo.value)


@pytest.mark.parametrize("site", ["UK", "DE", "JP", "CA", "uk", " de ", "XX", "", "   "])
def test_unsupported_or_invalid_sites_are_rejected(site):
    with pytest.raises(ConfigError) as excinfo:
        load_config({"RESEARCH_SITE": site})
    error = excinfo.value
    assert error.item == "RESEARCH_SITE"
    message = str(error)
    assert "RESEARCH_SITE" in message
    assert "US" in message
    assert "站点" in message


@pytest.mark.parametrize("currency", ["CNY", "EUR", "GBP", "JPY", "CAD", "cny", "", "  "])
def test_unsupported_or_invalid_currencies_are_rejected(currency):
    with pytest.raises(ConfigError) as excinfo:
        load_config({"RESEARCH_CURRENCY": currency})
    error = excinfo.value
    assert error.item == "RESEARCH_CURRENCY"
    message = str(error)
    assert "RESEARCH_CURRENCY" in message
    assert "USD" in message
    assert "币种" in message


def test_non_string_environment_values_are_rejected_with_item_name():
    with pytest.raises(ConfigError) as excinfo:
        load_config({"RESEARCH_SITE": None})
    assert excinfo.value.item == "RESEARCH_SITE"
    assert "RESEARCH_SITE" in str(excinfo.value)


def test_multiple_invalid_values_still_reject_before_returning_config():
    with pytest.raises(ConfigError) as excinfo:
        load_config(
            {
                "RESEARCH_SITE": "UK",
                "RESEARCH_TARGET_MARGIN": "150",
                "RESEARCH_CACHE_TTL_HOURS": "abc",
            }
        )
    assert excinfo.value.item in {
        "RESEARCH_SITE",
        "RESEARCH_TARGET_MARGIN",
        "RESEARCH_CACHE_TTL_HOURS",
    }


def test_valid_extremes_remain_accepted():
    low = load_config({"RESEARCH_TARGET_MARGIN": "0", "RESEARCH_CACHE_TTL_HOURS": "0.25"})
    assert low.target_profit_margin == Decimal("0")
    assert low.cache_ttl_hours == Decimal("0.25")
    high = load_config({"RESEARCH_TARGET_MARGIN": "100"})
    assert high.target_profit_margin == Decimal("100")
    assert high.meets_profit_target("100") is True
    assert high.meets_profit_target("99.99") is False
