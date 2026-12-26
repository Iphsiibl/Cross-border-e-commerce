"""实际 HTTP 端点贯通单笔、三种文件格式、版本与审计。"""
from decimal import Decimal

import pytest

from test_records import manager, post, writer, write
from verify_import_stack import source

pytestmark = pytest.mark.django_db
ROOT = "/api/imports"


@pytest.mark.parametrize("fmt", ["csv", "json", "xlsx"])
def test_whole_period_from_hand_entry_to_corrected_source(writer, fmt):
    saved = write(writer)
    assert saved.status_code == 201
    for kind in ("orders", "rates", "fees", "expected", "actual"):
        body = source(kind, fmt)
        response = post(writer, ROOT + "/preview", **body)
        assert response.status_code == 200, response.content
        report = response.json()
        links = [r["line"] for r in report["rows"] if r["status"] == "conflict"]
        assert len(links) == int(kind == "orders")
        confirmed = post(writer, ROOT + "/confirm", **body, token=report["token"], links=links, reason="")
        assert confirmed.status_code == 201, confirmed.content
    path = ROOT + "?shop=US-01"
    state = writer.get(path).json()
    assert len(state["batches"]) == 5 and len(state["items"]) == 19
    table = {(row["kind"], row["record_id"]): row for row in state["items"]}
    assert len(table) == 19
    assert str(table["orders", "O1-001"]["manual_id"]) == str(saved.json()["id"])
    assert table["orders", "O1-001"]["values"]["line_no"] == "001"
    assert Decimal(table["rates", "FX1"]["values"]["rate"]) == 7

    def net(rows, kind):
        total = Decimal(0)
        for row in rows:
            if row["kind"] == kind:
                values = row["values"]
                if kind == "expected":
                    total += Decimal(values["expected_amount"])
                else:
                    total += Decimal(values["amount"]) * (1 if values["sign_semantics"] == "收" else -1)
        return total

    assert net(state["items"], "expected") == 820
    assert net(state["items"], "actual") == 830
    correction = source("actual", "json", changed=True)
    preview = post(writer, ROOT + "/preview", **correction).json()
    assert preview["counts"]["conflict"] == 1 and preview["counts"]["duplicate"] == 3
    corrected = post(writer, ROOT + "/confirm", **correction, token=preview["token"],
                     links=[], reason="合成更正凭证")
    assert corrected.status_code == 201, corrected.content
    assert net(writer.get(path).json()["items"], "actual") == 820
    earlier = writer.get(path + "&version=" + str(state["version"])).json()
    assert net(earlier["items"], "actual") == 830
    from imports.models import ImportEvent
    assert ImportEvent.objects.filter(success=True).count() == 6
