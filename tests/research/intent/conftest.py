"""为 research.intent 测试注入仓库 src 路径，并隔离宿主调研环境变量。"""

import sys
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[3] / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from research.config import ENV_KEYS  # noqa: E402


@pytest.fixture(autouse=True)
def clean_research_env(monkeypatch):
    """清空调研配置与密钥变量，避免宿主环境或测试间相互污染。"""
    for key in ENV_KEYS:
        monkeypatch.delenv(key, raising=False)
    yield
