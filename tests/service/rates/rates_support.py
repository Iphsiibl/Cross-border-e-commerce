"""T-503 退货率与样本可信度测试辅助：构造样例与窗口夹具（脱敏数据）。

统一采用 2026 年 9 月观察窗口与 30 天试行退货期：
- 履约窗口 2026-09-01 至 2026-09-30 结束日加 30 天为 2026-10-30，
  观察截点取 2026-10-30 即视为「适用退货期已满」，2026-10-29 为未满。
- ACC-505 的错位窗口为履约 2026-09-15 至 2026-10-14。
"""

from __future__ import annotations

from datetime import date

from service.rates import ReturnRateRequest, TimeWindow

SEP_2026 = TimeWindow(date(2026, 9, 1), date(2026, 9, 30))
SHIFTED_FULFILLMENT = TimeWindow(date(2026, 9, 15), date(2026, 10, 14))

RETURN_PERIOD_DAYS = 30
MATURE_CUTOFF = date(2026, 10, 30)
IMMATURE_CUTOFF = date(2026, 10, 29)


def _request(**overrides) -> ReturnRateRequest:
    kwargs = {
        "returned_qty": 10,
        "fulfilled_qty": 200,
        "return_window": SEP_2026,
        "fulfillment_window": SEP_2026,
        "return_period_days": RETURN_PERIOD_DAYS,
        "observation_cutoff": MATURE_CUTOFF,
        "sku": "SKU-A",
        "style": "STYLE-A",
        "size": "M",
        "batch": "BATCH-01",
        "site": "US",
    }
    kwargs.update(overrides)
    return ReturnRateRequest(**kwargs)


def jia_request(**overrides) -> ReturnRateRequest:
    """ACC-037 甲：退货 10、履约 200、窗口一致、退货期已满。"""
    values = {"returned_qty": 10, "fulfilled_qty": 200}
    values.update(overrides)
    return _request(**values)


def yi_request(**overrides) -> ReturnRateRequest:
    """ACC-037 乙：退货 10、履约 20、窗口一致、退货期已满（样本不足 30）。"""
    values = {"returned_qty": 10, "fulfilled_qty": 20}
    values.update(overrides)
    return _request(**values)


def bing_request(**overrides) -> ReturnRateRequest:
    """ACC-037 丙：退货 10、履约缺失、窗口一致。"""
    values = {"returned_qty": 10, "fulfilled_qty": None}
    values.update(overrides)
    return _request(**values)
