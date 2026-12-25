"""T-210 / FR-017 选品调研命令行入口。

用法（仓库根目录执行，PYTHONPATH 指向 src，例如 PowerShell 的
``$env:PYTHONPATH="src"``）::

    python -m research.interface.cli

行为：
- 启动时显示当前生效配置（密钥只显示「已配置 / 未配置」）；
- 支持 ``/help``、``/tools``、``/clear``、``/cache``、``/exit`` 五条命令；
- 其他输入按关键词执行完整调研，实时打印九个阶段状态并输出 Markdown 报告；
- 未知命令返回可读提示且不退出会话；
- 参数只接受 ``--scenario``（服务端声明的场景标识），不接受任何文件路径。

退出码：0 正常结束（含 ``/exit``），2 配置或参数错误。
"""

from __future__ import annotations

import argparse
import sys
from typing import Any, Sequence, TextIO

from research.config import ConfigError

from .commands import dispatch, is_command
from .samples import SCENARIO_IDS, InterfaceInputError, validate_scenario
from .service import SAMPLE_NOTICE, SESSION_NOTICE, ResearchOutcome, ResearchService
from .session import SessionStore

#: 交互提示语。
PROMPT = "选品调研 > "


class _ArgumentParser(argparse.ArgumentParser):
    """把参数错误写入调用方提供的错误流，便于嵌入与测试。"""

    def __init__(self, *args: Any, error_stream: TextIO | None = None, **kwargs: Any):
        self._error_stream = error_stream
        super().__init__(*args, **kwargs)

    def error(self, message: str) -> Any:  # type: ignore[override]
        stream = self._error_stream if self._error_stream is not None else sys.stderr
        self.print_usage(stream)
        print(f"参数错误：{message}", file=stream)
        raise SystemExit(2)


def _build_parser(error_stream: TextIO | None) -> argparse.ArgumentParser:
    parser = _ArgumentParser(
        prog="python -m research.interface.cli",
        description="选品调研命令行入口（只读，不产生外部写入）",
        error_stream=error_stream,
    )
    parser.add_argument(
        "--scenario",
        choices=list(SCENARIO_IDS),
        default="default",
        help="服务端声明的离线场景标识；不接受任何文件路径",
    )
    return parser


def _stage_line(order: int, label: str, status: str) -> str:
    return f"[{order}/9] {label}：{status}"


def _print_stage(out: TextIO, event: Any) -> None:
    """按 T-209 的阶段事件实时打印终态；页面与 CLI 不自行重算状态。"""
    if getattr(event, "event", "") not in (
        "stage_completed",
        "stage_failed",
        "stage_skipped",
    ):
        return
    print(
        _stage_line(event.order, event.label, event.status.value),
        file=out,
        flush=True,
    )


def _print_outcome(out: TextIO, outcome: ResearchOutcome) -> None:
    """输出调研结果：阶段状态已随事件实时打印，此处只输出降级说明与报告。"""
    if outcome.notice:
        print(outcome.notice, file=out)
    print(outcome.text, file=out)


def run_cli(
    argv: Sequence[str] | None = None,
    *,
    stdin: TextIO | None = None,
    stdout: TextIO | None = None,
    stderr: TextIO | None = None,
    service: ResearchService | None = None,
) -> int:
    """运行命令行入口；返回进程退出码。"""
    out = stdout if stdout is not None else sys.stdout
    err = stderr if stderr is not None else sys.stderr
    source = stdin if stdin is not None else sys.stdin

    parser = _build_parser(err)
    try:
        args = parser.parse_args(list(argv) if argv is not None else None)
    except SystemExit as exit_error:
        code = exit_error.code
        return int(code) if isinstance(code, int) else 2

    try:
        scenario = validate_scenario(args.scenario)
    except InterfaceInputError as error:
        print(f"参数错误：{error}", file=err)
        return 2

    try:
        active_service = service if service is not None else ResearchService()
    except ConfigError as error:
        print(f"配置错误：{error}", file=err)
        return 2

    store = SessionStore()
    session = store.create()
    session.scenario = scenario

    print("选品调研 CLI（FR-017）", file=out)
    print(SESSION_NOTICE, SAMPLE_NOTICE, file=out)
    print(active_service.config.render(), file=out)

    interactive = False
    isatty = getattr(source, "isatty", None)
    if callable(isatty):
        try:
            interactive = bool(isatty())
        except (OSError, ValueError):
            interactive = False

    while True:
        if interactive:
            print(PROMPT, end="", file=out, flush=True)
        line = source.readline()
        if not line:
            break
        # 管道输入可能带 UTF-8 BOM（如 PowerShell 默认编码），剥离行首 BOM，
        # 避免首行命令被当成关键词执行。
        text = line.strip().lstrip("\ufeff").strip()
        if not text:
            continue

        if is_command(text):
            outcome = dispatch(
                text,
                store=store,
                session_id=session.session_id,
                service=active_service,
            )
            print(outcome.text, file=out)
            if outcome.exit_session:
                break
            continue

        try:
            result = active_service.run(
                text,
                scenario=session.scenario,
                on_event=lambda event: _print_stage(out, event),
            )
        except InterfaceInputError as error:
            print(f"输入错误：{error}", file=err)
            continue
        except Exception:  # noqa: BLE001 - 内部异常只给可读文案
            print("调研执行失败，请稍后重试或转人工处理。", file=err)
            continue

        _print_outcome(out, result)
        store.record(session.session_id, text, result)

    return 0


def main(argv: Sequence[str] | None = None) -> int:
    """进程入口：统一 UTF-8 输出后运行命令行。"""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            try:
                reconfigure(encoding="utf-8")
            except (ValueError, OSError):
                pass
    return run_cli(argv)


if __name__ == "__main__":  # pragma: no cover - 进程入口
    raise SystemExit(main())
