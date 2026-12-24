"""为 finance.basis 测试注入仓库 src 路径，并提供 FR-042 首批样例夹具。"""

import sys
from decimal import Decimal
from pathlib import Path

import pytest

SRC_DIR = Path(__file__).resolve().parents[3] / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from finance.basis import AmountField, ExchangeRate, FieldDefinition  # noqa: E402


@pytest.fixture
def first_batch_amounts():
    """ACC-027 首批样例的金额字段，各带来源系统。"""
    return [
        AmountField("标价销售", Decimal("1000"), "USD", "订单系统"),
        AmountField("折扣", Decimal("50"), "USD", "订单系统"),
        AmountField("退款", Decimal("100"), "USD", "订单系统"),
        AmountField("商品成本", Decimal("1400"), "CNY", "ERP"),
        AmountField("平台费", Decimal("120"), "USD", "平台结算"),
        AmountField("履约费", Decimal("80"), "USD", "履约系统"),
        AmountField("广告费", Decimal("150"), "USD", "广告系统"),
    ]


@pytest.fixture
def first_batch_definitions():
    """字段定义说明：管理费与头程未说明是否计入贡献利润，应标未知。"""
    return [
        FieldDefinition("管理费", "公司层面管理费用分摊"),
        FieldDefinition("头程", "头程海运运费"),
    ]


@pytest.fixture
def sample_rate():
    """带来源与日期的样例汇率（1 USD = 7 CNY）。"""
    return ExchangeRate(Decimal("7"), "订单保存汇率", "2026-09-01")
