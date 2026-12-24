"""把仓库的 src 目录加入 sys.path，使测试可以直接导入 supply 包（PEP 420 命名空间布局）。"""

from __future__ import annotations

import sys
from pathlib import Path

SRC_DIR = Path(__file__).resolve().parents[3] / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))
