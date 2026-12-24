"""选品调研运行配置的读取与校验（FR-018 / T-201）。

依据 S-001 §8.1.18 与 Q-008、Q-011、Q-016、Q-018、Q-020 的已确认口径：
- 运行所需的默认站点、币种、目标利润率、缓存 TTL 与模型配置从环境变量读取，
  普通参数返回生效值供展示；首版默认站点 US、币种 USD、目标利润率 25%、
  缓存 TTL 6 小时。
- 首版仅支持站点 US、币种 USD；配置或请求 UK、DE、JP、CA 等站点在执行前
  被 ``ConfigError`` 拒绝并给出可读提示，不静默回退默认值。
- 非法值（非数字 TTL、超出 0～100 的利润率、负延迟等）被拒绝并指出具体
  配置项；环境变量设为空白也视为非法，不静默使用默认值（变量未设置才用默认）。
- 支持 OpenAI 兼容 API（provider=openai，可配 base_url/model，如 DeepSeek、
  硅基流动）与 Anthropic API（provider=anthropic）。
- 爬虫延迟、重试次数、超时为可配置项；首版不在线采集，仅校验取值。规格未给出
  默认值，变量未设置时保持未配置，不臆造数值。
- API Key 等密钥只从环境变量加载：配置对象仅保留「已配置 / 未配置」状态与
  显式读取方法，不进入展示、日志、repr/str 或错误消息。缺少密钥时返回
  「未配置」提示，与探测失败时的「不可用」区分，且不转发探测异常原文。
- 配置只读：每次加载返回不可变对象，不修改传入映射，可安全并发调用。

环境变量：
``RESEARCH_SITE``、``RESEARCH_CURRENCY``、``RESEARCH_TARGET_MARGIN``（百分点）、
``RESEARCH_CACHE_TTL_HOURS``、``RESEARCH_CRAWLER_DELAY_MS``、
``RESEARCH_CRAWLER_RETRIES``、``RESEARCH_CRAWLER_TIMEOUT_SECONDS``、
``RESEARCH_LLM_PROVIDER``、``RESEARCH_LLM_MODEL``、``RESEARCH_LLM_BASE_URL``、
``RESEARCH_LLM_API_KEY_ENV``；密钥变量默认 ``OPENAI_API_KEY``（openai）或
``ANTHROPIC_API_KEY``（anthropic），可通过 ``RESEARCH_LLM_API_KEY_ENV`` 指定
（例如 ``DEEPSEEK_API_KEY``）。
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from enum import StrEnum
import os
import re
from types import MappingProxyType
from urllib.parse import urlsplit

DEFAULT_SITE = "US"
DEFAULT_CURRENCY = "USD"
DEFAULT_TARGET_MARGIN_PERCENT = Decimal("25")
DEFAULT_CACHE_TTL_HOURS = Decimal("6")
SUPPORTED_SITES = frozenset({"US"})
SUPPORTED_CURRENCIES = frozenset({"USD"})

ENV_SITE = "RESEARCH_SITE"
ENV_CURRENCY = "RESEARCH_CURRENCY"
ENV_TARGET_MARGIN = "RESEARCH_TARGET_MARGIN"
ENV_CACHE_TTL = "RESEARCH_CACHE_TTL_HOURS"
ENV_CRAWLER_DELAY_MS = "RESEARCH_CRAWLER_DELAY_MS"
ENV_CRAWLER_RETRIES = "RESEARCH_CRAWLER_RETRIES"
ENV_CRAWLER_TIMEOUT = "RESEARCH_CRAWLER_TIMEOUT_SECONDS"
ENV_LLM_PROVIDER = "RESEARCH_LLM_PROVIDER"
ENV_LLM_MODEL = "RESEARCH_LLM_MODEL"
ENV_LLM_BASE_URL = "RESEARCH_LLM_BASE_URL"
ENV_LLM_API_KEY_ENV = "RESEARCH_LLM_API_KEY_ENV"

KEY_ENV_OPENAI = "OPENAI_API_KEY"
KEY_ENV_ANTHROPIC = "ANTHROPIC_API_KEY"
KEY_ENV_DEEPSEEK = "DEEPSEEK_API_KEY"

#: 视为调研配置与密钥的全部环境变量，供宿主环境隔离与文档引用。
ENV_KEYS = (
    ENV_SITE,
    ENV_CURRENCY,
    ENV_TARGET_MARGIN,
    ENV_CACHE_TTL,
    ENV_CRAWLER_DELAY_MS,
    ENV_CRAWLER_RETRIES,
    ENV_CRAWLER_TIMEOUT,
    ENV_LLM_PROVIDER,
    ENV_LLM_MODEL,
    ENV_LLM_BASE_URL,
    ENV_LLM_API_KEY_ENV,
    KEY_ENV_OPENAI,
    KEY_ENV_ANTHROPIC,
    KEY_ENV_DEEPSEEK,
)

_KEY_ENV_PATTERN = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_RETRIES_PATTERN = re.compile(r"^[0-9]+$")


class ConfigError(ValueError):
    """配置项非法：消息指出具体配置项与原因，不包含任何密钥值。"""

    def __init__(self, item: str, message: str):
        self.item = item
        super().__init__(f"配置项 {item}：{message}")


class LLMProvider(StrEnum):
    """支持的模型 API 类型：OpenAI 兼容 API 与 Anthropic API。"""

    OPENAI = "openai"
    ANTHROPIC = "anthropic"


class LLMStatus(StrEnum):
    """模型可用性状态：密钥未配置、已配置、可用、不可用相互区分。"""

    CONFIGURED = "已配置"
    NOT_CONFIGURED = "未配置"
    AVAILABLE = "可用"
    UNAVAILABLE = "不可用"


@dataclass(frozen=True)
class LLMCheck:
    """模型配置状态及可读提示；提示文本不含密钥或探测异常细节。"""

    status: LLMStatus
    message: str


_DEFAULT_KEY_ENV: Mapping[LLMProvider, str] = MappingProxyType(
    {
        LLMProvider.OPENAI: KEY_ENV_OPENAI,
        LLMProvider.ANTHROPIC: KEY_ENV_ANTHROPIC,
    }
)


def _raw_text(source: Mapping[str, str], name: str) -> str:
    raw = source[name]
    if not isinstance(raw, str):
        raise ConfigError(name, f"配置值必须为字符串，实际类型 {type(raw).__name__}")
    return raw


def _text_value(source: Mapping[str, str], name: str) -> str:
    text = _raw_text(source, name).strip()
    if not text:
        raise ConfigError(name, "不能为空")
    return text


def _finite_decimal(text: str, item: str, label: str, raw_text: str) -> Decimal:
    stripped = text.strip()
    if not stripped:
        raise ConfigError(item, f"{label}必须为数字，实际值 {raw_text!r}")
    try:
        value = Decimal(stripped)
    except (InvalidOperation, ValueError):
        raise ConfigError(item, f"{label}必须为数字，实际值 {raw_text!r}") from None
    if not value.is_finite():
        raise ConfigError(item, f"{label}必须为有限数字，实际值 {raw_text!r}")
    return value


def _parse_target_margin(raw_text: str) -> Decimal:
    value = _finite_decimal(raw_text, ENV_TARGET_MARGIN, "目标利润率", raw_text)
    if not (Decimal(0) <= value <= Decimal(100)):
        raise ConfigError(
            ENV_TARGET_MARGIN,
            f"目标利润率必须在 0～100 之间（含边界），实际值 {raw_text!r}",
        )
    return value


def _parse_cache_ttl(raw_text: str) -> Decimal:
    value = _finite_decimal(raw_text, ENV_CACHE_TTL, "缓存 TTL", raw_text)
    if value <= 0:
        raise ConfigError(
            ENV_CACHE_TTL,
            f"缓存 TTL 必须为大于 0 的数字，实际值 {raw_text!r}",
        )
    return value


def _parse_crawler_delay(raw_text: str) -> Decimal:
    value = _finite_decimal(raw_text, ENV_CRAWLER_DELAY_MS, "爬虫延迟", raw_text)
    if value < 0:
        raise ConfigError(
            ENV_CRAWLER_DELAY_MS,
            f"爬虫延迟必须为不小于 0 的数字，实际值 {raw_text!r}",
        )
    return value


def _parse_crawler_retries(raw_text: str) -> int:
    stripped = raw_text.strip()
    if not _RETRIES_PATTERN.fullmatch(stripped):
        raise ConfigError(
            ENV_CRAWLER_RETRIES,
            f"爬虫重试次数必须为不小于 0 的整数，实际值 {raw_text!r}",
        )
    return int(stripped)


def _parse_crawler_timeout(raw_text: str) -> Decimal:
    value = _finite_decimal(raw_text, ENV_CRAWLER_TIMEOUT, "爬虫超时", raw_text)
    if value <= 0:
        raise ConfigError(
            ENV_CRAWLER_TIMEOUT,
            f"爬虫超时必须为大于 0 的数字，实际值 {raw_text!r}",
        )
    return value


def _parse_provider(raw_text: str) -> LLMProvider:
    stripped = raw_text.strip().lower()
    try:
        return LLMProvider(stripped)
    except ValueError:
        allowed = "、".join(provider.value for provider in LLMProvider)
        raise ConfigError(
            ENV_LLM_PROVIDER,
            f"LLM 提供商必须为 {allowed} 之一，实际值 {raw_text!r}",
        ) from None


def _parse_base_url(raw_text: str) -> str:
    text = raw_text.strip()
    if not text:
        raise ConfigError(ENV_LLM_BASE_URL, "LLM 基础地址不能为空")
    try:
        parts = urlsplit(text)
    except ValueError:
        raise ConfigError(
            ENV_LLM_BASE_URL,
            f"LLM 基础地址必须为合法的 http 或 https 地址，实际值 {raw_text!r}",
        ) from None
    if (
        parts.scheme not in {"http", "https"}
        or not parts.netloc
        or any(char.isspace() for char in text)
    ):
        raise ConfigError(
            ENV_LLM_BASE_URL,
            f"LLM 基础地址必须为合法的 http 或 https 地址，实际值 {raw_text!r}",
        )
    return text


def _parse_key_env_name(raw_text: str) -> str:
    text = raw_text.strip()
    if not _KEY_ENV_PATTERN.fullmatch(text):
        raise ConfigError(
            ENV_LLM_API_KEY_ENV,
            f"密钥环境变量名只能包含字母、数字和下划线且不能以数字开头，实际值 {raw_text!r}",
        )
    return text


def validate_site(site: object, *, item: str = "站点") -> str:
    """校验并规范化调研站点；首版仅接受 US，其余在执行前拒绝。"""
    if not isinstance(site, str) or not site.strip():
        raise ConfigError(
            item,
            f"{item}不能为空，首版仅支持站点 US，已在执行前拒绝",
        )
    value = site.strip().upper()
    if value not in SUPPORTED_SITES:
        raise ConfigError(
            item,
            f"站点 {value} 不受支持，首版仅支持站点 US，已在执行前拒绝",
        )
    return value


def validate_currency(currency: object, *, item: str = "币种") -> str:
    """校验并规范化调研币种；首版仅接受 USD，其余在执行前拒绝。"""
    if not isinstance(currency, str) or not currency.strip():
        raise ConfigError(
            item,
            f"{item}不能为空，首版仅支持币种 USD，已在执行前拒绝",
        )
    value = currency.strip().upper()
    if value not in SUPPORTED_CURRENCIES:
        raise ConfigError(
            item,
            f"币种 {value} 不受支持，首版仅支持币种 USD，已在执行前拒绝",
        )
    return value


def _format_number(value: Decimal) -> str:
    """普通参数展示：去掉无意义的尾随零，不使用科学计数法。"""
    normalized = value.normalize()
    if normalized == 0:
        return "0"
    return format(normalized, "f")


def _read_api_key(env: Mapping[str, str], name: str) -> str | None:
    raw = env.get(name)
    if not isinstance(raw, str):
        return None
    text = raw.strip()
    return text or None


def _parse_actual_margin(value: object) -> Decimal:
    if isinstance(value, bool):
        raise ConfigError("利润率", "实际利润率不能是布尔值")
    if isinstance(value, float):
        raise ConfigError("利润率", "实际利润率禁止使用浮点数，请使用 Decimal 或十进制文本")
    if isinstance(value, Decimal):
        result = value
    elif isinstance(value, int):
        result = Decimal(value)
    elif isinstance(value, str):
        text = value.strip()
        if not text:
            raise ConfigError("利润率", "实际利润率不能为空")
        try:
            result = Decimal(text)
        except (InvalidOperation, ValueError):
            raise ConfigError("利润率", f"实际利润率必须为数字，实际值 {text!r}") from None
    else:
        raise ConfigError("利润率", f"实际利润率类型无效：{type(value).__name__}")
    if not result.is_finite():
        raise ConfigError("利润率", "实际利润率必须为有限数字")
    return result


@dataclass(frozen=True)
class ResearchConfig:
    """一次加载得到的只读调研配置；密钥值不保存在可展示字段中。"""

    site: str
    currency: str
    target_profit_margin: Decimal
    cache_ttl_hours: Decimal
    crawler_delay_ms: Decimal | None
    crawler_retries: int | None
    crawler_timeout_seconds: Decimal | None
    llm_provider: LLMProvider
    llm_model: str | None
    llm_base_url: str | None
    api_key_env: str
    api_key_configured: bool
    _key_reader: Callable[[], str | None] = field(repr=False, compare=False)

    def display_values(self) -> Mapping[str, str]:
        """返回普通参数的生效值与密钥配置状态（不含密钥值）。"""
        values = {
            "站点": self.site,
            "币种": self.currency,
            "目标利润率": f"{_format_number(self.target_profit_margin)}%",
            "缓存 TTL": f"{_format_number(self.cache_ttl_hours)} 小时",
            "爬虫延迟": (
                "未配置"
                if self.crawler_delay_ms is None
                else f"{_format_number(self.crawler_delay_ms)} 毫秒"
            ),
            "爬虫重试次数": (
                "未配置"
                if self.crawler_retries is None
                else f"{self.crawler_retries} 次"
            ),
            "爬虫超时": (
                "未配置"
                if self.crawler_timeout_seconds is None
                else f"{_format_number(self.crawler_timeout_seconds)} 秒"
            ),
            "LLM 提供商": self.llm_provider.value,
            "LLM 模型": self.llm_model if self.llm_model is not None else "未配置",
            "LLM API Key": "已配置" if self.api_key_configured else "未配置",
        }
        return MappingProxyType(values)

    def render(self) -> str:
        """渲染可读的生效值文本；仅显示密钥状态。"""
        return "\n".join(
            f"{label}：{value}" for label, value in self.display_values().items()
        )

    def __str__(self) -> str:
        return self.render()

    def meets_profit_target(self, actual_margin_percent: object) -> bool:
        """FR-003 阈值比较：未舍入值达到目标利润率即返回 True（含边界）。"""
        actual = _parse_actual_margin(actual_margin_percent)
        return actual >= self.target_profit_margin

    def read_api_key(self) -> str | None:
        """显式读取密钥供模型调用方使用；结果不得写入日志或任何输出。"""
        return self._key_reader()

    def llm_status(self, probe: Callable[[str], bool] | None = None) -> LLMCheck:
        """返回模型配置状态；区分未配置与不可用，不泄露密钥或探测异常。"""
        key = self._key_reader()
        if not key:
            return LLMCheck(LLMStatus.NOT_CONFIGURED, "LLM 服务未配置")
        if probe is None:
            return LLMCheck(LLMStatus.CONFIGURED, "LLM 服务已配置")
        try:
            available = bool(probe(key))
        except Exception:
            return LLMCheck(LLMStatus.UNAVAILABLE, "LLM 服务不可用")
        if available:
            return LLMCheck(LLMStatus.AVAILABLE, "LLM 服务可用")
        return LLMCheck(LLMStatus.UNAVAILABLE, "LLM 服务不可用")


def load_config(env: Mapping[str, str] | None = None) -> ResearchConfig:
    """从环境变量加载并校验调研配置；非法值在返回配置前抛 ConfigError。"""
    source: Mapping[str, str] = os.environ if env is None else env

    site = (
        validate_site(_raw_text(source, ENV_SITE), item=ENV_SITE)
        if ENV_SITE in source
        else DEFAULT_SITE
    )
    currency = (
        validate_currency(_raw_text(source, ENV_CURRENCY), item=ENV_CURRENCY)
        if ENV_CURRENCY in source
        else DEFAULT_CURRENCY
    )
    target_margin = (
        _parse_target_margin(_raw_text(source, ENV_TARGET_MARGIN))
        if ENV_TARGET_MARGIN in source
        else DEFAULT_TARGET_MARGIN_PERCENT
    )
    cache_ttl = (
        _parse_cache_ttl(_raw_text(source, ENV_CACHE_TTL))
        if ENV_CACHE_TTL in source
        else DEFAULT_CACHE_TTL_HOURS
    )

    crawler_delay = (
        _parse_crawler_delay(_raw_text(source, ENV_CRAWLER_DELAY_MS))
        if ENV_CRAWLER_DELAY_MS in source
        else None
    )
    crawler_retries = (
        _parse_crawler_retries(_raw_text(source, ENV_CRAWLER_RETRIES))
        if ENV_CRAWLER_RETRIES in source
        else None
    )
    crawler_timeout = (
        _parse_crawler_timeout(_raw_text(source, ENV_CRAWLER_TIMEOUT))
        if ENV_CRAWLER_TIMEOUT in source
        else None
    )

    provider = (
        _parse_provider(_raw_text(source, ENV_LLM_PROVIDER))
        if ENV_LLM_PROVIDER in source
        else LLMProvider.OPENAI
    )
    model = _text_value(source, ENV_LLM_MODEL) if ENV_LLM_MODEL in source else None
    base_url = (
        _parse_base_url(_raw_text(source, ENV_LLM_BASE_URL))
        if ENV_LLM_BASE_URL in source
        else None
    )
    api_key_env = (
        _parse_key_env_name(_raw_text(source, ENV_LLM_API_KEY_ENV))
        if ENV_LLM_API_KEY_ENV in source
        else _DEFAULT_KEY_ENV[provider]
    )
    key_value = _read_api_key(source, api_key_env)
    api_key_configured = key_value is not None

    def _key_reader(value: str | None = key_value) -> str | None:
        return value

    return ResearchConfig(
        site=site,
        currency=currency,
        target_profit_margin=target_margin,
        cache_ttl_hours=cache_ttl,
        crawler_delay_ms=crawler_delay,
        crawler_retries=crawler_retries,
        crawler_timeout_seconds=crawler_timeout,
        llm_provider=provider,
        llm_model=model,
        llm_base_url=base_url,
        api_key_env=api_key_env,
        api_key_configured=api_key_configured,
        _key_reader=_key_reader,
    )


__all__ = [
    "ConfigError",
    "DEFAULT_CACHE_TTL_HOURS",
    "DEFAULT_CURRENCY",
    "DEFAULT_SITE",
    "DEFAULT_TARGET_MARGIN_PERCENT",
    "ENV_CACHE_TTL",
    "ENV_CRAWLER_DELAY_MS",
    "ENV_CRAWLER_RETRIES",
    "ENV_CRAWLER_TIMEOUT",
    "ENV_CURRENCY",
    "ENV_KEYS",
    "ENV_LLM_API_KEY_ENV",
    "ENV_LLM_BASE_URL",
    "ENV_LLM_MODEL",
    "ENV_LLM_PROVIDER",
    "ENV_SITE",
    "ENV_TARGET_MARGIN",
    "KEY_ENV_ANTHROPIC",
    "KEY_ENV_DEEPSEEK",
    "KEY_ENV_OPENAI",
    "LLMCheck",
    "LLMProvider",
    "LLMStatus",
    "ResearchConfig",
    "SUPPORTED_CURRENCIES",
    "SUPPORTED_SITES",
    "load_config",
    "validate_currency",
    "validate_site",
]
