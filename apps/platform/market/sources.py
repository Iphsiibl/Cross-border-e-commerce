"""FR-099 授权记录与离线响应解析。仅推进回放时钟，不建立连接或执行页面内容。"""
from datetime import date, datetime, timedelta
from decimal import Decimal
from html.parser import HTMLParser
import json
import re
from urllib.parse import urlsplit

from domains import PublicInputError

FIELDS = ("price", "currency", "product", "variant", "spec")
DATASETS = ("competitors", "trend", "reviews", "keywords", "quotes", "expenses")
METHODS = ("api", "page", "file", "manual")
IDENTITY = ("market", "keyword", "observed", "product", "variant", "spec", "currency")


def text(data, key, *, required=True):
    value = data.get(key, "")
    if not isinstance(value, str) or (required and not value.strip()) or "\x00" in value:
        raise ValueError(f"请核对 {key} 文本")
    value.encode()
    return value.strip()


def day(data, key):
    value = text(data, key)
    if date.fromisoformat(value).isoformat() != value:
        raise PublicInputError("日期须为 YYYY-MM-DD")
    return value


def number(data, key, minimum=1, maximum=None):
    value = data.get(key)
    if type(value) is not int or value < minimum or (maximum is not None and value > maximum):
        raise ValueError(f"请核对 {key} 整数范围")
    return value


def price(data, key="price", *, allow_zero=False):
    raw = data.get(key)
    if not isinstance(raw, (int, str)) or not re.fullmatch(r"[0-9]{1,16}(?:\.[0-9]{1,8})?", str(raw)):
        raise PublicInputError("价格须用十进制文本")
    if not allow_zero and Decimal(raw) <= 0:
        raise PublicInputError("价格须大于零")
    return str(raw)


def stamp(ctx):
    return dict(actor=ctx["actor"], username=ctx["username"], time=ctx["time"])


def record(state, group, id_):
    if type(id_) is not int or not 1 <= id_ <= len(state.get(group, [])):
        raise PublicInputError("未找到对应记录")
    return state[group][id_ - 1]


def _site(data):
    value = text(data, "site").lower()
    if (len(value) > 253 or not re.fullmatch(r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}", value)
            or value.endswith((".local", ".internal", ".localhost"))):
        raise PublicInputError("请填写已核准公开域名")
    return value


def _target(url, site):
    try:
        parts = urlsplit(url)
        return (parts.scheme == "https" and parts.netloc.lower() == site
                and not parts.query and not parts.fragment and "\\" not in url and not re.search(r"\s", url))
    except ValueError:
        return False


def permit(state, data, ctx):
    def options(key, allowed):
        raw = data.get(key)
        if not isinstance(raw, list) or not raw or any(item not in allowed for item in raw):
            raise PublicInputError("请核对许可范围")
        return list(dict.fromkeys(raw))

    flags = {k: data.get(k) for k in ("terms", "robots", "enabled")}
    if any(type(v) is not bool for v in flags.values()):
        raise PublicInputError("请明确许可开关")
    if data.get("purpose") != "选品调研" or data.get("retention") != "仅标准字段":
        raise PublicInputError("仅支持选品调研、仅留存标准字段")
    item = dict(id=len(state.get("permits", [])) + 1, site=_site(data), market="US",
                evidence=text(data, "evidence"), purpose=data["purpose"], retention=data["retention"],
                expires=day(data, "expires"), methods=options("methods", METHODS),
                fields=options("fields", FIELDS + DATASETS), interval=number(data, "interval", 1, 86400),
                timeout=number(data, "timeout", 1, 300), retries=number(data, "retries", 0, 5),
                **flags, **stamp(ctx))
    state.setdefault("permits", []).append(item)


def authorized(state, data, ctx, method, fields):
    site = _site(data)
    latest = next((p for p in reversed(state.get("permits", [])) if p["site"] == site), None)
    if (not latest or not all(latest[k] for k in ("enabled", "terms", "robots"))
            or latest["expires"] < ctx["time"][:10] or method not in latest["methods"]
            or not set(fields).issubset(latest["fields"])):
        raise PermissionError
    return latest


def _unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise PublicInputError("不能有重复字段")
    return result


class _Page(HTMLParser):
    """只解析单个 Product 的结构化报价，复杂变体保留给人工核对。"""

    def __init__(self):
        super().__init__()
        self.active = False
        self.products = []

    def handle_starttag(self, tag, attrs):
        self.active = tag == "script" and dict(attrs).get("type") == "application/ld+json"

    def handle_data(self, data):
        if self.active:
            self.products.append(json.loads(data, object_pairs_hook=_unique, parse_float=str))

    def handle_endtag(self, tag):
        self.active = False

    def read(self, raw):
        self.feed(raw)
        self.close()
        product, = self.products
        if product["@type"] != "Product" or "hasVariant" in product or "isVariantOf" in product:
            raise PublicInputError("请核对商品变体")
        offer = product["offers"]
        return dict(product=product["sku"], variant=product["color"], spec=product["size"],
                    price=offer["price"], currency=offer["priceCurrency"])


def _parse(body, method):
    value = (_Page().read(body) if method == "page"
             else json.loads(body, object_pairs_hook=_unique, parse_float=str))
    rows = value if isinstance(value, list) else [value]
    result = []
    for row in rows:
        if not isinstance(row, dict) or set(row) != set(FIELDS):
            raise PublicInputError("字段缺失或变化")
        item = {key: text(row, key) for key in FIELDS if key != "price"}
        if not re.fullmatch("[A-Z]{3}", item["currency"]):
            raise PublicInputError("缺少币种")
        result.append(item | {"price": price(row)})
    if not result:
        raise PublicInputError("空批次")
    return result


def _replay(batch, responses, permit, clock):
    """按来源串行消费给定响应。429 延迟写入下一次可用时间，重试预算也限制跳转。"""
    site, method = batch["site"], batch["method"]
    now = datetime.fromisoformat(batch["time"])
    next_at = max(now, datetime.fromisoformat(clock.get(site, batch["time"])))
    for reply in responses[:1 + permit["retries"]]:
        if not isinstance(reply, dict):
            raise PublicInputError("请核对回放响应")
        if next_at.date().isoformat() > permit["expires"]:
            return "denied", "回放时许可已到期", []
        now = next_at
        status = number(reply, "status", 100, 599)
        delay = number(reply, "retry_after", 0, 86400) if status == 429 and "retry_after" in reply else 0
        wait = max(permit["interval"], delay)
        next_at = now + timedelta(seconds=wait)
        batch["attempts"] += 1
        batch["waits"].append(wait)
        batch["attempt_times"].append(now.isoformat())
        clock[site] = next_at.isoformat()
        body = reply.get("body", "")
        if not isinstance(body, str):
            return "isolated", "响应格式变化", []
        if status in (401, 403, 407, 451) or re.search(r"captcha|verify you are human|验证码|人机验证", body, re.I):
            return "denied", "访问被拒或遇到验证页，已停止", []
        if status == 429:
            continue
        if status in (301, 302, 303, 307, 308):
            location = reply.get("location")
            if not isinstance(location, str) or not _target(location, site):
                return "denied", "跳转目标未获授权，已停止", []
            batch["url"] = location
            continue
        elapsed = number(reply, "elapsed", 0) if "elapsed" in reply else 0
        if status in (408, 504) or elapsed > permit["timeout"]:
            return "isolated", "回放超时", []
        if status != 200:
            return "isolated", "来源响应异常", []
        try:
            return "accepted", "", _parse(body, method)
        except (ValueError, KeyError, TypeError, RecursionError, AssertionError):
            return "isolated", "空页、价格币种缺失、变体混淆或字段变化", []
    return ("limited", "限流，已停止重试", []) if status == 429 else ("isolated", "跳转未完成", [])


def _identity(row):
    return tuple(row[key] for key in IDENTITY)


def _conflicts(state, rows, ctx):
    for identity in dict.fromkeys(map(_identity, rows)):
        comparable = [r for r in state["records"] if _identity(r) == identity]
        if len({Decimal(r["price"]) for r in comparable}) < 2:
            continue
        refs = [r["id"] for r in comparable]
        conflicts = state.setdefault("conflicts", [])
        prior = next((c for c in reversed(conflicts) if c["refs"][0] == refs[0]), None)
        if prior and prior["status"] == "pending":
            prior["refs"] = refs
            continue
        conflicts.append(dict(id=len(conflicts) + 1, refs=refs, field="price", status="pending",
                              record_id=None, reason="", **stamp(ctx)))
        state.setdefault("alerts", []).append(dict(site=rows[0]["site"], message="同口径价格冲突待核", time=ctx["time"]))


def collect(state, data, ctx):
    method = text(data, "method")
    permit = authorized(state, data, ctx, method, FIELDS)
    site = permit["site"]
    url = text(data, "url")
    if not _target(url, site):
        raise PermissionError
    responses = data.get("responses")
    if not isinstance(responses, list) or not responses:
        raise PublicInputError("请提供离线回放响应")
    keyword = text(data, "keyword")
    latest = max((r["observed"] for r in state.get("records", [])
                  if r["site"] == site and r["keyword"] == keyword), default=None)
    batch = dict(id=len(state.get("batches", [])) + 1, market="US", site=site, url=url,
                 permit_id=permit["id"], method=method, keyword=keyword, observed=day(data, "observed"),
                 origin=text(data, "origin"), rating=text(data, "rating", required=False),
                 reason=text(data, "reason", required=False), parser="offline_us_v1", **stamp(ctx))
    meta = dict(batch, batch_id=batch["id"], pending=not (batch["rating"] and batch["reason"]))
    batch.update(refs=[], attempts=0, waits=[], attempt_times=[], last_observed=latest)
    clock = state.get("clock", {}).copy()
    status, reason, rows = _replay(batch, responses, permit, clock)
    batch.update(status=status, reason=reason)
    if status == "accepted":
        records = state.setdefault("records", [])
        accepted = []
        for row in rows:
            item = meta | row | dict(id=len(records) + 1, url=batch["url"])
            batch["refs"].append(item["id"])
            records.append(item)
            accepted.append(item)
        _conflicts(state, accepted, ctx)
    else:
        state.setdefault("alerts", []).append(dict(site=site, message=reason, time=ctx["time"], batch_id=batch["id"]))
    state.setdefault("batches", []).append(batch)
    state["clock"] = clock


def resolve(state, data, ctx):
    conflict = record(state, "conflicts", data.get("conflict_id"))
    chosen = record(state, "records", data.get("record_id"))
    if conflict["status"] != "pending" or chosen["id"] not in conflict["refs"] or chosen["pending"]:
        raise PublicInputError("请选择待核冲突中评级依据齐全的记录")
    authorized(state, chosen, ctx, chosen["method"], FIELDS)
    conflict.update(status="resolved", record_id=chosen["id"], reason=text(data, "reason"), **stamp(ctx))


def evidence(state, scope, ctx):
    rows = [r for r in state.get("records", []) if _identity(r) == _identity(scope)]
    refs = [r["id"] for r in rows]
    conflict = next((c for c in reversed(state.get("conflicts", [])) if c["refs"][0] in refs), None)
    eligible = []
    for row in rows:
        if row["pending"]:
            continue
        try:
            authorized(state, row, ctx, row["method"], FIELDS)
        except PermissionError:
            continue
        eligible.append(row)
    chosen = next((r for r in eligible if not conflict or r["id"] == conflict["record_id"]), None)
    return dict(refs=refs, evidence_count=len({r["origin"] for r in eligible}),
                pending=bool(rows and not chosen), price=chosen["price"] if chosen else None,
                conflict_id=conflict["id"] if conflict else None)
