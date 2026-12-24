"""T-201 / FR-018 ACC-129 默认站点、币种、目标利润率与缓存 TTL 的生效值。

先于实现编写：运行 ``python -m pytest -q tests/research/config`` 应先失败，
实现后全部通过。依据 specs/assets/FR-018.yaml、Q-008、Q-018、Q-020：
首版默认站点 US、币种 USD、目标利润率 25%、缓存 TTL 6 小时；普通参数显示
生效值；目标利润率可配置并作为 FR-003 的提前终止阈值。
"""

from dataclasses import FrozenInstanceError
from decimal import Decimal

import pytest

from research.config import (
    DEFAULT_CACHE_TTL_HOURS,
    DEFAULT_CURRENCY,
    DEFAULT_SITE,
    DEFAULT_TARGET_MARGIN_PERCENT,
    ConfigError,
    load_config,
)


def test_acc129_defaults_when_site_and_margin_unset():
    config = load_config({})
    assert config.site == "US"
    assert config.currency == "USD"
    assert config.target_profit_margin == Decimal("25")
    assert config.cache_ttl_hours == Decimal("6")
    assert DEFAULT_SITE == "US"
    assert DEFAULT_CURRENCY == "USD"
    assert DEFAULT_TARGET_MARGIN_PERCENT == Decimal("25")
    assert DEFAULT_CACHE_TTL_HOURS == Decimal("6")

    display = config.display_values()
    assert display["站点"] == "US"
    assert display["币种"] == "USD"
    assert display["目标利润率"] == "25%"
    assert display["缓存 TTL"] == "6 小时"

    rendered = config.render()
    assert "站点：US" in rendered
    assert "币种：USD" in rendered
    assert "目标利润率：25%" in rendered
    assert "缓存 TTL：6 小时" in rendered


def test_load_config_reads_process_environment_by_default(monkeypatch):
    monkeypatch.setenv("RESEARCH_TARGET_MARGIN", "30")
    config = load_config()
    assert config.target_profit_margin == Decimal("30")
    assert config.display_values()["目标利润率"] == "30%"


def test_acc129_margin_30_changes_effective_value_and_fr003_threshold():
    config = load_config({"RESEARCH_TARGET_MARGIN": "30"})
    assert config.target_profit_margin == Decimal("30")
    assert config.display_values()["目标利润率"] == "30%"
    # FR-003：利润率低于目标利润率即提前终止，阈值按 30% 比较（含边界）。
    assert config.meets_profit_target("29.99") is False
    assert config.meets_profit_target("29.999999") is False
    assert config.meets_profit_target("30") is True
    assert config.meets_profit_target("30.00") is True
    assert config.meets_profit_target(Decimal("35.29")) is True
    assert config.meets_profit_target(35) is True


def test_default_margin_25_is_used_as_termination_threshold():
    config = load_config({})
    assert config.meets_profit_target("24.99") is False
    assert config.meets_profit_target("25") is True
    assert config.meets_profit_target("25.000001") is True
    assert config.meets_profit_target("-5") is False


@pytest.mark.parametrize(
    ("raw", "shown"),
    [
        ("0", "0%"),
        ("100", "100%"),
        ("25.5", "25.5%"),
        (" 30 ", "30%"),
        ("0.5", "0.5%"),
        ("30.00", "30%"),
    ],
)
def test_margin_boundaries_and_plain_display(raw, shown):
    config = load_config({"RESEARCH_TARGET_MARGIN": raw})
    assert config.display_values()["目标利润率"] == shown


@pytest.mark.parametrize(
    ("raw", "hours", "shown"),
    [
        ("6", Decimal("6"), "6 小时"),
        ("6.0", Decimal("6.0"), "6 小时"),
        ("0.5", Decimal("0.5"), "0.5 小时"),
        ("12", Decimal("12"), "12 小时"),
        (" 8 ", Decimal("8"), "8 小时"),
    ],
)
def test_cache_ttl_configurable_with_readable_display(raw, hours, shown):
    config = load_config({"RESEARCH_CACHE_TTL_HOURS": raw})
    assert config.cache_ttl_hours == hours
    assert config.display_values()["缓存 TTL"] == shown


def test_site_and_currency_are_normalized_to_upper_case():
    config = load_config({"RESEARCH_SITE": " us ", "RESEARCH_CURRENCY": "usd"})
    assert config.site == "US"
    assert config.currency == "USD"
    assert config.display_values()["站点"] == "US"
    assert config.display_values()["币种"] == "USD"


def test_meets_profit_target_rejects_invalid_actual_margin():
    config = load_config({})
    for bad in ("abc", "", float("25"), True, Decimal("NaN"), Decimal("Infinity"), None):
        with pytest.raises(ConfigError):
            config.meets_profit_target(bad)


def test_config_and_display_values_are_read_only():
    config = load_config({})
    with pytest.raises(FrozenInstanceError):
        config.site = "UK"
    display = config.display_values()
    with pytest.raises(TypeError):
        display["站点"] = "UK"
    first = config.render()
    second = config.render()
    assert first == second
