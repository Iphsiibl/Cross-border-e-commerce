"""ACC-590/591 不读取凭据或外部响应。正式客户端全部由本地替身接管。"""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from threading import Barrier
from unittest.mock import Mock

import pytest

import erp_client

REPLAY = dict(source="replay", shop="US-01", warehouse="REPLAY", start=date(2026, 11, 1),
              end=date(2026, 11, 30), scenario="normal", offset=0, limit=50, attempt=0)
ERP = dict(REPLAY, source="erp", shop="S1", warehouse="W1")


def fetch(params=REPLAY, **change):
    from syncjobs.source import read_page

    return read_page(**(params | change))


@pytest.mark.parametrize("scenario", ["normal", "repeat", "refund"])
def test_590_591_unique_order_offset_overlap_and_late_refund(scenario):
    rows, overlaps = {}, []
    for _ in range(6):
        page = fetch(scenario=scenario, offset=len(rows))
        assert page.total == 200 and 0 < len(page.items) <= 50
        for row in page.items:
            assert row["store_name"] == "US-01" and row["shipping_warehouse"] == "REPLAY"
            assert row["order_time"].startswith("2026-11-10")
            if row["order_sn"] in rows:
                overlaps.append((rows[row["order_sn"]], row))
            rows[row["order_sn"]] = row
        if len(rows) == page.total:
            break
    assert len(rows) == 200
    categories = Counter(item["status"] for item in rows.values())
    assert set(categories) == {"normal", "refund", "cancelled", "exception", "other"}
    if scenario == "normal":
        assert not overlaps and set(categories.values()) == {40}
    else:
        (before, after), = overlaps
        if scenario == "refund":
            assert before["status"] == "normal" and after["refund_status"] == "refunded"
        else:
            assert before == after
    assert fetch(offset=200).items == ()
    assert fetch(start=date(2026, 11, 11)).total == 0


def test_591_errors_drift_and_retry():
    for scenario, code, status in (("renamed", "format", None), ("rate", "http", 429)):
        assert fetch(scenario=scenario).total == 200
        with pytest.raises(erp_client.Rejected) as error:
            fetch(scenario=scenario, offset=50)
        assert (error.value.code, error.value.status) == (code, status)
    assert fetch(scenario="rate", offset=50, attempt=1).total == 200
    assert fetch(scenario="drift", offset=50).total != fetch(scenario="drift").total


def test_590_ineligible_sources_never_reach_provider_or_orders(settings, monkeypatch):
    settings.PLATFORM_ERP_TOKEN_PROVIDER = None
    call = Mock()
    monkeypatch.setattr(erp_client, "orders", call)
    with pytest.raises(erp_client.Rejected) as exc:
        fetch(ERP)
    assert exc.value.code == "unavailable"
    provider = Mock()
    settings.PLATFORM_ERP_TOKEN_PROVIDER = provider
    for data in (dict(REPLAY, shop="S1"), dict(REPLAY, warehouse="W1"), dict(ERP, scenario="rate"),
                 dict(ERP, limit=201), dict(ERP, offset=-1), dict(ERP, attempt=True),
                 dict(ERP, start=date(2026, 12, 1)), dict(ERP, source="unknown")):
        with pytest.raises(erp_client.Rejected):
            fetch(data)
    provider.assert_not_called()
    call.assert_not_called()


def test_590_authorized_provider_bound_to_range_no_retry_or_credential_in_error(settings, monkeypatch, caplog):
    provider = Mock(return_value="synthetic-only-token")
    settings.PLATFORM_ERP_TOKEN_PROVIDER = provider
    call = Mock(return_value=erp_client.OrderPage((), 0))
    monkeypatch.setattr(erp_client, "orders", call)
    assert fetch(ERP).total == 0
    provider.assert_called_once_with(shop="S1", warehouse="W1", start=ERP["start"], end=ERP["end"])
    call.assert_called_once_with("synthetic-only-token", store="S1", warehouse="W1",
                                 start=ERP["start"], end=ERP["end"], offset=0, limit=50)
    call.side_effect = erp_client.Rejected("denied", 403)
    with pytest.raises(erp_client.Rejected) as err:
        fetch(ERP)
    assert err.value.status == 403 and call.call_count == 2 and provider.call_count == 2
    provider.side_effect = RuntimeError("synthetic-only-token")
    with pytest.raises(erp_client.Rejected) as err:
        fetch(ERP)
    assert err.value.status == 403 and call.call_count == 2 and provider.call_count == 3
    assert "synthetic-only-token" not in str(err.value) + caplog.text


def test_590_concurrent_reads_never_reuse_credentials_between_warehouses(settings, monkeypatch):
    barrier = Barrier(2)

    def provide(*, warehouse, **scope):
        barrier.wait(timeout=10)
        return "synthetic-" + warehouse

    def read(token, *, warehouse, **kwargs):
        assert token == "synthetic-" + warehouse
        return erp_client.OrderPage(({"shipping_warehouse": warehouse},), 1)

    settings.PLATFORM_ERP_TOKEN_PROVIDER = provide
    monkeypatch.setattr(erp_client, "orders", read)
    with ThreadPoolExecutor(max_workers=2) as pool:
        jobs = [pool.submit(fetch, ERP, warehouse=wh) for wh in ("W1", "W2")]
        assert [job.result().items[0]["shipping_warehouse"] for job in jobs] == ["W1", "W2"]
