"""为 finance.bridge 测试注入仓库 src 路径，并提供首批样例夹具。"""

import sys
from pathlib import Path

import pytest

SRC_DIR = Path(__file__).resolve().parents[3] / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from finance.basis import AmountField, ExchangeRate, FieldDefinition  # noqa: E402


def _amounts(cost: str, currency: str | None, received: str | None = None):
    items = [
        AmountField("标价销售", "1000", "USD", "订单系统"),
        AmountField("折扣", "50", "USD", "订单系统"),
        AmountField("退款", "100", "USD", "订单系统"),
        AmountField("商品成本", cost, currency, "ERP"),
        AmountField("平台费", "120", "USD", "平台结算"),
        AmountField("履约费", "80", "USD", "履约系统"),
        AmountField("广告费", "150", "USD", "广告系统"),
    ]
    if received is not None:
        items.append(AmountField("已收款", received, "USD", "支付网关"))
    return items


@pytest.fixture
def sample_rate():
    """订单保存的历史汇率：1 USD = 7 CNY。"""
    return ExchangeRate("7", "订单保存汇率", "2026-09-01")


@pytest.fixture
def cny_amounts():
    """首批样例：商品成本 1400 CNY。"""
    return _amounts("1400", "CNY")


@pytest.fixture
def usd_amounts():
    """ACC-028 样例：商品成本 200 USD。"""
    return _amounts("200", "USD")


@pytest.fixture
def erp_amounts():
    """ERP 对照样例：已收款 950 USD，商品成本 200 USD。"""
    return _amounts("200", "USD", received="950")


@pytest.fixture
def first_batch_definitions():
    """字段定义：管理费与头程未说明是否计入。"""
    return [
        FieldDefinition("管理费", "公司层面管理费用分摊"),
        FieldDefinition("头程", "头程海运运费"),
    ]
