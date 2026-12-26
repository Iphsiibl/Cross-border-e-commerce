"""在空白的本机 Compose 验收实例验证 T-605。只可用于专属合成数据库。"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import re
import secrets
import subprocess
from threading import Barrier

from verify_running_stack import Client, wait_for_health


def call(client: Client, path: str, payload=None, expected=(200,)):
    code, body, _ = client.call("/api/" + path, method="POST" if payload is not None else "GET",
                               payload=payload)
    if code not in expected:
        raise AssertionError((path, code, expected))
    return code, json.loads(body)


def verify(port: int, project: str) -> None:
    if not re.fullmatch("m1verify[a-z0-9]+", project):
        raise ValueError("请使用 m1verify 开头的专属测试项目。")
    container = project + "-app-1"
    binding = subprocess.check_output(["docker", "port", container, "8000/tcp"], text=True)
    if binding.strip() != f"127.0.0.1:{port}":
        raise ValueError("端口与指定的本机测试容器不一致。")
    url = f"http://127.0.0.1:{port}"
    admin = Client(url)
    if not wait_for_health(admin):
        raise RuntimeError("测试实例未就绪。")
    admin.prime()
    if call(admin, "setup/status")[1].get("admin_exists") is not False:
        raise RuntimeError("仅可在空白演示环境运行。")
    credentials = {name: {"username": name, "password": "X!" + secrets.token_urlsafe(24)}
                   for name in ("owner", "analyst", "reader")}

    def login(name):
        client = Client(url)
        client.prime()
        call(client, "auth/login", credentials[name])
        return client

    call(admin, "setup", dict(credentials["owner"], workspace_kind="demo"), (201,))
    admin = login("owner")
    for name, role in (("analyst", "finance"), ("reader", "viewer")):
        call(admin, "accounts", dict(credentials[name], workspace_code="DEMO", role=role,
                                     shop_codes=["US-01"]), (201,))
    clients = [login("analyst"), login("analyst")]
    viewer = login("reader")
    inputs = dict(order_id="O1", sku="A-01", source_id="O1-001", as_of="2026-11-10",
                  sales="1000", discount="50", received="950", refund="100", cost="1400",
                  cost_currency="CNY", platform_fee="120", fulfillment_fee="80", ad_fee="150",
                  rate="7", rate_date="2026-11-10", rate_source="DEMO-FX", rate_version="FX1")
    body = dict(shop="US-01", inputs=inputs)
    history = "records?shop=US-01"
    _, preview = call(clients[0], "records/preview", body)
    assert preview["result"]["contribution_profit"] == "300.00"
    assert call(viewer, history)[1]["total"] == 0
    assert "id" not in call(viewer, "records", body, (403,))[1]
    assert "total" not in call(viewer, "records?shop=US-02", expected=(403,))[1]

    def race(path, versions, expected):
        gate = Barrier(2)

        def submit(i):
            gate.wait(timeout=15)
            return call(clients[i], path, dict(body, inputs=versions[i]), expected)

        with ThreadPoolExecutor(max_workers=2) as pool:
            responses = list(pool.map(submit, range(2)))
        assert sorted(code for code, _ in responses) == sorted(expected)
        return dict(responses)

    created = race("records", [inputs, inputs], (200, 201))
    first = created[201]
    assert created[200]["id"] == first["id"] and first["result"] == preview["result"]
    assert first["event"]["success"] and first["event"]["actor"] == "analyst"
    print("PASS 预览只读、越权拒绝、并发保存唯一、审计与预览结果一致")
    missing = dict(inputs, rate_source="", order_id="pending", source_id="pending-001")
    _, partial = call(clients[0], "records", dict(body, inputs=missing), (201,))
    assert partial["status"] == "待补" and partial["result"]["contribution_profit"] is None
    path = f"records/{partial['id']}/revise"
    changed = race(path, [dict(missing, rate_source=s) for s in ("DEMO-FX", "DEMO-FX-2")], (201, 409))
    assert changed[409]["reload_id"] == changed[201]["id"]
    assert changed[201]["previous_id"] == partial["id"] and changed[201]["status"] == "已保存"
    _, board = call(clients[0], "workbench")
    assert len(board["recent"]) == 2 and not board["incomplete"]
    assert len(board["notifications"]) == 3
    notice = board["notifications"][0]["id"]
    call(clients[0], f"workbench/notifications/{notice}/read", {})
    print("PASS 补齐缺项、同版修订仅一次成功、409 指向新版本、通知去重")
    subprocess.run(["docker", "restart", container], check=True, capture_output=True, timeout=90)
    assert wait_for_health(admin)
    for client in [viewer, admin, *clients]:
        call(client, history, expected=(401,))
    reader, writer = login("reader"), login("analyst")
    assert call(reader, history)[1]["total"] == 3
    for row in (first, partial, changed[201]):
        assert call(reader, f"records/{row['id']}?shop=US-01")[1] == row
    _, board = call(writer, "workbench")
    assert [n["id"] for n in board["notifications"] if n["read"]] == [notice]
    print("PASS 重启前四个会话均失效，重登后原输入、历史、结果、审计与已读状态完整")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--project", required=True)
    args = parser.parse_args()
    verify(args.port, args.project)
