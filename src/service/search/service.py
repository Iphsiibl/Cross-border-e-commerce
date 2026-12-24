"""知识检索应用服务：服务端密钥判定角色并调用核心检索（FR-080、Q-013）。"""

from __future__ import annotations

from datetime import date
from types import MappingProxyType
from typing import Mapping

from .errors import AuthenticationError, SearchInputError
from .retrieval import (
    DEFAULT_LIMIT,
    MAX_LIMIT,
    ROLES,
    KnowledgeIndex,
    SearchResponse,
    search_knowledge,
)
from .rules import validate_context

__all__ = ["KnowledgeSearchService"]


class KnowledgeSearchService:
    """持有只读索引、密钥角色绑定表与固定适用范围上下文。

    角色只由服务端 ``api_keys`` 绑定表解析；``search`` 不接受调用方传入
    的角色参数，JSON 中的 role 字段在入口层被忽略（Q-013、FR-080）。
    ``as_of``、``platform``、``region``、``category`` 在构造时固定，避免客户端放宽范围。
    """

    def __init__(
        self,
        index: KnowledgeIndex,
        api_keys: Mapping[str, str],
        *,
        as_of: date,
        region: str,
        category: str,
        platform: str,
        max_limit: int = MAX_LIMIT,
        default_limit: int = DEFAULT_LIMIT,
    ) -> None:
        if not isinstance(index, KnowledgeIndex):
            raise SearchInputError("index 必须是 KnowledgeIndex 实例")
        validate_context(as_of=as_of, region=region, category=category, platform=platform)
        if (
            isinstance(max_limit, bool)
            or not isinstance(max_limit, int)
            or max_limit <= 0
        ):
            raise SearchInputError("max_limit 必须是正整数")
        if (
            isinstance(default_limit, bool)
            or not isinstance(default_limit, int)
            or default_limit <= 0
        ):
            raise SearchInputError("default_limit 必须是正整数")
        if default_limit > max_limit:
            raise SearchInputError("default_limit 不能超过 max_limit")
        if not isinstance(api_keys, Mapping):
            raise SearchInputError("api_keys 必须是密钥到角色的映射")
        bindings: dict[str, str] = {}
        for key, role in api_keys.items():
            if not isinstance(key, str) or not key.strip():
                raise SearchInputError("API 密钥必须是非空白文本")
            if role not in ROLES:
                raise SearchInputError("API 密钥绑定的角色非法")
            bindings[key] = role
        self._index = index
        self._api_keys: Mapping[str, str] = MappingProxyType(bindings)
        self._as_of = as_of
        self._region = region
        self._category = category
        self._platform = platform
        self._max_limit = max_limit
        self._default_limit = default_limit

    @property
    def max_limit(self) -> int:
        return self._max_limit

    @property
    def default_limit(self) -> int:
        return self._default_limit

    def resolve_role(self, api_key: str | None) -> str:
        """按服务端绑定表解析角色；缺失或未知密钥一律拒绝。"""
        if not isinstance(api_key, str) or not api_key.strip():
            raise AuthenticationError("缺少或无效的 API 密钥，检索被拒绝")
        role = self._api_keys.get(api_key)
        if role is None:
            raise AuthenticationError("缺少或无效的 API 密钥，检索被拒绝")
        return role

    def search(
        self, query: object, limit: object = None, *, api_key: str | None
    ) -> SearchResponse:
        role = self.resolve_role(api_key)
        return search_knowledge(
            self._index,
            query=query,  # type: ignore[arg-type]
            limit=limit,  # type: ignore[arg-type]
            role=role,
            as_of=self._as_of,
            region=self._region,
            category=self._category,
            platform=self._platform,
            max_limit=self._max_limit,
            default_limit=self._default_limit,
        )
