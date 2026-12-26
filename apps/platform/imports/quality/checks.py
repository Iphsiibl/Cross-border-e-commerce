"""FR-096 对已授权范围的同一批标准值做只读检查，既不选定来源，也不改写输入。"""
from __future__ import annotations

from collections import Counter, defaultdict

from finance.match import MATCH_KEY_FIELDS

from ..files import FIELDS
from ..preview import _OPTIONAL, _month, _standard


def _fields(row, period, report):
    """复用导入层的主单位、日期与可选字段规则，不回显预检的原始列名和错误正文。"""
    kind = row["kind"]
    values = row["values"]
    normalized = {}
    if row.get("errors") or row.get("status") == "error":
        report("abnormal", "record_id", "预检未通过，请核对原文件和字段映射。")
    elif row.get("status") == "conflict":
        report("abnormal", "record_id", "已有明细与候选记录冲突，请核对来源及依据。")
    for field in FIELDS[kind]:
        value = values.get(field, row.get("record_id") if field == "record_id" else None)
        empty = value is None or (isinstance(value, str) and not value.strip())
        if field in (row.get("missing") or ()) or (empty and field not in _OPTIONAL.get(kind, ())):
            report("missing", field, "缺少标准字段，请补充来源数据。")
        elif empty and field == "rate_version":
            report("missing", field, "费率版本未提供，差异原因待核对。")
        if empty:
            continue
        try:
            if not isinstance(value, str) or "\x00" in value:
                raise ValueError
            text = _standard(field, value, "major")
            if kind == "actual" and field == "amount" and text.startswith("-"):
                raise ValueError
            if (field == "expected_amount" and values.get("transaction_type") == "退款"
                    and text != "0" and not text.startswith("-")):
                raise ValueError
        except ValueError:
            report("abnormal", field, "格式或取值不符合导入约定。")
            continue
        if field in ("transaction_date", "rate_date", "period") and text[:7] != period:
            report("expired", field, "适用日期或明细账期与所选账期不符。")
        normalized[field] = text
    return normalized


def check(rows: list[dict], *, period: str) -> list[dict]:
    """输入按同一工作区的有效版本选取。原交易期可跨月，不按扫描日推断有效期限。"""
    if not isinstance(period, str) or not _month(period):
        raise ValueError("请选择有效账期 YYYY-MM。")

    issues = []
    seen = defaultdict(set)
    orders = defaultdict(list)
    numbers = set()
    rates = defaultdict(set)
    evidenced_rates = set()
    pairs = Counter()
    groups = Counter()
    records = []
    for row in rows:
        if row.get("status") == "linked":
            continue
        kind = row["kind"]
        rid = row.get("record_id") or row["values"].get("record_id") or ""

        def report(problem, field, detail, *, kind=kind, rid=rid):
            issues.append({"type": problem, "kind": kind, "record_id": rid, "field": field, "detail": detail})

        values = _fields(row, period, report)
        shop, order = values.get("shop"), values.get("order_no")
        key = (shop, row.get("source"), kind, rid)
        content = tuple(values.items())
        if row.get("status") == "duplicate" or (all(key) and content in seen[key]):
            report("duplicate", "record_id", "同一来源记录已存在，请避免重复采用。")
            continue
        if all(key):
            if seen[key]:
                report("abnormal", "record_id", "同一来源记录号内容不同，请核对更正依据。")
            seen[key].add(content)
        if not shop:
            continue
        records.append((kind, values, report))
        if kind == "orders" and order:
            numbers.add((shop, order))
            if values.get("line_no"):
                orders[shop, order, values["line_no"]].append(values.get("transaction_date"))
        elif kind == "rates" and values.get("rate_date") and values.get("direction") and values.get("rate"):
            rate_key = shop, values["rate_date"], values["direction"]
            rates[rate_key].add(values["rate"])
            if values.get("rate_source") and values.get("rate_version"):
                evidenced_rates.add(rate_key)
        elif kind in ("expected", "actual"):
            group = (shop, *(values.get(k) for k in MATCH_KEY_FIELDS))
            groups[kind, group] += 1
            pairs[kind, group, values.get("detail_id")] += 1

    for kind, values, report in records:
        shop, order = values["shop"], values.get("order_no")
        if kind == "rates":
            if len(rates[shop, values.get("rate_date"), values.get("direction")]) > 1:
                report("abnormal", "rate", "同日同方向汇率冲突，请并列核对。")
        elif kind == "fees":
            days = orders[shop, order, values.get("line_no")]
            if len(days) != 1:
                report("unlinked", "line_no", "未找到唯一的同店订单行。")
            elif values.get("currency") == "CNY":
                rate_key = shop, days[0], "USD/CNY"
                if rate_key not in evidenced_rates or len(rates[rate_key]) != 1:
                    report("unlinked", "rate_date", "交易日没有唯一且来源、版本齐备的历史汇率。")
        elif kind in ("expected", "actual"):
            if (shop, order) not in numbers:
                report("unlinked", "order_no", "未找到同店订单。")
            # FR-048 同键多行时须有双方唯一的共同明细号；单行对单行可同时不填。
            group = (shop, *(values.get(k) for k in MATCH_KEY_FIELDS))
            detail = values.get("detail_id")
            if not all(group) or any(
                pairs[side, group, detail] != 1 or (not detail and groups[side, group] != 1)
                for side in ("expected", "actual")
            ):
                report("unlinked", "detail_id", "预期和实际结算明细无法唯一关联。")
    return issues
