"""把仓库 src 目录加入 sys.path，使测试可以导入 finance.precision。"""

import sys
from pathlib import Path

SRC = Path(__file__).resolve().parents[3] / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))
