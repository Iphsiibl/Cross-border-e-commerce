"""T-201 / FR-018 模型供应商、爬虫参数与请求站点校验。

依据 FR-018：支持 OpenAI 兼容 API 与 Anthropic API；爬虫延迟、重试次数、
超时为可配置项，首版不在线采集，仅校验取值；首版仅支持站点 US、币种 USD，
请求 UK、DE、JP、CA 时在执行前被拒绝并提示。
"""

from decimal import Decimal

import pytest

from research.config import (
    ConfigError,
    LLMProvider,
    load_config,
    validate_currency,
    validate_site,
)


def test_openai_compatible_provider_configuration():
    config = load_config(
        {
            "RESEARCH_LLM_PROVIDER": "openai",
            "RESEARCH_LLM_MODEL": "deepseek-chat",
            "RESEARCH_LLM_BASE_URL": "https://api.deepseek.com/v1",
            "RESEARCH_LLM_API_KEY_ENV": "DEEPSEEK_API_KEY",
            "DEEPSEEK_API_KEY": "sk-deepseek-test-value",
        }
    )
    assert config.llm_provider is LLMProvider.OPENAI
    assert config.llm_provider.value == "openai"
    assert config.llm_model == "deepseek-chat"
    assert config.llm_base_url == "https://api.deepseek.com/v1"
    assert config.api_key_env == "DEEPSEEK_API_KEY"
    assert config.api_key_configured is True
    assert config.read_api_key() == "sk-deepseek-test-value"

    display = config.display_values()
    assert display["LLM 提供商"] == "openai"
    assert display["LLM 模型"] == "deepseek-chat"
    assert display["LLM API Key"] == "已配置"
    assert "sk-deepseek-test-value" not in config.render()


def test_anthropic_provider_is_supported():
    config = load_config(
        {
            "RESEARCH_LLM_PROVIDER": "anthropic",
            "RESEARCH_LLM_MODEL": "claude-test-model",
            "ANTHROPIC_API_KEY": "sk-ant-test-value",
        }
    )
    assert config.llm_provider is LLMProvider.ANTHROPIC
    assert config.llm_provider.value == "anthropic"
    assert config.api_key_env == "ANTHROPIC_API_KEY"
    assert config.api_key_configured is True
    assert config.read_api_key() == "sk-ant-test-value"
    assert config.display_values()["LLM API Key"] == "已配置"


def test_provider_is_case_insensitive():
    config = load_config({"RESEARCH_LLM_PROVIDER": " Anthropic "})
    assert config.llm_provider is LLMProvider.ANTHROPIC


def test_default_provider_is_openai_and_unset_model_shows_not_configured():
    config = load_config({})
    assert config.llm_provider is LLMProvider.OPENAI
    assert config.api_key_env == "OPENAI_API_KEY"
    assert config.llm_model is None
    assert config.llm_base_url is None
    assert config.api_key_configured is False
    display = config.display_values()
    assert display["LLM 提供商"] == "openai"
    assert display["LLM 模型"] == "未配置"
    assert display["LLM API Key"] == "未配置"


@pytest.mark.parametrize("provider", ["gemini", "", "   ", "azure"])
def test_unknown_or_blank_provider_is_rejected(provider):
    with pytest.raises(ConfigError) as excinfo:
        load_config({"RESEARCH_LLM_PROVIDER": provider})
    error = excinfo.value
    assert error.item == "RESEARCH_LLM_PROVIDER"
    message = str(error)
    assert "RESEARCH_LLM_PROVIDER" in message
    assert "openai" in message and "anthropic" in message


@pytest.mark.parametrize("model", ["", "   "])
def test_blank_model_is_rejected_when_present(model):
    with pytest.raises(ConfigError) as excinfo:
        load_config({"RESEARCH_LLM_MODEL": model})
    assert excinfo.value.item == "RESEARCH_LLM_MODEL"
    assert "RESEARCH_LLM_MODEL" in str(excinfo.value)


@pytest.mark.parametrize(
    "base_url",
    [
        "",
        "   ",
        "ftp://example.com",
        "api.deepseek.com",
        "http://",
        "https://exa mple.com",
        "http://[::1",
    ],
)
def test_invalid_base_url_is_rejected(base_url):
    with pytest.raises(ConfigError) as excinfo:
        load_config({"RESEARCH_LLM_BASE_URL": base_url})
    assert excinfo.value.item == "RESEARCH_LLM_BASE_URL"
    assert "RESEARCH_LLM_BASE_URL" in str(excinfo.value)


@pytest.mark.parametrize("name", ["", "   ", "1BAD-NAME", "BAD NAME", "bad-name"])
def test_invalid_api_key_env_name_is_rejected(name):
    with pytest.raises(ConfigError) as excinfo:
        load_config({"RESEARCH_LLM_API_KEY_ENV": name})
    assert excinfo.value.item == "RESEARCH_LLM_API_KEY_ENV"
    assert "RESEARCH_LLM_API_KEY_ENV" in str(excinfo.value)


def test_crawler_parameters_are_configurable():
    config = load_config(
        {
            "RESEARCH_CRAWLER_DELAY_MS": "1500",
            "RESEARCH_CRAWLER_RETRIES": "3",
            "RESEARCH_CRAWLER_TIMEOUT_SECONDS": "12.5",
        }
    )
    assert config.crawler_delay_ms == Decimal("1500")
    assert config.crawler_retries == 3
    assert config.crawler_timeout_seconds == Decimal("12.5")
    display = config.display_values()
    assert display["爬虫延迟"] == "1500 毫秒"
    assert display["爬虫重试次数"] == "3 次"
    assert display["爬虫超时"] == "12.5 秒"


def test_crawler_parameters_default_to_unset_without_inventing_numbers():
    config = load_config({})
    assert config.crawler_delay_ms is None
    assert config.crawler_retries is None
    assert config.crawler_timeout_seconds is None
    display = config.display_values()
    assert display["爬虫延迟"] == "未配置"
    assert display["爬虫重试次数"] == "未配置"
    assert display["爬虫超时"] == "未配置"


@pytest.mark.parametrize("raw", ["-1", "abc", "", "   ", "NaN", "Infinity", "1.5s"])
def test_invalid_crawler_delay_is_rejected(raw):
    with pytest.raises(ConfigError) as excinfo:
        load_config({"RESEARCH_CRAWLER_DELAY_MS": raw})
    assert excinfo.value.item == "RESEARCH_CRAWLER_DELAY_MS"
    assert "延迟" in str(excinfo.value)


@pytest.mark.parametrize("raw", ["-1", "1.5", "abc", "", "   ", "2.0"])
def test_invalid_crawler_retries_is_rejected(raw):
    with pytest.raises(ConfigError) as excinfo:
        load_config({"RESEARCH_CRAWLER_RETRIES": raw})
    assert excinfo.value.item == "RESEARCH_CRAWLER_RETRIES"
    assert "重试次数" in str(excinfo.value)


@pytest.mark.parametrize("raw", ["0", "-1", "-0.1", "abc", "", "   ", "NaN", "Infinity"])
def test_invalid_crawler_timeout_is_rejected(raw):
    with pytest.raises(ConfigError) as excinfo:
        load_config({"RESEARCH_CRAWLER_TIMEOUT_SECONDS": raw})
    assert excinfo.value.item == "RESEARCH_CRAWLER_TIMEOUT_SECONDS"
    assert "超时" in str(excinfo.value)


def test_crawler_zero_delay_and_zero_retries_are_valid_boundaries():
    config = load_config(
        {"RESEARCH_CRAWLER_DELAY_MS": "0", "RESEARCH_CRAWLER_RETRIES": "0"}
    )
    assert config.crawler_delay_ms == Decimal("0")
    assert config.crawler_retries == 0
    assert config.display_values()["爬虫延迟"] == "0 毫秒"
    assert config.display_values()["爬虫重试次数"] == "0 次"


@pytest.mark.parametrize("site", ["UK", "DE", "JP", "CA"])
def test_request_site_unsupported_markets_rejected_before_execution(site):
    with pytest.raises(ConfigError) as excinfo:
        validate_site(site)
    error = excinfo.value
    assert error.item == "站点"
    message = str(error)
    assert site in message
    assert "US" in message
    assert "站点" in message


def test_request_site_validation_accepts_us_and_rejects_unknown():
    assert validate_site("us") == "US"
    assert validate_site(" US ") == "US"
    for bad in ("XX", "", "  ", None, 123):
        with pytest.raises(ConfigError) as excinfo:
            validate_site(bad)
        assert excinfo.value.item == "站点"
        assert "US" in str(excinfo.value)


def test_request_currency_validation_accepts_usd_and_rejects_others():
    assert validate_currency("usd") == "USD"
    for bad in ("CNY", "EUR", "GBP", "", "  ", None, 123):
        with pytest.raises(ConfigError) as excinfo:
            validate_currency(bad)
        error = excinfo.value
        assert error.item == "币种"
        assert "USD" in str(error)
