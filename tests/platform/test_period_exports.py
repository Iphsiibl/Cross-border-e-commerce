"""ACC-598。只读合成账期快照，逐表对照两个下载格式。"""
from copy import deepcopy
import csv
import io
import json
from zipfile import ZipFile

from openpyxl import load_workbook
import pytest

from imports.quality.checks import check
from imports.samples import FIELDS, sample_file
from periods import profit, settlement
from periods.exports import export


SHEETS = {"汇总": "summary", "利润": "profit", "差异": "differences", "未匹配": "unmatched", "待补": "missing"}
PERIOD = "2026-11"


def snapshot(*, corrected=False, edits=None):
    rows = []
    for version, kind in enumerate(FIELDS, 1):
        for line, values in enumerate(json.loads(sample_file(kind, "json")), 1):
            rid = values["record_id"]
            if corrected and rid == "S3":
                values["amount"] = "100"
            values.update((edits or {}).get(rid, {}))
            batch = 6 if corrected and rid == "S3" else version
            rows.append(dict(id=batch * 100 + line, kind=kind, source="合成样例 A", file_id=f"file-{batch}",
                             batch_id=batch, version=batch, line=line, record_id=rid, values=values,
                             raw={"private": "NEVER EXPOSE"}, actor="NEVER EXPOSE"))
    return {
        "id": 62 if corrected else 51, "version": 6 if corrected else 5, "period": PERIOD,
        "shop": "US-01", "currency": "USD", "timezone": "America/New_York", "site": "US",
        "cutoff": "2026-12-02T00:00:00+00:00", "rule_version": "V1.3/FR-097/1",
        "rows": rows, "issues": check(rows, period=PERIOD),
        "profit": profit.calculate(rows, period=PERIOD, currency="USD"),
        "settlement": settlement.calculate(rows, period=PERIOD, currency="USD"),
    }


def csv_rows(data, review, title):
    content = export(data, review, fmt="csv", sheet=SHEETS[title])
    assert content.startswith(b"\xef\xbb\xbf")
    text = content.decode("utf-8-sig")
    assert "NEVER EXPOSE" not in text
    return list(csv.reader(io.StringIO(text, newline="")))


def records(data, review, title):
    header, *body = csv_rows(data, review, title)
    return [dict(zip(header, values, strict=True)) for values in body]


@pytest.mark.parametrize(("fmt", "sheet"), [
    ("raw", "利润"), ("csv", None), ("xlsx", "利润"), ("csv", "../汇总"), ("csv", "raw"),
    ("csv", "利润 "), ("csv", ["汇总"]), ("xlsm", None), ("xlsx", ""), ("csv", "利润"), ("xlsx", "summary"),
])
def test_only_named_csv_or_entire_xlsx(fmt, sheet):
    with pytest.raises(ValueError):
        export(snapshot(), {}, fmt=fmt, sheet=sheet)


METADATA = ["快照号", "数据集版本", "来源标记", "规则版本", "观察截点", "店铺", "站点", "账期", "时区", "币种", "原始引用"]


def status(corrected):
    refund = {"ref": 603 if corrected else 503, "order_no": "O1", "currency": "USD",
              "amount": "100.00" if corrected else "90.00", "original_period": PERIOD,
              "settlement_period": PERIOD, "month": PERIOD}
    amounts = {"currency": "CNY", "original": "1400", "allocated": "1400", "unallocated": "0"}
    return {
        "revision": 2, "locked": not corrected, "previous_id": 51 if corrected else None,
        "items": [] if corrected else [
            {"ref": 503, "state": "closed", "owner": "财务一", "evidence": "更正凭证-X",
             "reason": "复核已核平", "correction_id": 62, "private": "NEVER EXPOSE"},
        ],
        "events": [{"action": "close", "actor": "复核人", "ref": 503, "time": "2026-12-06", "reason": "核平"}],
        "analysis": {"refunds": {"orders": [refund], "settlements": [refund]},
                     "fees": [dict(amounts, ref=201, fee_type="cost", rule="订单行", reason="已分配",
                                   adjustable=False)], "totals": [amounts]},
    }


@pytest.mark.parametrize("corrected", [False, True])
def test_formats_preserve_frozen_scope_totals_and_evidence(corrected):
    data = snapshot(corrected=corrected)
    review = status(corrected)
    before = deepcopy((data, review))
    book = load_workbook(io.BytesIO(export(data, review, fmt="xlsx")))
    assert book.sheetnames == list(SHEETS)
    for sheet in book:
        csv_table = csv_rows(data, review, sheet.title)
        assert csv_table == [[value or "" for value in row] for row in sheet.values]
        assert len(set(csv_table[0])) == len(csv_table[0])
        assert set(METADATA) <= set(csv_table[0])
        for values in csv_table[1:]:
            row = dict(zip(csv_table[0], values, strict=True))
            assert row["快照号"] == str(data["id"])
            assert row["数据集版本"] == str(data["version"])
            assert row["观察截点"] == data["cutoff"]
            assert row["规则版本"] == data["rule_version"]
            assert row["账期"] == PERIOD and row["店铺"] == "US-01" and row["站点"] == "US"
            assert row["时区"] == data["timezone"] and "合成样例 A" in row["来源标记"]
        assert sheet.freeze_panes and sheet.auto_filter.ref

    summary = records(data, review, "汇总")
    total = summary[0]
    assert total["锁定状态"] == ("未锁定" if corrected else "已锁定")
    assert total["贡献利润"] == "380.00" and total["贡献率"] == "36.19%"
    assert total["实际"] == ("820.00" if corrected else "830.00")
    assert total["差额"] == ("0.00" if corrected else "10.00")
    assert total["匹配数"] == "4" and total["待补数"] == "2"
    assert {row["口径"] for row in summary} >= {"订单归属月", "退款发生月", "费用分摊", "费用合计"}
    assert any(row["原额"] == row["已分配"] == "1400" and row["未分配"] == "0" for row in summary)
    orders = records(data, review, "利润")
    assert [r["贡献利润"] for r in orders] == ["300.00", "80.00"]
    assert orders[0]["订单行号"] == "001" and orders[0]["汇率版本"] == "FX1"
    assert "O1-001" in orders[0]["原始引用"] and "file-1" in orders[0]["原始引用"]
    assert not records(data, review, "未匹配")
    diff = records(data, review, "差异")
    if corrected:
        assert not diff
    else:
        item, = diff
        assert item["预期"] == "-100.00" and item["实际"] == "-90.00" and item["差额"] == "10.00"
        assert "S3" in item["原始引用"] and "P3" in item["原始引用"]
        assert item["假设"] and item["下一步取证"]
        assert item["证据"] == "更正凭证-X" and item["更正快照号"] == "62"
        assert item["负责人"] == "财务一" and "复核人" in item["复核记录"]
    assert len(records(data, review, "待补")) == 2
    assert (data, review) == before


def test_unmatched_unknown_fields_and_pending_cost_do_not_become_zero():
    data = snapshot(edits={"S2": {"currency": "EUR"}, "FX1": {"rate_source": None}})
    review = status(False)
    unmatched = records(data, review, "未匹配")
    assert {row["币种"] for row in unmatched} == {"EUR", "USD"}
    assert {row["记录号"] for row in unmatched} == {"S2", "P2"}
    assert all(row["原因"] and row["原始引用"] for row in unmatched)
    assert records(data, review, "利润")[0]["贡献利润"] == ""
    assert any("汇率" in row["原因"] for row in records(data, review, "待补"))


def test_formula_urls_precision_and_field_allowlist():
    data = snapshot(edits={"O1-001": {"sku": "\ufeff\u200b  ＝2+3"}, "FX1": {"rate_source": "https://example.invalid"},
                          "O2-001": {"sku": "@cmd"}})
    review = status(False)
    data["profit"]["orders"][0]["rate"]["rate"] = "7.00000000000000000001"
    data["profit"]["orders"][0]["field"] = "NEVER EXPOSE"
    first, second = records(data, review, "利润")
    assert first["SKU"].startswith("'") and second["SKU"].startswith("'")
    assert first["汇率"] == "7.00000000000000000001"
    assert first["汇率来源"].startswith("'")
    xlsx = export(data, review, fmt="xlsx")
    book = load_workbook(io.BytesIO(xlsx))
    for sheet in book:
        for row in sheet:
            assert all(cell.data_type not in ("f", "e") and not cell.hyperlink for cell in row)
    with ZipFile(io.BytesIO(xlsx)) as zipped:
        for path in zipped.namelist():
            assert b"NEVER EXPOSE" not in zipped.read(path)
            assert b'TargetMode="External"' not in zipped.read(path)


def test_excel_does_not_silently_truncate_or_drop_source_references():
    data = snapshot()
    data["profit"]["orders"][0]["sku"] = "A" * 32768
    with pytest.raises(ValueError):
        export(data, status(False), fmt="xlsx")
    data = snapshot()
    data["settlement"]["differences"][0]["refs"] = [99999]
    with pytest.raises(ValueError):
        export(data, status(False), fmt="csv", sheet="differences")


def test_joined_event_history_continues_across_safe_cells_only_in_excel():
    data, review = snapshot(edits={"S4": {"amount": "171"}}), status(False)
    review["items"].append(dict(review["items"][0], ref=504))
    event, = review["events"]
    prefix = f'{event["time"]} · {event["actor"]} · {event["action"]} · '
    # 让公式符号恰好落在首个续列开头，随后再跨过一个含代理对的边界。
    first = "复" * (32766 - len(prefix)) + "=1"
    reasons = [first, "😀" * 16383, "已核实最后一条"]
    review["events"] = [dict(event, reason=reason) for reason in reasons]
    expected = "\n".join(prefix + reason for reason in reasons)
    csv_diff, other = records(data, review, "差异")
    assert csv_diff["复核记录"] == expected and not other["复核记录"]
    assert not any("续" in column for column in csv_diff)

    sheet = load_workbook(io.BytesIO(export(data, review, fmt="xlsx")))["差异"]
    headers, row, other_row = list(sheet.rows)
    columns = [cell.value for cell in headers]
    assert columns[-3:] == ["复核记录", "复核记录续1", "复核记录续2"]
    assert [values[columns.index("差额")].value for values in (row, other_row)] == ["10.00", "1.00"]
    assert not any(cell.value for cell in other_row[-3:])
    parts = [cell.value for cell in row[-3:]]
    assert all(len(part.encode("utf-16-le")) <= 65534 for part in parts)
    assert parts[1].startswith("'=1")
    assert all(cell.data_type == "s" and not cell.hyperlink for cell in row[-3:])
    assert parts[0] + parts[1][1:] + parts[2] == expected


def test_excel_checks_single_values_in_utf16_units():
    data = snapshot()
    data["profit"]["orders"][0]["sku"] = "😀" * 16384
    with pytest.raises(ValueError):
        export(data, status(False), fmt="xlsx")
