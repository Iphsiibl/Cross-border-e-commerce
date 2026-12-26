"""ACC-598，按授权快照导出固定字段。"""
from __future__ import annotations

from collections import Counter, defaultdict
import csv
import io
import re

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from imports.exports import _cell


_SHEETS = {"summary": "汇总", "profit": "利润", "differences": "差异", "unmatched": "未匹配", "missing": "待补"}
_STATES = {"open": "待核对", "claimed": "已认领", "documented": "已补证", "reviewed": "已复核", "closed": "已关闭"}
_CONTEXT = ("快照号", "店铺", "站点", "账期", "时区", "观察截点", "数据集版本", "规则版本",
            "账期币种", "锁定状态", "复核版本", "前版快照号", "币种", "来源标记", "原始引用")
_FIELDS = {
    "汇总": ("口径", "净销售", "贡献利润", "贡献率", "可算笔数", "排除笔数", "结算状态",
           "预期", "实际", "差额", "匹配数", "差异数", "未匹配数", "待补数", "月份", "订单号", "退款金额",
           "原交易月", "结算月", "费用类型", "原额", "已分配", "未分配", "分配规则", "说明"),
    "利润": ("订单号", "订单行号", "SKU", "口径", "净销售", "贡献利润", "贡献率", "汇率", "汇率版本",
           "汇率日期", "汇率来源", "待补原因"),
    "差异": ("订单号", "明细号", "交易类型", "预期记录号", "实际记录号", "预期", "实际", "差额", "预期费率版本",
           "实际费率版本", "适用费率版本", "假设", "下一步取证", "复核状态", "负责人", "证据", "复核说明",
           "更正快照号", "复核记录"),
    "未匹配": ("方向", "订单号", "记录号", "明细号", "原因"),
    "待补": ("对象", "记录号", "字段", "分类", "原因"),
}


def _text(value: object) -> str:
    if value is not None and type(value) not in (int, str):
        raise ValueError("导出字段不是标准文本或整数。")
    text = _cell(value)
    if re.match(r"[\s\ufeff\u200b]*(?:[a-z][a-z0-9+.-]*://|mailto:|file:|www\.|\\\\)", text, re.I):
        return "'" + text
    return text


def _references(rows: list[dict]) -> str:
    return "\n".join(
        f'{r["kind"]} {r["record_id"]} · {r["source"]} · 批次 {r["batch_id"]} V{r["version"]} · '
        f'{r["file_id"]} 第{r["line"]}行 · 台账 {r["id"]}' for r in rows
    )


def _pending(snapshot: dict):
    candidates = defaultdict(list)
    for row in snapshot["rows"]:
        candidates[row["kind"], row["record_id"]].append(row)
    for issue in snapshot["issues"]:
        kind, rid = issue["kind"], issue["record_id"]
        rows = candidates[kind, rid]
        codes = {row["values"].get("currency") for row in rows}
        code = codes.pop() if len(codes) == 1 else None
        yield code, [row["id"] for row in rows], (kind, rid, issue["field"], issue["type"], issue["detail"])
    for order in snapshot["profit"]["orders"]:
        if order["missing"]:
            yield order["currency"], order["refs"], (
                "利润", order["order_no"], "订单行 " + order["line_no"], "待补", "；".join(order["missing"]),
            )


def _lines(snapshot: dict, review: dict, title: str):
    if title == "利润":
        for item in snapshot["profit"]["orders"]:
            rate = item["rate"] or {}
            yield item["currency"], item["refs"], (
                item["order_no"], item["line_no"], item["sku"], "贡献利润" if item["computed"] else "待补",
                item["net_sales"], item["contribution_profit"], item["contribution_rate"], rate.get("rate"),
                rate.get("rate_version"), rate.get("rate_date"), rate.get("rate_source"), "；".join(item["missing"]),
            )
    elif title == "未匹配":
        for item in snapshot["settlement"]["unmatched"]:
            yield item["currency"], item["refs"], (
                "预期" if item["side"] == "expected" else "实际", item["order_no"],
                item["record_id"], item["detail_id"], item["reason"],
            )
    elif title == "待补":
        yield from _pending(snapshot)
    elif title == "差异":
        cases = {case["ref"]: case for case in review["items"]}
        events = defaultdict(list)
        for event in review["events"]:
            events[event["ref"]].append(
                f'{event["time"]} · {event["actor"]} · {event["action"]} · {event["reason"]}'
            )
        for item in snapshot["settlement"]["differences"]:
            ref = item["refs"][1]
            case = cases[ref]
            yield item["currency"], item["refs"], (
                item["order_no"], item["detail_id"], item["transaction_type"], item["order_record_id"],
                item["settlement_record_id"], item["expected"], item["actual"], item["difference"],
                item["order_rate_version"], item["settlement_rate_version"], item["rate_version"],
                item["hypothesis"], item["next_step"], _STATES[case["state"]], case["owner"],
                case["evidence"], case["reason"], case["correction_id"], "\n".join(events[ref]),
            )
    else:
        yield from _summary(snapshot, review)


def _summary(snapshot: dict, review: dict):
    """只列出快照的合计值，不把两种退款口径再行相加。"""
    profit = {row["currency"]: row for row in snapshot["profit"]["groups"]}
    result = snapshot["settlement"]
    totals = {row["currency"]: row for row in result["totals"]}
    pending = Counter(code for code, _, _ in _pending(snapshot))
    counts = [Counter(row["currency"] for row in result[key])
              for key in ("matched", "differences", "unmatched")]

    def values(**fields):
        return tuple(fields.get(label) for label in _FIELDS["汇总"])

    codes = dict.fromkeys([snapshot["currency"], *profit, *totals, *pending])
    for code in codes:
        group, total = profit.get(code, {}), totals.get(code, {})
        yield code, None, values(
            口径="可算部分小计" if group.get("partial") else "订单利润与结算",
            净销售=group.get("net_sales"), 贡献利润=group.get("contribution_profit"),
            贡献率=group.get("contribution_rate"), 可算笔数=group.get("computed"),
            排除笔数=group.get("excluded"), 结算状态=result["status"], 预期=total.get("expected"),
            实际=total.get("actual"), 差额=total.get("difference"), 匹配数=counts[0][code],
            差异数=counts[1][code], 未匹配数=counts[2][code], 待补数=pending[code],
        )
    analysis = review["analysis"]
    for view, name in (("orders", "订单归属月"), ("settlements", "退款发生月")):
        for refund in analysis["refunds"][view]:
            yield refund["currency"], [refund["ref"]], values(
                口径=name, 月份=refund["month"], 订单号=refund["order_no"], 退款金额=refund["amount"],
                原交易月=refund["original_period"], 结算月=refund["settlement_period"],
                说明="独立退款口径，两个视图不可相加",
            )
    for key, name in (("totals", "费用合计"), ("fees", "费用分摊")):
        for row in analysis[key]:
            yield row["currency"], [row["ref"]] if key == "fees" else None, values(
                口径=name, 费用类型=row.get("fee_type"), 原额=row["original"], 已分配=row["allocated"],
                未分配=row["unallocated"], 分配规则=row.get("rule"), 说明=row.get("reason"),
            )


def _table(snapshot: dict, review: dict, title: str):
    yield _CONTEXT + _FIELDS[title]
    entries = {row["id"]: row for row in snapshot["rows"]}
    sources = "、".join(dict.fromkeys(row["source"] for row in entries.values()))
    batches = "、".join(dict.fromkeys(f'批次 {r["batch_id"]} V{r["version"]}' for r in entries.values()))
    context = (
        snapshot["id"], snapshot["shop"], snapshot["site"], snapshot["period"], snapshot["timezone"],
        snapshot["cutoff"], snapshot["version"], snapshot["rule_version"], snapshot["currency"],
        "已锁定" if review["locked"] else "未锁定", review["revision"], review["previous_id"],
    )
    for currency, refs, fields in _lines(snapshot, review, title):
        if refs is None:
            names, references = sources, batches
        else:
            rows = [entries[key] for key in refs]
            names = "、".join(dict.fromkeys(row["source"] for row in rows))
            references = _references(rows)
        yield tuple(map(_text, (*context, currency, names, references, *fields)))


def _review_parts(text: str):
    """Excel 按 UTF-16 长度计数。为每个续列的安全前缀保留一个位置。"""
    if len(text.encode("utf-16-le")) <= 2 * 32767:
        yield text
        return
    start = units = 0
    for index, char in enumerate(text):
        width = 2 if ord(char) > 0xFFFF else 1
        if units + width > 32766:
            yield _text(text[start:index])
            start, units = index, 0
        units += width
    yield _text(text[start:])


def _excel_table(snapshot: dict, review: dict, title: str):
    table = _table(snapshot, review, title)
    if title != "差异":
        yield from table
        return
    header = next(table)
    rows = [(*row[:-1], *_review_parts(row[-1])) for row in table]
    width = max(map(len, rows), default=len(header))
    if width > 16384:
        raise ValueError("复核记录超过 Excel 列数上限。")
    yield header + tuple(f"复核记录续{i}" for i in range(1, width - len(header) + 1))
    yield from rows


def _workbook(snapshot: dict, review: dict) -> bytes:
    book = Workbook()
    book.remove(book.active)
    header = PatternFill("solid", fgColor="16485B")
    font = Font(bold=True, color="FFFFFF")
    wrap = Alignment(vertical="top", wrap_text=True)
    for title in _FIELDS:
        sheet = book.create_sheet(title)
        sheet.freeze_panes = "B2"
        sheet.sheet_view.showGridLines = False
        for index, values in enumerate(_excel_table(snapshot, review, title), 1):
            for column, text in enumerate(values, 1):
                if (len(text.encode("utf-16-le")) > 2 * 32767
                        or re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]", text)):
                    raise ValueError("Excel 无法完整表示该字段。")
                cell = sheet.cell(index, column, text)
                cell.data_type = "s"
                cell.alignment = wrap
                if index == 1:
                    cell.font, cell.fill = font, header
                    width = 56 if text.startswith(("原始引用", "复核记录")) else 34 if text in (
                        "观察截点", "假设", "下一步取证", "原因", "说明", "待补原因", "证据",
                    ) else 19
                    sheet.column_dimensions[get_column_letter(column)].width = width
        sheet.auto_filter.ref = sheet.dimensions
    stream = io.BytesIO()
    book.save(stream)
    return stream.getvalue()


def export(snapshot: dict, review: dict, *, fmt: str, sheet: str | None = None) -> bytes:
    """权限由下载入口校验。只接受固定表名，不开放动态列或公式。"""
    try:
        if fmt == "xlsx" and sheet is None:
            return _workbook(snapshot, review)
        if fmt == "csv" and isinstance(sheet, str) and sheet in _SHEETS:
            stream = io.StringIO(newline="")
            csv.writer(stream, quoting=csv.QUOTE_ALL).writerows(_table(snapshot, review, _SHEETS[sheet]))
            return stream.getvalue().encode("utf-8-sig")
    except (KeyError, IndexError, TypeError) as exc:
        raise ValueError("账期快照或来源引用不完整。") from exc
    raise ValueError("导出格式或表名不正确。")
