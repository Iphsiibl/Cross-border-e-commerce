"""T-210 / FR-017、FR-018 选品调研双端交互（CLI 与本机 Web）。

依据 FR-017（S-001 §8.1.17、§15.3）、FR-018（§8.1.18）与已确认口径：

- ``ResearchService``：CLI 与 Web 共用的只读调研服务，统一调用 T-208 的意图
  路由与 T-209 的九阶段管线，保证同一输入在两端得到同一份过程与报告
  （ACC-010）；
- ``run_cli``：命令行入口，支持 ``/help``、``/tools``、``/clear``、``/cache``、
  ``/exit`` 五条命令，未知命令返回可读提示且会话继续（ACC-127）；
- ``ResearchWebServer``：监听回环地址的本机 Web 服务，以同一次响应的流式
  事件下发阶段状态，失败与跳过按管线事件呈现（ACC-128）；
- 配置生效值来自环境变量，密钥只显示「已配置 / 未配置」，不进入任何输出
  （ACC-131）；
- 离线样本路径由服务端固定，客户端不得指定路径；页面安全渲染，不可信内容
  不被当作 HTML 或脚本执行。

启动方式::

    python -m research.interface.cli          # 命令行
    python -m research.interface              # 本机 Web 服务
"""

from .commands import (
    COMMAND_CACHE,
    COMMAND_CLEAR,
    COMMAND_EXIT,
    COMMAND_HELP,
    COMMAND_NAMES,
    COMMAND_TOOLS,
    CommandOutcome,
    dispatch,
    is_command,
)
from .samples import (
    OFFLINE_SAMPLE_PATH,
    SCENARIO_CATEGORY_FAILURE,
    SCENARIO_DEFAULT,
    SCENARIO_IDS,
    SCENARIO_LABELS,
    SCENARIO_TREND_DOWN,
    InterfaceInputError,
    build_pipeline_sample,
    build_pipeline_tools,
    validate_scenario,
)
from .service import (
    KIND_ANSWER,
    KIND_RESEARCH,
    KIND_TOOL,
    ResearchOutcome,
    ResearchService,
    StageView,
)
from .session import ChatMessage, SessionState, SessionStore

__all__ = [
    "COMMAND_CACHE",
    "COMMAND_CLEAR",
    "COMMAND_EXIT",
    "COMMAND_HELP",
    "COMMAND_NAMES",
    "COMMAND_TOOLS",
    "KIND_ANSWER",
    "KIND_RESEARCH",
    "KIND_TOOL",
    "OFFLINE_SAMPLE_PATH",
    "SCENARIO_CATEGORY_FAILURE",
    "SCENARIO_DEFAULT",
    "SCENARIO_IDS",
    "SCENARIO_LABELS",
    "SCENARIO_TREND_DOWN",
    "ChatMessage",
    "CommandOutcome",
    "InterfaceInputError",
    "ResearchOutcome",
    "ResearchService",
    "SessionState",
    "SessionStore",
    "StageView",
    "build_pipeline_sample",
    "build_pipeline_tools",
    "dispatch",
    "is_command",
    "validate_scenario",
]
