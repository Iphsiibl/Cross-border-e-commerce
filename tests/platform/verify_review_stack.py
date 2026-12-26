"""在空白合成实例验证跨重启锁期、并发复核、导出与恢复。"""
import argparse
import csv
import io
import subprocess
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

from openpyxl import load_workbook

from verify_import_stack import call, proposed, source, start_demo
from verify_period_stack import check, load_period, plan
from verify_running_stack import wait_for_health


def exercise(login, *, inspect_first=None):
    user, peer = login("finance"), login("finance")
    load_period(user)
    first = plan(user)
    t1 = call(user, "periods", first, (201,))[1]
    check(t1, corrected=False)
    review = f"periods/{t1['id']}/review"
    ref = t1["settlement"]["differences"][0]["refs"][1]
    if inspect_first:
        inspect_first(user, t1, ref)
    query = dict(shop="US-01", revision=0)
    claim = dict(query, action="claim", ref=ref)
    call(login("viewer"), review, claim, (403,))
    assert call(user, review, claim)[1]["items"][0]["state"] == "claimed"
    call(user, review, dict(claim, action="close", revision=1, reason="无凭证", correction_id=t1["id"]), (409,))
    call(user, review, dict(claim, action="evidence", revision=1, reason="S3 合成凭证"))
    lock = dict(query, action="lock", confirm=True, previous_id=None)
    frozen = call(user, review, dict(lock, revision=2))[1]
    assert frozen["locked"]
    refunds = frozen["analysis"]["refunds"]
    for rows in refunds.values():
        assert len(rows) == 1 and rows[0]["ref"] == ref and rows[0]["amount"] == "-90"
    corrected = proposed(user, source("actual", "json", changed=True), reason="核实 S3 应扣 100")
    call(user, "imports/confirm", corrected, (201,))
    t2 = call(user, "periods", plan(user), (201,))[1]
    check(t2, corrected=True)
    assert t2["profit"] == t1["profit"]
    linked = call(user, f"periods/{t2['id']}/review", dict(lock, previous_id=t1["id"]))[1]
    assert linked["previous_id"] == t1["id"] and linked["locked"]
    verify = dict(claim, action="review", reason="逐项核平 S3", revision=3, correction_id=t2["id"])
    barrier = Barrier(2)

    def submit(client):
        barrier.wait(timeout=15)
        return call(client, review, verify, (200, 409))[0]

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(submit, [user, peer])) == [200, 409]
    closed = call(user, review, dict(verify, revision=4, action="close", reason="已核平并归档"))[1]
    assert closed["revision"] == 5 and closed["items"][0]["state"] == "closed"
    assert call(user, "periods", first)[1] == t1
    print("PASS T1 +10，S3 取证后 T2 核平，双会话并发复核唯一成功，关闭后复现 T1")
    return first, t1["id"], t2["id"]


def check_exports(user, reader, snapshot, corrected):
    path = f"periods/{snapshot['id']}/export?shop=US-01&fmt="
    call(reader, path + "xlsx", expected=(403,))
    call(user, path + "csv&sheet=summary&field=raw", expected=(400,))

    def get(suffix):
        with user.opener.open(user.base_url + "/api/" + path + suffix, timeout=30) as response:
            assert "no-store" in response.headers["Cache-Control"]
            return response.read()

    book = load_workbook(io.BytesIO(get("xlsx")), read_only=True)
    assert book.sheetnames == ["汇总", "利润", "差异", "未匹配", "待补"]
    tables = {}
    for sheet, name in zip(book, ("summary", "profit", "differences", "unmatched", "missing"), strict=True):
        csv_rows = list(csv.reader(io.StringIO(get("csv&sheet=" + name).decode("utf-8-sig"))))
        excel = [[str(x) if x is not None else "" for x in row] for row in sheet.values]
        assert csv_rows == excel, name
        headers, *rows = csv_rows
        tables[name] = [dict(zip(headers, row, strict=True)) for row in rows]
        assert {"来源标记", "快照号", "规则版本", "原始引用", "币种"} <= set(headers)
        for row in tables[name]:
            assert row["快照号"] == str(snapshot["id"]) and row["账期"] == snapshot["period"]
            assert row["店铺"] == snapshot["shop"] and row["观察截点"] == snapshot["cutoff"]
            assert row["锁定状态"] == "已锁定" and row["规则版本"] == snapshot["rule_version"]
            assert row["来源标记"] and row["原始引用"]
    book.close()
    total = tables["summary"][0]
    assert total["贡献利润"] == "380.00" and total["贡献率"] == "36.19%"
    assert total["预期"] == "820.00" and total["实际"] == ("820.00" if corrected else "830.00")
    assert len(tables["profit"]) == 2 and not tables["unmatched"]
    assert len(tables["differences"]) == (0 if corrected else 1)
    if not corrected:
        delta, = tables["differences"]
        assert delta["差额"] == "10.00" and "S3" in delta["原始引用"]
        assert delta["复核状态"] == "已关闭" and "S3 合成凭证" in delta["证据"]


def after_restart(login, first, original, corrected):
    user, reader, owner = login("finance"), login("viewer"), login("manager")
    for pk in (original, corrected):
        path = f"periods/{pk}?shop=US-01"
        call(owner, path, expected=(403,))
        data = call(reader, path)[1]
        check(data, corrected=pk == corrected)
        check_exports(user, reader, data, pk == corrected)
    assert call(user, "periods", first)[1]["id"] == original
    print("PASS 重启后 T1/T2 两本 Excel 与十份 CSV 表头、逐格、行数、合计与凭证，越权拒绝")
    target = {"id": call(owner, "maintenance/backup", {}, (201,))[1]["id"]}
    ticket = call(owner, "maintenance/preview", target)[1]
    assert ticket["counts"]["snapshots"] == 2
    call(owner, "maintenance/restore", dict(target, token=ticket["token"], confirm=True))
    state = call(login("viewer"), f"periods/{original}/review?shop=US-01")[1]
    assert state["locked"] and state["items"][0]["correction_id"] == corrected
    assert state["items"][0]["state"] == "closed" and len(state["events"]) == 5
    call(login("viewer"), f"periods/{original}/export?shop=US-01&fmt=xlsx", expected=(403,))
    assert call(login("finance"), "periods", first)[1]["id"] == original
    print("PASS 回切后 T1/T2 关联、复核链、查看者权限、幂等重跑")


def verify(project, port):
    owner, login = start_demo(project, port)
    keys = exercise(login)
    subprocess.run(["docker", "restart", project + "-app-1"], check=True, stdout=subprocess.DEVNULL)
    assert wait_for_health(owner)
    after_restart(login, *keys)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--project", required=True)
    parser.add_argument("--port", type=int, required=True)
    args = parser.parse_args()
    verify(args.project, args.port)
