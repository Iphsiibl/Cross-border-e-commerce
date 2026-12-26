"""合成账期 A。只操作独立 m1verify 空白库，拒绝其他环境。"""
import argparse
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

from verify_import_stack import call, proposed, source, start_demo


QUERY = "?shop=US-01&period=2026-11"
DETAIL = "?shop=US-01"


def load_period(analyst):
    inputs = dict(order_id="O1", sku="A-01", source_id="O1-001", as_of="2026-11-10",
                  sales="1000", discount="50", received="950", refund="100", cost="1400",
                  cost_currency="CNY", platform_fee="120", fulfillment_fee="80", ad_fee="150",
                  rate="7", rate_date="2026-11-10", rate_source="DEMO-FX", rate_version="FX1")
    saved = call(analyst, "records", dict(shop="US-01", inputs=inputs), (201,))[1]
    for kind, fmt in [("orders", "csv"), ("fees", "xlsx"), ("rates", "csv"),
                      ("expected", "xlsx"), ("actual", "json")]:
        call(analyst, "imports/confirm", proposed(analyst, source(kind, fmt)), (201,))
    return saved["id"]


def plan(analyst):
    data = call(analyst, "periods" + QUERY)[1]
    return {key: data[key] for key in ("shop", "period", "timezone", "currency", "version", "cutoff")}


def check(snapshot, *, corrected):
    assert snapshot["version"] == (6 if corrected else 5)
    assert len(snapshot["rows"]) == 19 and snapshot["rule_version"]
    profit = snapshot["profit"]
    group, = profit["groups"]
    assert (group["net_sales"], group["contribution_profit"], group["contribution_rate"]) == (
        "1050.00", "380.00", "36.19%")
    orders = {item["order_no"]: item for item in profit["orders"]}
    assert orders["O1"]["contribution_profit"] == "300.00" and orders["O2"]["contribution_profit"] == "80.00"
    assert orders["O1"]["rate"]["rate_source"] == "DEMO-FX"
    settlement = snapshot["settlement"]
    totals, = settlement["totals"]
    assert (totals["expected"], totals["actual"]) == ("820.00", "820.00" if corrected else "830.00")
    assert len(settlement["matched"]) == 4 and not settlement["unmatched"] and "O1" in settlement["expanded"]
    if corrected:
        assert not settlement["differences"]
    else:
        delta, = settlement["differences"]
        assert (delta["order_record_id"], delta["settlement_record_id"], delta["difference"]) == ("P3", "S3", "10.00")
        assert delta["pending_review"] and not delta["rate_version"]


def verify(project, port):
    owner, login = start_demo(project, port)
    analyst, peer, auditor = (login("finance") for _ in range(3))
    reader = login("viewer")
    record = load_period(analyst)
    first = plan(analyst)
    call(reader, "periods", first, (403,))
    call(owner, "periods", first, (403,))
    call(analyst, "periods", dict(first, version=6), (409,))
    adjusted = proposed(auditor, source("actual", "json", changed=True), reason="合成 S3 更正凭证")
    barrier = Barrier(3)

    def submit(client):
        barrier.wait(timeout=15)
        if client is auditor:
            return call(client, "imports/confirm", adjusted, (201,))
        return call(client, "periods", first, (200, 201))

    with ThreadPoolExecutor(max_workers=3) as pool:
        one, two, _ = pool.map(submit, (analyst, peer, auditor))
    assert sorted([one[0], two[0]]) == [200, 201]
    original = one[1]
    assert original == two[1] == call(analyst, "periods", first)[1]
    assert any(str(row["manual_id"]) == str(record) for row in original["rows"])
    check(original, corrected=False)
    print("PASS T1 与 S3 更正并发，重复快照唯一，利润 380.00 / 36.19%，四对匹配，P3/S3 +10.00")
    revision = call(analyst, "periods", plan(analyst), (201,))[1]
    check(revision, corrected=True)
    assert revision["profit"] == original["profit"]
    path = f"periods/{original['id']}" + DETAIL
    assert call(reader, path)[1] == original
    target = {"id": call(owner, "maintenance/backup", {}, (201,))[1]["id"]}
    ticket = call(owner, "maintenance/preview", target)[1]
    assert ticket["counts"]["snapshots"] == 2
    call(owner, "maintenance/restore", dict(target, token=ticket["token"], confirm=True))
    assert call(login("viewer"), path)[1] == original
    print("PASS T2 两侧 820.00，利润不变，查看者只读，双版本备份恢复可重查")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--project", required=True)
    parser.add_argument("--port", type=int, required=True)
    args = parser.parse_args()
    verify(args.project, args.port)
