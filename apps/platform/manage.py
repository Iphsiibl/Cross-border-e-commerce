#!/usr/bin/env python
"""Django 命令入口。

用法：python apps/platform/manage.py <command>
"""

from __future__ import annotations

import os
import sys
from pathlib import Path


def main() -> None:
    platform_dir = str(Path(__file__).resolve().parent)
    if platform_dir not in sys.path:
        sys.path.insert(0, platform_dir)
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
    try:
        from django.core.management import execute_from_command_line
    except ImportError as exc:  # pragma: no cover - 环境缺失提示
        raise ImportError(
            "无法导入 Django，请先安装 apps/platform/requirements.txt 中的依赖。"
        ) from exc
    execute_from_command_line(sys.argv)


if __name__ == "__main__":
    main()
