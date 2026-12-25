"""选品调研：按意图路由单工具查询（T-208 / FR-002）。

公开接口：
- ``route_request``：输入 FR-001 意图分类结果（也接受 ``RouteRequest`` 或
  映射），按意图分发到完整调研、单工具查询或通用问答，返回不可变的
  ``RouteResult``；
- ``RouteRequest`` / ``RouteResult`` / ``RouteKind`` / ``RouteInputError``：
  路由请求、结果、路径与非法输入错误；
- ``SINGLE_TOOL_INTENTS`` / ``DEFAULT_TOOLS``：九类单工具意图与默认工具映射
  （FR-004～FR-012 已验收公开函数）。

口径（S-001 §8.1.2、§7.1.2、§11.1、FR-002、ACC-008、ACC-102）：
- 九类单工具意图（market_overview、trend、category、competitor、review、
  keyword、profit、supplier、score）分别只调用目标工具并返回结构化结果；
  利润测算结果含 ``fba_fee_breakdown``、``net_profit``、
  ``profit_margin_percent`` 与中文展示值 ``display_values`` 键；
- 单工具失败（抛出异常或无法给出结构化结果）降级为通用问答并带固定标记
  「<intent> 工具失败已降级」；意图不在工具映射中时降级为通用问答并带
  「<intent> 无对应工具已降级」；降级不改变用户原始输入；
- 单工具返回空结构属于正常结果，不触发降级（ACC-020）；
- full_pipeline 通过注入的 ``pipeline(keyword, marketplace)`` 调用 T-209
  流程；未注入或失败时按失败降级并标明原因；
- 路由只读、无副作用，输入与结果均不可变，可安全并发调用；离线测试使用
  已验收的离线样本、可替换工具与固定响应模型，不发起在线请求。
"""

from .models import (
    FULL_PIPELINE_INTENT,
    PIPELINE_UNAVAILABLE_MARKER,
    QNA_INTENT,
    SINGLE_TOOL_INTENTS,
    TOOL_FAILURE_MARKER,
    TOOL_UNMAPPED_MARKER,
    RouteInputError,
    RouteKind,
    RouteRequest,
    RouteResult,
)
from .router import DEFAULT_TOOLS, route_request

__all__ = [
    "DEFAULT_TOOLS",
    "FULL_PIPELINE_INTENT",
    "PIPELINE_UNAVAILABLE_MARKER",
    "QNA_INTENT",
    "RouteInputError",
    "RouteKind",
    "RouteRequest",
    "RouteResult",
    "SINGLE_TOOL_INTENTS",
    "TOOL_FAILURE_MARKER",
    "TOOL_UNMAPPED_MARKER",
    "route_request",
]
