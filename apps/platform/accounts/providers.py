"""第三方登录扩展点。

本版只保留登记与查询接口，不启用任何外部身份提供方，也不读取任何外部凭据。
启用条件见 settings.PLATFORM_THIRD_PARTY_LOGIN_ENABLED，默认为 False。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

from django.conf import settings


@dataclass(frozen=True)
class ProviderSpec:
    """外部身份提供方的登记信息。只登记，不在本版启用。"""

    name: str
    login_view: Callable[..., object]
    callback_view: Callable[..., object]


_PROVIDERS: dict[str, ProviderSpec] = {}


def register_provider(spec: ProviderSpec) -> None:
    """登记第三方登录扩展点。未启用时登记也不会对外暴露入口。"""
    _PROVIDERS[spec.name] = spec


def enabled_providers() -> dict[str, ProviderSpec]:
    """返回当前启用的提供方。本版恒为空。"""
    if not settings.PLATFORM_THIRD_PARTY_LOGIN_ENABLED:
        return {}
    return dict(_PROVIDERS)


def is_enabled() -> bool:
    return bool(settings.PLATFORM_THIRD_PARTY_LOGIN_ENABLED)
