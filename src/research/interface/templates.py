"""T-210 / FR-017 页面模板与安全渲染。

依据 FR-017、S-001 §8.1.17、§11.3、§12.3 与技术方案「浏览器展示外部文本时
默认转义」：

- 页面为服务端渲染的 HTML 模板加少量原生 JavaScript 与 CSS，不引入前端
  构建链或状态库；
- 所有动态值（配置生效值、会话消息、阶段标签、报告正文）都经
  ``html.escape`` 转义后插入，用户输入不被当作 HTML 或脚本执行；
- 页面不内联脚本，静态资源单独提供，并配合严格 CSP；
- 报告正文以纯文本方式展示，不做 Markdown 转 HTML，避免引入解析依赖与
  注入风险；展示内容与 CLI 输出完全一致。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from html import escape
import re

from .samples import SCENARIO_IDS, SCENARIO_LABELS
from .service import SAMPLE_NOTICE, SESSION_NOTICE, StageView
from .session import ChatMessage

#: 九阶段在页面上的初始状态（尚未开始）。
STATUS_PENDING = "未开始"

#: 模板占位符；渲染时一次性切分拼接，动态内容不会被二次替换。
_PLACEHOLDER_NAMES: tuple[str, ...] = (
    "__CONFIG_ROWS__",
    "__SCENARIO_OPTIONS__",
    "__STAGE_ROWS__",
    "__MESSAGES__",
    "__REPORT__",
    "__NOTICE__",
    "__CONTEXT__",
    "__CSRF_TOKEN__",
)

_SPLIT_PATTERN = re.compile(
    "(" + "|".join(re.escape(name) for name in _PLACEHOLDER_NAMES) + ")"
)


def _render_template(template: str, values: Mapping[str, str]) -> str:
    """一次性拼接模板：先把模板按占位符切开，再插入动态值。

    动态值（用户消息、报告正文等）插入后不再参与任何替换，因此输入里
    出现 ``__REPORT__``、``__CSRF_TOKEN__`` 等占位符字面量时按字面显示，
    不会被二次替换成真实内容。
    """
    parts = _SPLIT_PATTERN.split(template)
    return "".join(values.get(part, part) for part in parts)

_PAGE = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="csrf-token" content="__CSRF_TOKEN__">
<title>选品调研 Web（FR-017）</title>
<link rel="stylesheet" href="/static/app.css">
</head>
<body>
<header class="topbar">
  <h1>选品调研 Web</h1>
  <p class="subtitle">九阶段调研 · 只读展示 · 数据来自服务端固定的授权离线样本</p>
</header>
<main class="layout">
  <section class="panel" aria-label="运行配置">
    <h2>运行配置</h2>
    <dl class="config">
__CONFIG_ROWS__
    </dl>
    <h2>离线场景</h2>
    <p class="hint">__CONTEXT__</p>
    <label class="scenario-label" for="scenario">选择场景</label>
    <select id="scenario" name="scenario">
__SCENARIO_OPTIONS__
    </select>
  </section>
  <section class="panel" aria-label="Pipeline 阶段">
    <h2>Pipeline 阶段</h2>
    <ol class="stages" id="stages">
__STAGE_ROWS__
    </ol>
  </section>
  <section class="panel wide" aria-label="调研对话">
    <h2>调研对话</h2>
    <div class="chat" id="chat">
__MESSAGES__
    </div>
    <form class="composer" id="composer" autocomplete="off">
      <label class="visually-hidden" for="keyword">品类关键词</label>
      <input id="keyword" name="keyword" type="text" placeholder="输入品类关键词" required>
      <button type="submit" id="send">开始调研</button>
    </form>
    <p class="error" id="error" role="alert" hidden></p>
    <p class="notice" id="notice" role="status">__NOTICE__</p>
  </section>
  <section class="panel wide" aria-label="调研报告">
    <h2>调研报告</h2>
    <pre class="report" id="report">__REPORT__</pre>
  </section>
</main>
<script src="/static/app.js"></script>
</body>
</html>
"""


def _escape(value: object) -> str:
    """转义任意动态值；None 显示为空文本。"""
    if value is None:
        return ""
    return escape(str(value), quote=True)


def _config_rows(values: Mapping[str, str]) -> str:
    return "\n".join(
        f"      <dt>{_escape(label)}</dt><dd>{_escape(value)}</dd>"
        for label, value in values.items()
    )


def _scenario_options(selected: str) -> str:
    rows = []
    for scenario in SCENARIO_IDS:
        marker = " selected" if scenario == selected else ""
        rows.append(
            f'      <option value="{_escape(scenario)}"{marker}>'
            f"{_escape(SCENARIO_LABELS[scenario])}</option>"
        )
    return "\n".join(rows)


def _stage_rows(stages: Sequence[StageView]) -> str:
    if not stages:
        from research.pipeline import STAGE_LABELS, STAGE_ORDER

        stages = tuple(
            StageView(
                key=key.value,
                order=index,
                label=STAGE_LABELS[key],
                status=STATUS_PENDING,
            )
            for index, key in enumerate(STAGE_ORDER, start=1)
        )
    rows = []
    for stage in stages:
        rows.append(
            f'      <li class="stage" data-stage="{_escape(stage.key)}">'
            f'<span class="stage-index">{stage.order}</span>'
            f'<span class="stage-label">{_escape(stage.label)}</span>'
            f'<span class="stage-status" data-role="status">{_escape(stage.status)}</span>'
            f'<span class="stage-note" data-role="note">'
            f"{_escape(stage.note or '')}</span></li>"
        )
    return "\n".join(rows)


def _message_rows(messages: Sequence[ChatMessage]) -> str:
    if not messages:
        return (
            '      <p class="chat-empty">还没有对话记录，输入品类关键词开始调研。</p>'
        )
    rows = []
    for message in messages:
        role = "user" if message.role == "user" else "assistant"
        rows.append(
            f'      <div class="message {role}" data-role="{_escape(role)}">'
            f'<span class="message-role">{_escape(role)}</span>'
            f'<pre class="message-text">{_escape(message.text)}</pre></div>'
        )
    return "\n".join(rows)


def render_page(
    *,
    config_values: Mapping[str, str],
    messages: Sequence[ChatMessage],
    stages: Sequence[StageView],
    csrf_token: str,
    scenario: str = "default",
    report: str = "",
    notice: str = "",
) -> str:
    """渲染首页；所有动态值均已转义。"""
    return _render_template(
        _PAGE,
        {
            "__CONFIG_ROWS__": _config_rows(config_values),
            "__SCENARIO_OPTIONS__": _scenario_options(scenario),
            "__STAGE_ROWS__": _stage_rows(stages),
            "__MESSAGES__": _message_rows(messages),
            "__REPORT__": _escape(report),
            "__NOTICE__": _escape(notice),
            "__CONTEXT__": _escape(SESSION_NOTICE + SAMPLE_NOTICE),
            "__CSRF_TOKEN__": _escape(csrf_token),
        },
    )


def render_not_found() -> str:
    """404 页面（纯文本可读提示）。"""
    return (
        "<!DOCTYPE html><html lang=\"zh-CN\"><head><meta charset=\"utf-8\">"
        "<title>页面不存在</title></head><body><h1>页面不存在</h1>"
        "<p>请使用首页发起选品调研。</p></body></html>"
    )


def static_asset(name: str) -> tuple[str, str] | None:
    """返回静态资源内容与内容类型；未知名称返回 None。"""
    from pathlib import Path

    static_dir = Path(__file__).resolve().parent / "static"
    assets = {
        "app.js": "application/javascript; charset=utf-8",
        "app.css": "text/css; charset=utf-8",
    }
    content_type = assets.get(name)
    if content_type is None:
        return None
    path = static_dir / name
    try:
        return path.read_text(encoding="utf-8"), content_type
    except (OSError, UnicodeError):
        return None


__all__ = [
    "STATUS_PENDING",
    "render_not_found",
    "render_page",
    "static_asset",
]
