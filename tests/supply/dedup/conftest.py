"""把仓库的 src 目录加入 sys.path，使测试可以直接导入 supply 与 access 包。"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

SRC_DIR = Path(__file__).resolve().parents[3] / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from access.scope import ErpAuthorization, ErpRegistry
from supply.dedup import DraftStore


@pytest.fixture
def draft_store_factory():
    stores = {"US-FC", "EU-FC", "SCOPE_TEST_SECRET"}
    registry = ErpRegistry({
        identity_id: ErpAuthorization(stores)
        for identity_id in ("planner-1", "buyer-1", "viewer-1")
    })
    return lambda: DraftStore(erp_registry=registry)
