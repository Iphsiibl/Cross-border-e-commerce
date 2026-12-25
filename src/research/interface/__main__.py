"""T-210 / FR-017 本机 Web 服务启动入口。

用法（仓库根目录执行，PYTHONPATH 指向 src）::

    python -m research.interface [--host 127.0.0.1] [--port 8765]
                                [--stage-delay-ms 300]

- 只监听回环地址，单进程处理请求，关闭调试与自动重载；
- ``--stage-delay-ms`` 只用于演示与验证流式阶段状态，默认 0（不延迟）；
- 不写业务数据；进程退出后内存中的会话状态即失效（Q-027）。
"""

from __future__ import annotations

import argparse
import sys
import time

from research.config import ConfigError

from .web import ResearchWebServer


def main(argv: list[str] | None = None) -> int:
    """启动本机 Web 服务并阻塞运行。"""
    parser = argparse.ArgumentParser(
        prog="python -m research.interface",
        description="选品调研本机 Web 服务（只读展示，不产生外部写入）",
    )
    parser.add_argument("--host", default="127.0.0.1", help="监听地址，仅允许回环地址")
    parser.add_argument("--port", type=int, default=8765, help="监听端口，0 表示自动分配")
    parser.add_argument(
        "--stage-delay-ms",
        type=int,
        default=0,
        help="阶段之间的演示间隔（毫秒），便于观察流式状态",
    )
    args = parser.parse_args(argv)

    try:
        server = ResearchWebServer(
            host=args.host,
            port=args.port,
            stage_delay_seconds=max(args.stage_delay_ms, 0) / 1000.0,
        )
    except ConfigError as error:
        print(f"配置错误：{error}", file=sys.stderr)
        return 2
    except ValueError as error:
        print(f"启动参数错误：{error}", file=sys.stderr)
        return 2

    print(f"选品调研 Web 已启动：{server.url}", file=sys.stdout, flush=True)
    print("按 Ctrl+C 结束服务。", file=sys.stdout, flush=True)
    server.start()
    try:
        while server.is_running:
            time.sleep(0.5)
    except KeyboardInterrupt:
        print("\n服务已停止。", file=sys.stdout)
    finally:
        server.stop()
    return 0


if __name__ == "__main__":  # pragma: no cover - 进程入口
    raise SystemExit(main())
