"""T-201 / FR-018 密钥只经环境变量加载、不出现在输出，区分未配置与不可用。

覆盖：环境变量中的 API Key 只以「已配置 / 未配置」状态出现，不进入展示、
repr、str、错误消息或日志；未配置密钥返回「未配置」，与「不可用」区分；
可用性探针异常时不泄露密钥与异常原文。
"""

import logging

import pytest

from research.config import ConfigError, LLMStatus, load_config

SECRET = "sk-test-research-secret-9f3c7d"
SECRET_MARKER = "9f3c7d"


def test_acc131_key_loaded_from_env_and_only_masked_status_in_outputs():
    config = load_config({"OPENAI_API_KEY": SECRET})
    assert config.api_key_configured is True
    assert config.read_api_key() == SECRET
    display = config.display_values()
    assert display["LLM API Key"] == "已配置"

    outputs = (
        config.render(),
        repr(config),
        str(config),
        repr(display),
        str(vars(config)),
        repr(dict(display)),
    )
    for output in outputs:
        assert SECRET not in output
        assert SECRET_MARKER not in output


def test_secret_not_in_logs_or_stdout_during_load_render_and_status(capsys, caplog):
    with caplog.at_level(logging.DEBUG):
        config = load_config(
            {
                "OPENAI_API_KEY": SECRET,
                "RESEARCH_LLM_MODEL": "gpt-test",
                "RESEARCH_TARGET_MARGIN": "30",
            }
        )
        _ = config.render()
        _ = config.display_values()
        check = config.llm_status()
        _ = check.message
        logging.getLogger("research.config").debug("配置输出 %s", config.render())
    captured = capsys.readouterr()
    assert SECRET not in captured.out
    assert SECRET not in captured.err
    assert SECRET not in caplog.text
    assert check.status is LLMStatus.CONFIGURED


def test_validation_error_with_key_present_does_not_echo_secret():
    with pytest.raises(ConfigError) as excinfo:
        load_config({"OPENAI_API_KEY": SECRET, "RESEARCH_SITE": "UK"})
    error = excinfo.value
    assert SECRET not in str(error)
    assert SECRET not in repr(error)
    assert SECRET not in error.args[0]


def test_missing_key_reports_not_configured_distinct_from_unavailable():
    config = load_config({})
    check = config.llm_status()
    assert check.status is LLMStatus.NOT_CONFIGURED
    assert check.status.value == "未配置"
    assert "未配置" in check.message
    assert "不可用" not in check.message
    assert config.display_values()["LLM API Key"] == "未配置"


def test_probe_is_not_called_when_key_missing():
    called = []
    config = load_config({})

    def probe(key):
        called.append(key)
        return True

    check = config.llm_status(probe)
    assert check.status is LLMStatus.NOT_CONFIGURED
    assert called == []


def test_key_present_reports_configured_and_probe_outcomes():
    config = load_config({"OPENAI_API_KEY": SECRET})
    configured = config.llm_status()
    assert configured.status is LLMStatus.CONFIGURED
    assert configured.status.value == "已配置"
    assert configured.message == "LLM 服务已配置"

    seen = []

    def available(key):
        seen.append(key)
        return True

    ok = config.llm_status(available)
    assert ok.status is LLMStatus.AVAILABLE
    assert ok.status.value == "可用"
    assert seen == [SECRET]

    down = config.llm_status(lambda key: False)
    assert down.status is LLMStatus.UNAVAILABLE
    assert down.status.value == "不可用"
    assert "不可用" in down.message


def test_probe_failure_hides_exception_text_and_key():
    config = load_config({"OPENAI_API_KEY": SECRET})

    def probe(key):
        raise RuntimeError(f"连接失败 token={key}")

    check = config.llm_status(probe)
    assert check.status is LLMStatus.UNAVAILABLE
    assert check.status.value == "不可用"
    assert check.message == "LLM 服务不可用"
    assert SECRET not in check.message
    assert "RuntimeError" not in check.message
    assert "连接失败" not in check.message


def test_provider_selects_its_own_key_environment_variable():
    openai_only = load_config(
        {"OPENAI_API_KEY": SECRET, "RESEARCH_LLM_PROVIDER": "anthropic"}
    )
    assert openai_only.api_key_env == "ANTHROPIC_API_KEY"
    assert openai_only.api_key_configured is False
    assert openai_only.read_api_key() is None
    assert openai_only.display_values()["LLM API Key"] == "未配置"


def test_blank_key_environment_value_is_not_configured():
    config = load_config({"OPENAI_API_KEY": "   "})
    assert config.api_key_configured is False
    assert config.read_api_key() is None
    assert config.display_values()["LLM API Key"] == "未配置"
    assert config.llm_status().status is LLMStatus.NOT_CONFIGURED


def test_load_config_does_not_mutate_environment_mapping():
    env = {"OPENAI_API_KEY": SECRET, "RESEARCH_TARGET_MARGIN": "30"}
    snapshot = dict(env)
    load_config(env)
    assert env == snapshot


def test_review_private_base_url_stays_out_of_repr():
    config = load_config({"RESEARCH_LLM_BASE_URL": "https://internal.example/model"})
    assert "internal.example" not in repr(config)


def test_review_invalid_private_address_is_not_echoed():
    with pytest.raises(ConfigError) as caught:
        load_config({"RESEARCH_LLM_BASE_URL": "invalid internal.example/model"})
    assert "RESEARCH_LLM_BASE_URL" in str(caught.value)
    assert "internal.example" not in str(caught.value)
