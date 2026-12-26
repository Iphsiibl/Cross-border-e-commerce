"""FR-094 文件层契约。无需数据库、凭据或网络。"""
import csv
import io
import socket
from zipfile import ZipFile

import pytest
from openpyxl import Workbook

from apps.platform.imports.files import FileError, read_rows
from apps.platform.imports.samples import FIELDS, sample_file, template_csv


def workbook(rows, *, extra=False):
    wb = Workbook()
    ws = wb.active
    ws.title = "账期"
    for row in rows:
        ws.append(row)
    if extra:
        wb.create_sheet("其他", 0).append(["不应采用"])
    stream = io.BytesIO()
    wb.save(stream)
    return stream.getvalue()


def change_part(book, path, transform):
    stream = io.BytesIO()
    with ZipFile(io.BytesIO(book)) as source, ZipFile(stream, "w") as target:
        for entry in source.namelist():
            data = source.read(entry)
            target.writestr(entry, transform(data) if entry == path else data)
    return stream.getvalue()


def sample(kind):
    by_format = {}
    for fmt in ("csv", "json", "xlsx"):
        sheet = kind if fmt == "xlsx" else None
        rows = read_rows(sample_file(kind, fmt), fmt, sheet=sheet)
        first = 1 if fmt == "json" else 2
        assert [row.line for row in rows] == list(range(first, first + len(rows)))
        by_format[fmt] = [row.values for row in rows]
    assert by_format["csv"] == by_format["json"] == by_format["xlsx"]
    data = by_format["csv"]
    assert all(set(row) == set(FIELDS[kind]) and row["shop"] == "US-01" for row in data)
    assert len({row["record_id"] for row in data}) == len(data)
    return data


@pytest.mark.parametrize("kind", ["orders", "fees", "rates", "expected", "actual"])
def test_580_blank_template(kind):
    content = template_csv(kind)
    lines = list(csv.reader(io.StringIO(content.decode("utf-8-sig"))))
    assert lines[0] == list(FIELDS[kind])
    assert all(note in lines[1] for note in FIELDS[kind].values())
    assert not read_rows(content, "csv")


def test_580_orders_fees_and_rate():
    orders = sample("orders")
    assert [tuple(row[k] for k in ("order_no", "sku", "sales", "discount", "refund", "received"))
            for row in orders] == [
        ("O1", "A-01", "1000", "50", "100", "950"), ("O2", "B-01", "200", "0", "0", None)]
    assert all(row["transaction_date"] == "2026-11-10" and row["quantity"] == "1"
               and row["currency"] == "USD" for row in orders)
    fees = sample("fees")
    assert len(fees) == 8
    for order, amounts in zip(orders, (["1400", "120", "80", "150"], ["80", "20", "10", "10"])):
        items = [r for r in fees if r["order_no"] == order["order_no"] and r["line_no"] == order["line_no"]]
        assert {r["fee_type"]: r["amount"] for r in items} == dict(
            zip(("cost", "platform_fee", "fulfillment_fee", "ad_fee"), amounts))
    assert [row["currency"] for row in fees] == ["CNY"] + ["USD"] * 7
    fx, = sample("rates")
    assert (fx["rate_version"], fx["rate_source"], fx["rate_date"], fx["rate"], fx["direction"]) == (
        "FX1", "DEMO-FX", "2026-11-10", "7", "USD/CNY")


def test_580_settlements_are_separate_initial_inputs():
    expected, actual = sample("expected"), sample("actual")
    for data, prefix in [(expected, "P"), (actual, "S")]:
        assert [r["record_id"] for r in data] == [f"{prefix}{n}" for n in range(1, 5)]
        assert [r["rate_version"] for r in data] == ["R1", "R1", None, "R1"]
        assert [r["detail_id"] for r in data] == ["L1", "L2", "L3", "L4"]
        assert [r["order_no"] for r in data] == ["O1", "O1", "O1", "O2"]
        assert [r["transaction_type"] for r in data] == ["结算", "结算", "退款", "结算"]
        assert all(r["period"] == "2026-11" and r["currency"] == "USD" for r in data)
    assert [r["expected_amount"] for r in expected] == ["400", "350", "-100", "170"]
    assert [r["amount"] for r in actual] == ["400", "350", "90", "170"]
    assert [r["sign_semantics"] for r in actual] == ["收", "收", "扣", "收"]


def test_581_xlsx_selected_sheet_and_raw_decimal():
    book = workbook([["编号", "费用", "汇率", "缺项"], [], ["0001", 0, 123, None]], extra=True)
    precise = "123456789012345678901.123456789000"
    book = change_part(book, "xl/worksheets/sheet2.xml",
                       lambda xml: xml.replace(b">123<", f">{precise}<".encode()))
    row, = read_rows(book, "xlsx", sheet="账期")
    assert row.line == 3
    assert row.values == {"编号": "0001", "费用": "0", "汇率": precise, "缺项": None}


def test_581_csv_preserves_first_physical_line_and_null():
    content = '\ufeff编号,费用,说明\r\n0001,,"第一行\n第二行"\r\n\r\n0002,0.000,保留\r\n'
    one, two = read_rows(content.encode(), "csv")
    assert (one.line, two.line) == (2, 5)
    assert one.values == {"编号": "0001", "费用": None, "说明": "第一行\n第二行"}
    assert two.values["费用"] == "0.000"


def test_581_json_number_lexemes_and_missing():
    row, = read_rows(b'[{"id":"001","value":123456789012345.0400,"count":0,"fee":null}]', "json")
    assert row.values == {"id": "001", "value": "123456789012345.0400", "count": "0", "fee": None}


@pytest.mark.parametrize("fmt,content,reason", [
    ("csv", b"a\n\xff", "UTF-8"),
    ("csv", b"a,a\n1,2", "重复"),
    ("csv", b"a,\n1,2", "表头"),
    ("csv", b"a,b\n1,2\n3", "3"),
    ("csv", b'a,b\n1,"abc', "CSV"),
    ("json", b'{"a":1}', "数组"),
    ("json", b'[{"id":1}, 2]', "记录"),
    ("json", b'[{"id":1,"id":2}]', "重复"),
    ("json", b'[{"id":1,"v":NaN}]', "JSON"),
    ("json", b'[{"id":1,"v":{}}]', "记录"),
    ("xlsx", b"broken", "工作簿"),
    ("xlsm", b"", "格式"),
])
def test_582_invalid_file_never_returns_partial_rows(fmt, content, reason):
    with pytest.raises(FileError, match=reason):
        read_rows(content, fmt)


def test_582_no_implicit_first_sheet_or_bad_headers():
    book = workbook([["列", "列"]], extra=True)
    for sheet in (None, "不存在"):
        with pytest.raises(FileError, match="工作表"):
            read_rows(book, "xlsx", sheet=sheet)
    with pytest.raises(FileError, match="重复"):
        read_rows(book, "xlsx", sheet="账期")


def test_582_inert_or_rejected_without_network(monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("外部请求")
    monkeypatch.setattr(socket.socket, "connect", forbidden)
    book = workbook([["id"], ["1"]])
    external = change_part(book, "xl/_rels/workbook.xml.rels",
                           lambda x: x.replace(b"<Relationship ", b'<Relationship TargetMode="External" ', 1))
    macro = io.BytesIO(book)
    with ZipFile(macro, "a") as z:
        z.writestr("xl/vbaProject.bin", b"synthetic")
    entity = change_part(book, "xl/workbook.xml",
                         lambda x: b'<!DOCTYPE a [<!ENTITY x SYSTEM "https://example.invalid/">]>' + x)
    formula = workbook([["id"], ["=1+1"]])
    for bad in (external, macro.getvalue(), entity, formula):
        with pytest.raises(FileError):
            read_rows(bad, "xlsx", sheet="账期")
    # CSV 与 JSON 本身没有可执行对象。解析只返回字面量，不解引用文本。
    row, = read_rows(b'id,link\n=1+1,https://example.invalid/', "csv")
    assert row.values == {"id": "=1+1", "link": "https://example.invalid/"}


def test_580_template_notes_align_when_opened_as_grid():
    data = template_csv("orders")
    header, notes = list(csv.reader(io.StringIO(data.decode("utf-8-sig"))))
    assert len(header) == len(notes)
    assert "店铺编号" == notes[header.index("shop")]
    filled = data + b"001,US-01,O1,001,A-01,,2026-11-10,1,USD,1000,50,100,950\r\n"
    row, = read_rows(filled, "csv")
    assert row.line == 3 and row.values["record_id"] == "001"


@pytest.mark.parametrize("change", ["record", "description", "header"])
def test_581_only_exact_template_description_is_skipped(change):
    fields = FIELDS["rates"]
    header = list(fields)
    row = list(fields.values())
    if change == "record":
        row[1:] = ["US-01", "2026-11-10", "USD/CNY", "7", "DEMO-FX", "FX1"]
    elif change == "description":
        row[-1] += " "
    else:
        header[-1] = "changed"
    data = io.StringIO(newline="")
    csv.writer(data).writerows([header, row])
    saved, = read_rows(data.getvalue().encode(), "csv")
    assert saved.line == 2 and saved.values == dict(zip(header, row))


@pytest.mark.parametrize("data", [b"", b"\r\na,b", b" ,id\n1,2"])
def test_582_empty_csv_headings(data):
    with pytest.raises(FileError, match="表头"):
        read_rows(data, "csv")


def test_582_blank_xlsx_header_does_not_promote_record():
    with pytest.raises(FileError, match="表头"):
        read_rows(workbook([[], ["US-01", "001"]]), "xlsx")


def test_582_broken_xlsx_sheet_reference():
    book = change_part(workbook([["id"], ["001"]]), "xl/_rels/workbook.xml.rels",
                       lambda xml: xml.replace(b"sheet1.xml", b"missing.xml"))
    with pytest.raises(FileError, match="工作簿"):
        read_rows(book, "xlsx")


@pytest.mark.parametrize("shared", [False, True])
def test_581_xlsx_phonetic_hints_are_not_identifier_text(shared):
    runs = b'<r><t>A-</t></r><r><t>01</t></r><rPh sb="0" eb="1"><t>extra</t></rPh>'
    book = workbook([["id"], ["original"]])
    source = b't="inlineStr"><is><t>original</t></is>'
    target = b't="s"><v>0</v>' if shared else b't="inlineStr"><is>' + runs + b'</is>'
    book = change_part(book, "xl/worksheets/sheet1.xml", lambda xml: xml.replace(source, target))
    if shared:
        stream = io.BytesIO(book)
        with ZipFile(stream, "a") as archive:
            archive.writestr("xl/sharedStrings.xml", b"<sst><si>" + runs + b"</si></sst>")
        book = stream.getvalue()
    row, = read_rows(book, "xlsx")
    assert row.values["id"] == "A-01"
