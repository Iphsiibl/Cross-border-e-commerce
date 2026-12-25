"""T-206 / FR-010 利润测算测试辅助：可追溯的 US 费率表与请求构造。"""

from __future__ import annotations

from research.margin import FbaFeeEntry, FbaFeeTable

EFFECTIVE_FROM = "2026-01-01"
EFFECTIVE_TO = "2026-12-31"
EFFECTIVE_ON = "2026-06-01"
CATEGORY = "家居厨房"


def us_fee_table() -> FbaFeeTable:
    """带站点、类目、尺寸档与生效期标记的离线条率表。"""
    return FbaFeeTable(
        version="us-fba-2026.1",
        source="财务离线条率表示例",
        entries=(
            FbaFeeEntry(
                site="US",
                category=CATEGORY,
                size_tier="小号标准",
                effective_from=EFFECTIVE_FROM,
                effective_to=EFFECTIVE_TO,
                fulfillment_fee="3.22",
            ),
            FbaFeeEntry(
                site="US",
                category=CATEGORY,
                size_tier="大号标准",
                effective_from=EFFECTIVE_FROM,
                effective_to=EFFECTIVE_TO,
                fulfillment_fee="5.68",
            ),
        ),
    )


def base_request(**overrides: object) -> dict[str, object]:
    """ACC-005 同口径的基础请求：可逐项覆盖。"""
    request: dict[str, object] = {
        "price": "29.99",
        "cost": "8.50",
        "size_tier": "小号标准",
        "category": CATEGORY,
        "site": "US",
        "shipping_fee": "0",
        "tax_rate": "0",
        "effective_on": EFFECTIVE_ON,
        "fee_table": us_fee_table(),
        "example": False,
    }
    request.update(overrides)
    return request
