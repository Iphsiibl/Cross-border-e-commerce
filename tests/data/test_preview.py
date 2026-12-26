"""FR-095 预检不连接数据库。existing 是调用方传入的当前版本。"""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from decimal import Decimal, localcontext
from io import BytesIO
import json
from pathlib import Path
import sys

from openpyxl import load_workbook
import pytest

SRC = Path(__file__).resolve().parents[2] / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from apps.platform.imports.files import FileError
from apps.platform.imports.preview import KnownRecord, Scope, preview
from apps.platform.imports.samples import FIELDS, sample_file


DEMO = Scope("DEMO", "US-01", True)
OPTIONS = dict(scope=DEMO, source="合成样例 A", period="2026-11", sample=True)


def data(kind):
    return json.loads(sample_file(kind, "json"))


def inspect_rows(kind, rows, **kwargs):
    return preview(json.dumps(rows).encode(), "json", kind=kind, **(OPTIONS | kwargs))


def known(kind, row, *, source=OPTIONS["source"], workspace="DEMO"):
    return KnownRecord(workspace, source, kind, row)


@pytest.mark.parametrize("kind", FIELDS)
def test_583_three_formats_preserve_input_and_line_numbers(kind):
    values = []
    for fmt in ("csv", "json", "xlsx"):
        source = sample_file(kind, fmt)
        if fmt == "xlsx":
            book = load_workbook(BytesIO(source))
            book[kind]["A1"] = "原始编号"
            book.create_sheet("其他", 0)
            stream = BytesIO()
            book.save(stream)
            source = stream.getvalue()
        else:
            source = source.replace(b"record_id", "原始编号".encode())
        result = preview(source, fmt, kind=kind, mapping={"原始编号": "record_id"},
                         sheet=kind if fmt == "xlsx" else None, **OPTIONS)
        assert not result.blocked
        assert result.counts["new"] == len(data(kind))
        start = 1 if fmt == "json" else 2
        for n, row in enumerate(result.rows, start):
            assert row.line == n
            assert row.raw["原始编号"] == row.values["record_id"]
            assert "原始编号" not in row.values
        values.append([r.values for r in result.rows])
    assert values[0] == values[1] == values[2]


def test_583_money_conversions_are_exact_and_not_applied_to_rates():
    fee = data("fees")[1]
    a = inspect_rows("fees", [dict(fee, amount="1000")], units={"amount": "cents"}).rows[0]
    b = inspect_rows("fees", [dict(fee, amount="10.00")]).rows[0]
    assert a.raw["amount"] == "1000" and a.values == b.values
    assert Decimal(a.values["amount"]) == Decimal("10.00")
    first, second = data("orders")
    result = inspect_rows("orders", [first, second], units={"sales": "cents"})
    assert Decimal(result.rows[0].values["sales"]) == 10
    assert Decimal(result.rows[0].values["received"]) == 950
    assert Decimal(result.rows[1].values["discount"]) == 0
    assert result.rows[1].values["received"] is None
    amount = "123456789123456789123456789.02000003"
    with localcontext() as ctx:
        ctx.prec = 4
        r = inspect_rows("fees", [dict(fee, amount=amount)]).rows[0]
        assert r.values["amount"] == amount
    with pytest.raises(FileError):
        inspect_rows("rates", data("rates"), units={"rate": "cents"})


def test_583_require_explicit_mapping_unambiguous_columns_and_ids():
    base = data("orders")[0]
    extra = dict(base, ext="来源说明")
    assert inspect_rows("orders", [extra]).blocked
    assert not inspect_rows("orders", [extra], mapping={"ext": None}).blocked
    assert inspect_rows("orders", [extra], mapping={"ext": "sku"}).blocked
    assert inspect_rows("orders", [base], mapping={"order_no": None}).blocked
    assert inspect_rows("orders", [dict(base, record_id=" ")]).blocked
    missing = base.copy()
    del missing["sales"]
    result = inspect_rows("orders", [base, missing])
    assert result.blocked and "sales" in str(result.rows[1].errors)
    assert result.rows[1].line == 2


@pytest.mark.parametrize(("kind", "changed", "units"), [
    ("fees", {"amount": "123.0"}, {"amount": "cents"}),
    ("fees", {"amount": "1e3"}, {}),
    ("fees", {"amount": "NaN"}, {}),
    ("orders", {"sales": "1,000"}, {}),
    ("orders", {"transaction_date": "2026-02-30"}, {}),
    ("actual", {"amount": "-1"}, {}),
    ("actual", {"sign_semantics": "未知"}, {}),
    ("expected", {"transaction_type": "退款", "expected_amount": "99"}, {}),
    ("rates", {"rate": "0"}, {}),
    ("rates", {"rate": "-1"}, {}),
])
def test_583_invalid_rows_block_whole_batch_with_source_line(kind, changed, units):
    first = data(kind)[0]
    result = inspect_rows(kind, [first, dict(first, record_id="B", **changed)], units=units)
    assert result.blocked and result.counts["error"] == 1
    assert result.rows[1].line == 2 and result.rows[1].errors


def test_583_scope_denial_redacts_input_and_ignores_unauthorized_history():
    base = data("orders")[0]
    other = dict(base, shop="US-02", sku="other-private-sku")
    result = inspect_rows("orders", [base, other], existing=[
        known("orders", other), known("orders", base, workspace="OPS"), known("fees", base),
    ])
    assert result.blocked and result.rows[0].status == "new"
    assert not result.rows[1].raw and not result.rows[1].values
    assert result.rows[1].errors and "other-private-sku" not in repr(result)
    for scope in (Scope("OPS", "US-01", False), Scope("DEMO", "US-02", True)):
        with pytest.raises(FileError):
            inspect_rows("orders", [base], scope=scope)


def test_584_duplicate_reorder_reupload_and_scope_are_side_effect_free():
    items = data("actual")
    old = [known("actual", r) for r in items]
    original = deepcopy(old)
    edited = [dict(r, amount=r["amount"] + ".00") for r in reversed(items)]
    edited[1]["amount"] = "100"
    with ThreadPoolExecutor(max_workers=3) as pool:
        results = list(pool.map(lambda _: inspect_rows("actual", edited, existing=old), range(3)))
    assert results[0] == results[1] == results[2]
    assert old == original
    result = results[0]
    assert result.counts["duplicate"] == 3 and result.counts["conflict"] == 1
    assert result.counts["new"] == 0 and result.blocked
    conflict = result.rows[1]
    assert conflict.values["record_id"] == "S3" and conflict.matches[0].values["amount"] == "90"
    assert conflict.status == "conflict" and conflict.reason
    repeated = inspect_rows("actual", [items[0], items[0], items[1]])
    assert [r.status for r in repeated.rows] == ["new", "duplicate", "new"]
    clash = inspect_rows("actual", [items[0], dict(items[0], amount="350")])
    assert clash.counts["conflict"] == 2 and clash.blocked


def test_584_manual_association_requires_confirmation_and_detail():
    one, two = data("orders")
    manual = known("orders", dict(one, record_id="manual-001"), source="手录")
    other_line = dict(one, record_id="O1-002", line_no="002")
    result = inspect_rows("orders", [one, two, other_line], existing=[manual])
    assert result.blocked and result.rows[0].matches == (manual,)
    assert [r.status for r in result.rows] == ["conflict", "new", "new"]
    sparse = known("orders", dict(shop="US-01", record_id="manual-002", order_no="O1", sku="A-01"),
                   source="手录")
    assert inspect_rows("orders", [one], existing=[sparse]).rows[0].matches == (sparse,)
    assert not inspect_rows("orders", [dict(one, sku="Z-02")], existing=[sparse]).blocked
    p1, p2, *_ = data("expected")
    old = known("expected", p1, source="外部")
    assert [r.status for r in inspect_rows("expected", [p1, p2], existing=[old]).rows] == ["conflict", "new"]


def test_584_missing_rate_evidence_and_conflicting_rates_are_not_filled_or_averaged():
    fx = data("rates")[0]
    pending = inspect_rows("rates", [dict(fx, rate_source=None)])
    assert not pending.blocked and pending.counts["incomplete"] == 1
    assert pending.rows[0].missing == ("rate_source",)
    assert pending.rows[0].values["rate_source"] is None
    changed = dict(fx, rate="6.50", rate_source="另一来源", record_id="FX2", rate_version="FX2")
    same_batch = inspect_rows("rates", [fx, changed])
    assert same_batch.blocked and same_batch.counts["conflict"] == 2
    assert [Decimal(r.values["rate"]) for r in same_batch.rows] == [Decimal("7"), Decimal("6.5")]
    history = inspect_rows("rates", [changed], existing=[known("rates", fx)])
    assert history.rows[0].status == "conflict"
    assert history.rows[0].matches[0].values["rate"] == "7"
    assert not inspect_rows("rates", [fx, dict(changed, rate_date="2026-11-11")]).blocked


def test_583_cannot_hide_unauthorized_shop_behind_alias_mapping():
    one = dict(data("orders")[0], shop="US-02", alias="US-01", sku="restricted")
    result = inspect_rows("orders", [one], mapping={"shop": None, "alias": "shop"})
    assert result.blocked and "restricted" not in repr(result)


def test_583_configuration_and_server_scope_checked_before_reading():
    for invalid in (dict(scope=Scope("", "US-01", True)), dict(period="2026-13"),
                    dict(kind="unknown"), dict(source=""), dict(mapping={"sales": []}),
                    dict(units={"sales": "unknown"}), dict(mapping={"absent": "sku"})):
        with pytest.raises(FileError):
            preview(sample_file("orders", "csv"), "csv", **(OPTIONS | {"kind": "orders"} | invalid))


def test_584_unconfirmed_different_source_same_details_not_included():
    fee = data("fees")[0]
    alternative = known("fees", dict(fee, record_id="external", amount="1800"), source="接口")
    result = inspect_rows("fees", [fee, data("fees")[1]], existing=[alternative])
    assert result.counts["new"] == result.counts["conflict"] == 1
    assert result.rows[0].matches == (alternative,)
    corrected = result.rows[0].matches[0].values
    assert corrected["amount"] == "1800"


@pytest.mark.parametrize("quantity", ["NaN", "Infinity", "-Infinity", "1e3", "123件", "1,000"])
def test_583_quantity_must_be_finite_decimal_text(quantity):
    first, second = data("orders")
    result = inspect_rows("orders", [first, dict(second, quantity=quantity)])
    assert result.blocked and result.rows[1].status == "error"
    assert result.rows[1].line == 2 and "quantity" in str(result.rows[1].errors)


@pytest.mark.parametrize("quantity", ["-1.25", "0", "1.250", "9" * 80, None])
def test_583_quantity_does_not_inherit_money_or_integer_restrictions(quantity):
    result = inspect_rows("orders", [dict(data("orders")[0], quantity=quantity)])
    row, = result.rows
    assert not result.blocked and row.values["quantity"] == quantity
    assert row.status == ("incomplete" if quantity is None else "new")


@pytest.mark.parametrize(("column", "value"), [
    ("record_id", "R\x001"), ("sku", "\x00A"), ("extra", "ignored\x00"), ("col\x00", "raw"),
])
def test_583_nul_in_file_values_and_headers_cannot_reach_storage(column, value):
    order = data("orders")[0]
    mapping = {} if column in order else {column: None}
    result = inspect_rows("orders", [order | {column: value}], mapping=mapping)
    row, = result.rows
    assert result.blocked and row.status == "error" and row.line == 1
    assert "NUL" in str(row.errors) and not row.raw and not row.values


@pytest.mark.parametrize("config", [
    {"source": "sample\x00"}, {"mapping": {"sku": "sku\x00"}}, {"sheet": "name\x00"},
])
def test_583_nul_in_batch_metadata_must_be_rejected(config):
    with pytest.raises(FileError):
        inspect_rows("orders", data("orders"), **config)

def test_583_worksheet_selection_must_be_text():
    with pytest.raises(FileError):
        inspect_rows("orders", data("orders"), sheet=123)
