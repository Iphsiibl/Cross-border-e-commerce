"""T-504 检索与规则过滤的错误类型。"""

from __future__ import annotations


class SearchInputError(ValueError):
    """输入、配置或检索请求参数不合法。"""


class AuthenticationError(Exception):
    """API 密钥缺失或未绑定服务端角色。消息不携带密钥原值。"""


class SearchUnavailableError(Exception):
    """检索服务不可用时抛出，入口层转为可读提示并转人工。"""
