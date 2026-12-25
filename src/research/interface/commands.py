"""T-210 / FR-017 CLI 命令表与分发。

依据 FR-017（S-001 §8.1.17.4、L1109）与 Q-006：

- CLI 支持 ``/help``、``/tools``、``/clear``、``/cache``、``/exit`` 五条命令，
  每条都返回可读响应；
- ``/cache`` 的缓存行为随 FR-016 批次落地，本批只要求命令可识别并返回可读
  响应，不谎称已启用缓存；
- 未知命令返回可读提示且不退出会话（§11.3 L3024）；
- ``/exit`` 结束会话并停止后续处理。

命令只影响展示状态，不写业务数据。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping

from research.tools.models import SINGLE_TOOL_INTENTS

from .session import SessionStore

COMMAND_HELP = "/help"
COMMAND_TOOLS = "/tools"
COMMAND_CLEAR = "/clear"
COMMAND_CACHE = "/cache"
COMMAND_EXIT = "/exit"

#: 五条命令的固定顺序（帮助响应按此顺序展示）。
COMMAND_NAMES: tuple[str, ...] = (
    COMMAND_HELP,
    COMMAND_TOOLS,
    COMMAND_CLEAR,
    COMMAND_CACHE,
    COMMAND_EXIT,
)

#: 命令说明。
COMMAND_DESCRIPTIONS: Mapping[str, str] = {
    COMMAND_HELP: "显示可用命令与说明",
    COMMAND_TOOLS: "列出可用的单工具查询维度",
    COMMAND_CLEAR: "清空当前会话的对话与调研结果",
    COMMAND_CACHE: "说明当前缓存状态",
    COMMAND_EXIT: "结束会话并退出",
}

#: 九类单工具意图的中文名称（与 FR-004～FR-012 对应）。
TOOL_LABELS: Mapping[str, str] = {
    "market_overview": "市场概览",
    "trend": "趋势分析",
    "category": "类目穿透",
    "competitor": "竞品分析",
    "review": "评论分析",
    "keyword": "关键词研究",
    "profit": "利润测算",
    "supplier": "供应商寻源",
    "score": "综合评分",
}

#: 未知命令的提示前缀。
UNKNOWN_COMMAND_PREFIX = "未知命令"


@dataclass(frozen=True)
class CommandOutcome:
    """一次命令处理的结果。"""

    text: str
    exit_session: bool = False


def is_command(line: str) -> bool:
    """判断输入是否为命令（以 ``/`` 开头）。"""
    return isinstance(line, str) and line.startswith("/")


def _help_text() -> str:
    lines = ["可用命令："]
    for name in COMMAND_NAMES:
        lines.append(f"  {name}　{COMMAND_DESCRIPTIONS[name]}")
    lines.append("其他输入按关键词执行完整调研（九阶段）。")
    return "\n".join(lines)


def _tools_text() -> str:
    lines = ["可用的单工具查询维度："]
    for intent in SINGLE_TOOL_INTENTS:
        lines.append(f"  {intent}　{TOOL_LABELS.get(intent, intent)}")
    lines.append("完整调研走九阶段 Pipeline；其余输入按通用问答处理。")
    return "\n".join(lines)


def _cache_text(cache_ttl: str | None) -> str:
    ttl_text = f"当前缓存 TTL 生效值：{cache_ttl}。" if cache_ttl else ""
    return (
        "缓存功能随 FR-016 批次落地，本批未启用缓存，"
        "当前调研为只读执行，每次都按固定离线样本重新计算。"
        f"{ttl_text}"
    )


def unknown_command_text(line: str) -> str:
    """未知命令的可读提示；会话继续。"""
    return (
        f"{UNKNOWN_COMMAND_PREFIX}：{line}。"
        "可用命令：" + "、".join(COMMAND_NAMES) + "。"
    )


def dispatch(
    line: str,
    *,
    store: SessionStore,
    session_id: str,
    service: Any,
) -> CommandOutcome:
    """分发一条命令；非命令输入返回 None。"""
    if not is_command(line):
        raise ValueError("非命令输入")
    command = line.strip()
    name = command.split()[0] if command.split() else command
    lowered = name.lower()

    if lowered == COMMAND_HELP:
        return CommandOutcome(text=_help_text())
    if lowered == COMMAND_TOOLS:
        return CommandOutcome(text=_tools_text())
    if lowered == COMMAND_CLEAR:
        store.clear(session_id)
        return CommandOutcome(text="已清空当前会话的对话与调研结果。")
    if lowered == COMMAND_CACHE:
        ttl = None
        display = getattr(service, "config_display", None)
        if callable(display):
            values = display()
            ttl = values.get("缓存 TTL") if hasattr(values, "get") else None
        return CommandOutcome(text=_cache_text(ttl))
    if lowered == COMMAND_EXIT:
        return CommandOutcome(text="会话已结束，再见。", exit_session=True)

    return CommandOutcome(text=unknown_command_text(command))


__all__ = [
    "COMMAND_CACHE",
    "COMMAND_CLEAR",
    "COMMAND_DESCRIPTIONS",
    "COMMAND_EXIT",
    "COMMAND_HELP",
    "COMMAND_NAMES",
    "COMMAND_TOOLS",
    "TOOL_LABELS",
    "UNKNOWN_COMMAND_PREFIX",
    "CommandOutcome",
    "dispatch",
    "is_command",
    "unknown_command_text",
]
