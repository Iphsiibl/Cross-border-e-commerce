"""本机平台测试夹具。

共享常量与 Django 初始化放在 platform_helpers.py，避免整仓回归时
与其他目录的 conftest.py 出现同名导入冲突。
"""

from __future__ import annotations

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from platform_helpers import (  # noqa: E402,F401
    ADMIN_PASSWORD,
    ADMIN_USERNAME,
    CONFIGURED_ALLOWED_HOSTS,
    REPO_DIR,
    SESSION_COOKIE,
    login_payload,
    setup_payload,
)
