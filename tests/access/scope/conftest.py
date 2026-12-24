"""让测试可以从仓库根导入 src.access.scope（仓库未使用 pyproject 打包）。"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# 同目录的共享测试替身（support.py）按普通模块导入。
HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
