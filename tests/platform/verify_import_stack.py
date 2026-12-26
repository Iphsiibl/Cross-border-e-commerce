"""仅对空白本机合成库验证导入、竞争、更正与备份回切。"""
from __future__ import annotations

import argparse
from base64 import b64encode
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
import json
from pathlib import Path
import re
import secrets
import subprocess
import sys
from threading import Barrier

from verify_record_stack import call
from verify_running_stack import Client, wait_for_health

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "apps" / "platform"))
from imports.samples import sample_file


def source(kind, fmt="csv", *, changed=False, rename=""):
    raw = sample_file(kind, fmt)
    if changed:
        rows = json.loads(raw)
        s3, = (r for r in rows if r["record_id"] == "S3")
        assert s3["amount"] == "90"
        s3["amount"] = "100"
        raw = json.dumps(rows, ensure_ascii=False).encode()
    return dict(shop="US-01", source="合成样例 A", kind=kind, period="2026-11",
                fmt=fmt, filename=rename + kind + "." + fmt,
                content=b64encode(raw).decode("ascii"), sheet=kind if fmt == "xlsx" else None,
                mapping={}, units={})


def proposed(user, body, *, reason=""):
    _, preview = call(user, "imports/preview", body)
    linked = [row["line"] for row in preview["rows"] if row["status"] == "conflict"
              and body["kind"] == "orders"]
    return dict(body, token=preview["token"], links=linked, reason=reason)


def compete(users, payloads, allowed):
    barrier = Barrier(2)

    def submit(i):
        barrier.wait(timeout=15)
        return call(users[i], "imports/confirm", payloads[i], allowed)

    with ThreadPoolExecutor(max_workers=2) as pool:
        return list(pool.map(submit, range(2)))


def start_demo(project, port):
    if not __debug__ or not re.fullmatch("m1verify[a-z0-9]+", project):
        raise RuntimeError("需要启用断言，并指定独立的 m1verify 测试实例。")
    binding = subprocess.check_output(["docker", "port", project + "-app-1", "8000/tcp"], text=True)
    if binding.strip() != f"127.0.0.1:{port}":
        raise RuntimeError("测试实例与端口不一致。")
    url = f"http://127.0.0.1:{port}"
    manager = Client(url)
    if not wait_for_health(manager):
        raise RuntimeError("本机实例未就绪。")
    manager.prime()
    if call(manager, "setup/status")[1].get("admin_exists") is not False:
        raise RuntimeError("仅可用于新建空白合成库。")
    creds = {u: dict(username=u, password="Wa!" + secrets.token_urlsafe(27))
             for u in ("manager", "finance", "viewer")}

    def login(name):
        client = Client(url)
        client.prime()
        call(client, "auth/login", creds[name])
        return client

    call(manager, "setup", dict(creds["manager"], workspace_kind="demo"), (201,))
    manager = login("manager")
    for name in ("finance", "viewer"):
        call(manager, "accounts", dict(creds[name], workspace_code="DEMO", role=name,
                                       shop_codes=["US-01"]), (201,))
    return manager, login


def verify(project, port):
    manager, login = start_demo(project, port)
    users = login("finance"), login("finance")
    finance, viewer = users[0], login("viewer")
    path = "imports?shop=US-01"
    call(viewer, "imports/preview", source("orders"), (403,))
    call(manager, "imports/preview", source("orders"), (403,))
    call(finance, "imports?shop=US-02", expected=(403,))
    call(viewer, "imports/export?shop=US-01", expected=(403,))
    inputs = dict(order_id="O1", sku="A-01", source_id="O1-001", as_of="2026-11-10",
                  sales="1000", discount="50", received="950", refund="100", cost="1400",
                  cost_currency="CNY", platform_fee="120", fulfillment_fee="80", ad_fee="150",
                  rate="7", rate_date="2026-11-10", rate_source="DEMO-FX", rate_version="FX1")
    saved = call(finance, "records", dict(shop="US-01", inputs=inputs), (201,))[1]
    candidate = proposed(finance, source("orders"))
    assert len(candidate["links"]) == 1 and not call(viewer, path)[1]["items"]
    call(finance, "imports/confirm", candidate, (201,))
    payloads = [proposed(c, source("fees", "xlsx", rename=str(i))) for i, c in enumerate(users)]
    replies = compete(users, payloads, (200, 201, 409))
    assert sum(code == 201 for code, _ in replies) == 1
    for kind, fmt in (("rates", "csv"), ("expected", "xlsx"), ("actual", "json")):
        call(finance, "imports/confirm", proposed(finance, source(kind, fmt)), (201,))
    initial = call(viewer, path)[1]
    assert Counter(row["kind"] for row in initial["items"]) == {
        "orders": 2, "fees": 8, "rates": 1, "expected": 4, "actual": 4,
    }
    order, = [r for r in initial["items"] if r["kind"] == "orders" and r["record_id"] == "O1-001"]
    assert str(order["manual_id"]) == str(saved["id"])
    print("PASS 手录 O1 关联、三种格式、改名并发重传、19 条明细及角色与跨店拒绝")

    def debit(data):
        row, = [r for r in data["items"] if r["kind"] == "actual" and r["record_id"] == "S3"]
        return Decimal(row["values"]["amount"])

    assert debit(initial) == 90
    target = {"id": call(manager, "maintenance/backup", {}, (201,))[1]["id"]}
    corrected = source("actual", "json", changed=True)
    call(finance, "imports/confirm", proposed(finance, corrected), (400, 409))
    changes = [proposed(c, corrected, reason="合成凭证 S3") for c in users]
    replies = compete(users, changes, (201, 409))
    assert sorted(code for code, _ in replies) == [201, 409]
    assert debit(call(viewer, path)[1]) == 100
    old_path = path + "&version=" + str(initial["version"])
    assert debit(call(viewer, old_path)[1]) == 90
    status, export, _ = finance.call("/api/imports/export?shop=US-01&kind=actual")
    assert status == 200 and "S3" in export and "100" in export
    print("PASS S3 无理由拒绝、并发更正一胜、旧版 90 与新版 100、授权导出")
    proof = call(manager, "maintenance/preview", target)[1]
    assert proof["counts"]["imports"] == 19
    call(manager, "maintenance/restore", dict(target, token=proof["token"], confirm=True))
    assert debit(call(login("viewer"), path)[1]) == 90
    print("PASS 跨批次备份恢复至初版，重登后范围及金额正确")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--project", required=True)
    args = parser.parse_args()
    verify(args.project, args.port)
