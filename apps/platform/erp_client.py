"""S-002 限定只读客户端。调用方先复核本机、来源双方的店仓授权。"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, DecimalException
from http.client import HTTPException, HTTPSConnection
import json
import ssl
from urllib.parse import urlencode

_BASE = "/lingxing-erp/api/"
_FIELDS = frozenset((
    "id", "order_sn", "platform_order_sn", "store_name", "shipping_warehouse", "site",
    "order_time", "status", "status_text", "refund_status", "currency", "fulfillment_status",
))
_MAX = 8 * 1024 * 1024


class Rejected(Exception):
    def __init__(self, code: str, status: int | None = None):
        super().__init__(code)
        self.code = code
        self.status = status


@dataclass(frozen=True)
class OrderPage:
    items: tuple[dict, ...]
    total: int


def _unique_fields(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise Rejected("format")
    return obj


def _nonfinite(_):
    raise Rejected("format")


def _request(method, path, *, headers, body=None):
    # 固定目标，标准 HTTPS 证书验证。无代理、跳转、自动重试或回退身份。
    try:
        client = HTTPSConnection("47.107.76.124", timeout=10, context=ssl.create_default_context())
        try:
            client.request(method, _BASE + path, body=body, headers=headers)
            response = client.getresponse()
            if response.status != 200:
                raise Rejected("denied" if response.status in (401, 403) else "http", response.status)
            raw = response.read(_MAX + 1)
            if len(raw) > _MAX:
                raise Rejected("size")
            payload = json.loads(raw, parse_float=Decimal, parse_constant=_nonfinite,
                                 object_pairs_hook=_unique_fields)
            if not isinstance(payload, dict):
                raise Rejected("format")
            return payload
        finally:
            client.close()
    except ssl.SSLCertVerificationError:
        raise Rejected("certificate") from None
    except (HTTPException, OSError):
        raise Rejected("connection") from None
    except (ValueError, TypeError, RecursionError, DecimalException):
        raise Rejected("format") from None


def _text(value) -> bool:
    return isinstance(value, str) and bool(value.strip()) and not any(ord(c) < 32 for c in value)


def authenticate(app_id: str, app_secret: str) -> str:
    if not _text(app_id) or not _text(app_secret):
        raise Rejected("credentials")
    result = _request("POST", "auth-server/oauth/access-token",
                      headers={"Content-Type": "application/json"},
                      body=json.dumps({"appId": app_id, "appSecret": app_secret}).encode())
    data = result.get("data")
    if not isinstance(data, dict) or not _text(data.get("access_token")):
        raise Rejected("denied")
    return data["access_token"]


def orders(token: str, *, store: str, warehouse: str, start: date, end: date,
           limit: int = 200, offset: int = 0) -> OrderPage:
    if (not all(map(_text, (token, store, warehouse)))
            or type(start) is not date or type(end) is not date or start > end
            or type(limit) is not int or not 1 <= limit <= 200
            or type(offset) is not int or offset < 0):
        raise Rejected("range")
    query = urlencode(dict(store_name=store, shipping_warehouse=warehouse, view="full",
                           date_from=start.isoformat(), date_to=end.isoformat(), limit=limit, offset=offset))
    payload = _request("GET", "v1/sales-orders?" + query, headers={"Authorization": "Bearer " + token})
    items, total = payload.get("items"), payload.get("total")
    if not isinstance(items, list) or len(items) > limit or type(total) is not int or total < len(items):
        raise Rejected("format")
    rows = []
    for item in items:
        if (not isinstance(item, dict) or item.get("store_name") != store
                or item.get("shipping_warehouse") != warehouse):
            raise Rejected("scope")
        if not _text(item.get("order_sn")):
            raise Rejected("format")
        # 保留源端订单日。没有日期的行不能用来证明账期完整性。
        if item.get("order_time") is not None:
            try:
                day = datetime.fromisoformat(item["order_time"]).date()
            except (TypeError, ValueError):
                raise Rejected("format") from None
            if not start <= day <= end:
                raise Rejected("scope")
        rows.append({k: v for k, v in item.items() if k in _FIELDS and type(v) in (str, int)})
    return OrderPage(tuple(rows), total)
