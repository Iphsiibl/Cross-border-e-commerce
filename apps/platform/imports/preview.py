"""FR-095 只读预检。调用方先在服务端核验财务身份、来源和所选店铺。

作用域、演示来源标记和当前记录均须来自可信入口，不能由文件或客户端授予。
预览不构成写入许可。确认入口须重验文件、用户权限、来源、映射和版本。
"""
from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, replace
from datetime import date
import re
from typing import Literal

from finance.basis.model import fmt_rate, to_decimal, to_rate
from finance.precision import parse_text

from .files import FIELDS, FileError, SourceRow, read_rows


Values = dict[str, str | None]
Status = Literal["new", "duplicate", "conflict", "incomplete", "error"]
_MONEY = {"sales", "discount", "refund", "received", "amount", "expected_amount"}
# 这些列仍须存在。未提供可选证据时保留空值，不推断实收或费率。
_OPTIONAL = {"orders": {"asin", "received"}, "expected": {"rate_version", "basis"},
             "actual": {"rate_version", "basis"}}
_DETAIL = {
    "orders": ("order_no", "line_no"),
    "fees": ("order_no", "line_no", "fee_type"),
    "rates": ("rate_date", "direction"),
    "expected": ("period", "order_no", "transaction_type", "currency", "detail_id"),
    "actual": ("period", "order_no", "transaction_type", "currency", "detail_id"),
}


@dataclass(frozen=True)
class Scope:
    workspace: str
    shop: str
    demo: bool


@dataclass(frozen=True)
class KnownRecord:
    """一条当前版本。values 为主单位标准字段，含 shop 和 record_id。"""
    workspace: str
    source: str
    kind: str
    values: Values


@dataclass(frozen=True)
class PreviewRow:
    line: int
    raw: Values
    values: Values
    status: Status
    errors: tuple[str, ...] = ()
    missing: tuple[str, ...] = ()
    reason: str = ""
    matches: tuple[KnownRecord, ...] = ()


@dataclass(frozen=True)
class Preview:
    rows: tuple[PreviewRow, ...]

    @property
    def counts(self) -> dict[str, int]:
        counts = Counter(r.status for r in self.rows)
        return {s: counts[s] for s in ("new", "duplicate", "conflict", "incomplete", "error")}

    @property
    def blocked(self) -> bool:
        return any(row.status in {"error", "conflict"} for row in self.rows)


def _month(text: str) -> bool:
    return bool(re.fullmatch(r"[0-9]{4}-(0[1-9]|1[0-2])", text)) and not text.startswith("0000")


def _standard(field: str, text: str, unit: str) -> str:
    if field == "quantity":
        # 只校验普通十进制语法。数量保留原文，不套用分币、金额位数或符号约束。
        parse_text(text)
        return text
    if field in _MONEY:
        if unit == "cents":
            if not re.fullmatch(r"-?[0-9]+", text):
                raise ValueError("分币必须为整数")
            value = to_decimal(int(text))
        else:
            value = to_decimal(text)
        # 仅规范十进制文本，不做展示舍入。
        return fmt_rate(value)
    if field == "rate":
        rate = to_rate(text)
        if rate <= 0:
            raise ValueError("汇率应为正数")
        return fmt_rate(rate)
    if field in {"transaction_date", "rate_date"}:
        if date.fromisoformat(text).isoformat() != text:
            raise ValueError("日期格式应为 YYYY-MM-DD")
    if field in {"period", "original_period", "settlement_period"} and not _month(text):
        raise ValueError("账期格式应为 YYYY-MM")
    if field == "sign_semantics" and text not in {"收", "扣"}:
        raise ValueError("收扣方向不明")
    if field == "currency" and not re.fullmatch("[A-Z]{3}", text):
        raise ValueError("币种无效")
    if field == "direction" and text != "USD/CNY":
        raise ValueError("仅支持 1 USD 对应多少 CNY")
    return text


def _validate(row: SourceRow, scope: Scope, kind: str, period: str,
              mapping: Mapping[str, str | None], units: Mapping[str, str]) -> PreviewRow:
    # 原始行同样需要留痕，忽略列中也不能含 PostgreSQL 不支持的 NUL。
    if any("\x00" in key or "\x00" in (value or "") for key, value in row.values.items()):
        return PreviewRow(row.line, {}, {}, "error", ("表头或内容含 NUL 字符",))
    fields = FIELDS[kind]
    errors = []
    values: Values = {}
    for column, raw in row.values.items():
        field = mapping.get(column, column)
        if field is None:
            continue
        if field not in fields:
            errors.append(f"未知列 {column}，请映射或显式忽略")
        elif field in values:
            errors.append(f"多个来源列映射到 {field}")
        else:
            values[field] = raw if raw and raw.strip() else None

    # 外部表头可映射为 shop，但已有明确店铺的行不能借忽略或改列跨店导入。
    if values.get("shop") != scope.shop or row.values.get("shop", scope.shop) != scope.shop:
        return PreviewRow(row.line, {}, {}, "error", ("店铺缺失或超出授权范围",))
    for name in fields:
        if name not in values:
            errors.append(f"缺少列 {name}")
            continue
        text = values[name]
        if text is None:
            continue
        try:
            values[name] = _standard(name, text, units.get(name, "major"))
        except ValueError:
            errors.append(f"{name} 格式或取值无效")
    if not values.get("record_id"):
        errors.append("请先映射稳定的来源记录号 record_id")
    if values.get("period") and values["period"] != period:
        errors.append("明细账期与所选账期不符")
    if kind == "actual" and (values.get("amount") or "").startswith("-"):
        errors.append("实际结算金额须非负，请单独指定收扣方向")
    if (kind == "expected" and values.get("transaction_type") == "退款"
            and values.get("expected_amount") and not errors and to_decimal(values["expected_amount"]) > 0):
        errors.append("退款预期须为负数或零")
    if errors:
        return PreviewRow(row.line, row.values, values, "error", tuple(errors))
    missing = tuple(k for k in fields if values[k] is None and k not in _OPTIONAL.get(kind, ()))
    return PreviewRow(row.line, row.values, values, "incomplete" if missing else "new", missing=missing)


def _detail(kind: str, values: Values):
    key = tuple(values.get(field) for field in _DETAIL[kind])
    return key if all(key) else None


def _content(kind: str, values: Values):
    # 已保存的主单位文本可能含尾零。同一来源只比较业务内容，排除文件名、行号等元数据。
    return tuple(to_decimal(values[k]) if k in _MONEY | {"rate"} and values.get(k)
                 else values.get(k) for k in FIELDS[kind])


def _classify(rows: tuple[PreviewRow, ...], scope: Scope, source: str, kind: str,
              existing: Iterable[KnownRecord]) -> Iterable[PreviewRow]:
    by_id = defaultdict(list)
    by_detail = defaultdict(list)
    manual = defaultdict(list)
    rates = defaultdict(list)
    contents = defaultdict(set)

    # 先限定授权范围，再建立对照索引。手录可能只有订单号和 SKU，绝不只按订单号关联。
    for record in existing:
        if (record.workspace != scope.workspace or record.kind != kind
                or record.values.get("shop") != scope.shop):
            continue
        values = record.values
        key = _detail(kind, values)
        if record.source == source:
            by_id[values.get("record_id")].append(record)
        elif key:
            by_detail[key].append(record)
        elif kind == "orders" and values.get("order_no") and values.get("sku"):
            manual[values["order_no"], values["sku"]].append(record)
        if kind == "rates" and key and values.get("rate"):
            rates[key].append(record)

    # 同一文件内的矛盾应同时标出双方，不能按文件顺序认定第一行正确。
    for row in rows:
        if row.errors:
            continue
        v = row.values
        contents[v["record_id"]].add(_content(kind, v))
        if kind == "rates" and (key := _detail(kind, v)) and v["rate"]:
            rates[key].append(KnownRecord(scope.workspace, source, kind, v))

    seen = set()
    for row in rows:
        if row.errors:
            yield row
            continue
        v = row.values
        rid = v["record_id"]
        key = _detail(kind, v)
        previous = tuple(by_id.get(rid, ()))
        reason = ""
        matches = ()
        if len(contents[rid]) > 1 or any(_content(kind, r.values) not in contents[rid] for r in previous):
            reason, matches = "同来源号内容变化，请走更正", previous
        elif previous or rid in seen:
            yield replace(row, status="duplicate")
            continue
        elif kind == "rates" and v["rate"]:
            matches = tuple(r for r in rates.get(key, ()) if to_rate(r.values["rate"]) != to_rate(v["rate"]))
            if matches:
                reason = "同日同币对汇率不一致，请核对双方依据"
        if not reason:
            matches = tuple(by_detail.get(key, ())) + tuple(manual.get((v.get("order_no"), v.get("sku")), ()))
            if matches:
                reason = "其他来源或手录命中同一明细，需人工核对"
        seen.add(rid)
        yield replace(row, status="conflict", reason=reason, matches=matches) if reason else row


def preview(
    data: bytes, fmt: str, *, scope: Scope, source: str, kind: str, period: str,
    sheet: str | None = None, mapping: Mapping[str, str | None] | None = None,
    units: Mapping[str, str] | None = None, existing: Iterable[KnownRecord] = (),
    sample: bool = False,
) -> Preview:
    """mapping 为原列名到标准列名，None 显式忽略。units 按标准金额字段选择 major 或 cents。

    文件或配置不合法抛 FileError。行错误及待人工处理冲突使 blocked 为真。
    空值留作待补，重复行不增量。原值、标准值、错误和候选依据只在当前授权范围内返回。
    """
    if not all(isinstance(s, str) and s.strip() for s in (scope.workspace, scope.shop, source)):
        raise FileError("缺少已授权工作区、店铺或来源。")
    if sheet is not None and not isinstance(sheet, str):
        raise FileError("工作表名称须为文本。")
    if any("\x00" in s for s in (scope.workspace, scope.shop, source, sheet or "")):
        raise FileError("范围、来源或工作表名含 NUL 字符。")
    if (sample or source == "合成样例 A") and scope != Scope("DEMO", "US-01", True):
        raise FileError("合成样例 A 只可用于演示区 DEMO / US-01。")
    if not isinstance(kind, str) or kind not in FIELDS or not isinstance(period, str) or not _month(period):
        raise FileError("对象或账期无效。")
    mapping = {} if mapping is None else mapping
    units = {} if units is None else units
    if not isinstance(mapping, Mapping) or not isinstance(units, Mapping) or any(
        not isinstance(k, str) or (v is not None and (not isinstance(v, str) or "\x00" in v))
        for k, v in mapping.items()
    ):
        raise FileError("请检查字段映射和单位。")
    for field, unit in units.items():
        if field not in _MONEY or field not in FIELDS[kind] or unit not in ("major", "cents"):
            raise FileError("仅金额列可指定主单位或整数分币。")
    raw = read_rows(data, fmt, sheet=sheet)
    if not raw:
        raise FileError("没有可预检的数据行。")
    if set(mapping).difference(col for row in raw for col in row.values):
        raise FileError("源表头已变化，请重新映射。")
    rows = tuple(_validate(row, scope, kind, period, mapping, units) for row in raw)
    return Preview(tuple(_classify(rows, scope, source, kind, existing)))
