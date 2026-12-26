"""容器启动入口：先迁移本机数据库，再交给 gunicorn 提供服务。

容器内只监听容器网络地址，宿主机端口映射由 Compose 绑定到 127.0.0.1。
"""

from __future__ import annotations

import os
import secrets
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")

GUNICORN_ARGS = [
    "gunicorn",
    "config.wsgi:application",
    "--bind",
    os.environ.get("PLATFORM_BIND", "0.0.0.0:8000"),
    "--workers",
    os.environ.get("PLATFORM_WORKERS", "2"),
    "--access-logfile",
    "-",
    "--error-logfile",
    "-",
    "--timeout",
    "60",
]


def main() -> None:
    import django

    # 每次启动覆盖旧值。后续独立 worker 重建沿用同一个主进程的标识。
    os.environ["PLATFORM_SESSION_BOOT_ID"] = secrets.token_hex(32)
    django.setup()

    from django.core.management import call_command

    call_command("migrate", "--noinput", verbosity=1)
    os.execvp(GUNICORN_ARGS[0], GUNICORN_ARGS)


if __name__ == "__main__":
    main()
