"""本机平台测试的共享常量与夹具工具。

单独成模块，避免在整仓回归时与其他目录的 conftest.py 发生同名导入冲突。
本模块同时负责把 apps/platform 加入 sys.path 并初始化 Django，
保证任何导入顺序下测试都能拿到已配置好的 settings。
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

REPO_DIR = Path(__file__).resolve().parents[2]
PLATFORM_DIR = REPO_DIR / "apps" / "platform"
if str(PLATFORM_DIR) not in sys.path:
    sys.path.insert(0, str(PLATFORM_DIR))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")

import django  # noqa: E402

django.setup()

from django.conf import settings  # noqa: E402

# 应用自身配置的可访问主机：只允许本机回环地址。
CONFIGURED_ALLOWED_HOSTS = tuple(settings.ALLOWED_HOSTS)

if "testserver" not in settings.ALLOWED_HOSTS:
    settings.ALLOWED_HOSTS = [*settings.ALLOWED_HOSTS, "testserver"]

ADMIN_USERNAME = "admin"
ADMIN_PASSWORD = "Admin-Local-2026"
SESSION_COOKIE = "platform_sessionid"


def setup_payload(
    username: str = ADMIN_USERNAME,
    password: str = ADMIN_PASSWORD,
    workspace_kind: str = "demo",
) -> dict:
    """首次创建本地管理员的请求体。"""
    return {"username": username, "password": password, "workspace_kind": workspace_kind}


def login_payload(
    username: str = ADMIN_USERNAME,
    password: str = ADMIN_PASSWORD,
) -> dict:
    """本地口令登录的请求体。"""
    return {"username": username, "password": password}
