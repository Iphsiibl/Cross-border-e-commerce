"""只读订单来源。调用方按任务所属成员逐页重验店仓，凭据只在本次请求中使用。"""
from datetime import date

from django.conf import settings

import erp_client

SCENARIOS = ("normal", "repeat", "refund", "renamed", "rate", "drift")
REPLAY_SCOPE = ("US-01", "REPLAY")
_REPLAY_DAY = date(2026, 11, 10)
_CATEGORIES = ("refund", "cancelled", "exception", "other", "normal")


def _order(number: int, late_refund: bool) -> dict:
    status = "refund" if late_refund else _CATEGORIES[(number - 1) % len(_CATEGORIES)]
    return {
        "order_sn": f"R{number:04d}", "order_time": _REPLAY_DAY.isoformat(),
        "store_name": REPLAY_SCOPE[0], "shipping_warehouse": REPLAY_SCOPE[1],
        "status": status, "refund_status": "refunded" if status == "refund" else "none",
    }


def _replay(start, end, scenario, offset, limit, attempt):
    if not start <= _REPLAY_DAY <= end:
        return erp_client.OrderPage((), 0)
    if offset >= 50 and scenario == "renamed":
        raise erp_client.Rejected("format")
    if offset == 50 and scenario == "rate" and attempt == 0:
        raise erp_client.Rejected("http", 429)
    total = 201 if offset >= 50 and scenario == "drift" else 200
    # 第二页重放一行；检查点按已处理的不同订单数推进，下一页从第 100 单接续。
    overlap = offset == 50 and scenario in ("repeat", "refund")
    first = offset if overlap else offset + 1
    rows = tuple(_order(i, overlap and i == 50 and scenario == "refund")
                 for i in range(first, min(total + 1, first + limit)))
    return erp_client.OrderPage(rows, total)


def _token(shop, warehouse, start, end):
    # 仅信任本机显式安装的范围授权提供者；不接收 Web 令牌、账号或可配置请求地址。
    provider = getattr(settings, "PLATFORM_ERP_TOKEN_PROVIDER", None)
    if not callable(provider):
        raise erp_client.Rejected("unavailable")
    try:
        token = provider(shop=shop, warehouse=warehouse, start=start, end=end)
    except Exception:
        raise erp_client.Rejected("denied", 403) from None
    if not isinstance(token, str) or not token.strip():
        raise erp_client.Rejected("denied", 403)
    return token


def read_page(*, source: str, shop: str, warehouse: str, start: date, end: date, scenario: str,
              offset: int, limit: int, attempt: int) -> erp_client.OrderPage:
    if (not all(isinstance(v, str) and v.strip() and v.isprintable() for v in (shop, warehouse))
            or type(start) is not date or type(end) is not date or start > end
            or type(offset) is not int or offset < 0 or type(attempt) is not int or attempt < 0
            or type(limit) is not int or not 1 <= limit <= 200 or scenario not in SCENARIOS):
        raise erp_client.Rejected("range")
    if source == "replay" and (shop, warehouse) == REPLAY_SCOPE:
        return _replay(start, end, scenario, offset, limit, attempt)
    if source != "erp" or scenario != "normal":
        raise erp_client.Rejected("scope")
    token = _token(shop, warehouse, start, end)
    return erp_client.orders(token, store=shop, warehouse=warehouse, start=start, end=end,
                             limit=limit, offset=offset)
