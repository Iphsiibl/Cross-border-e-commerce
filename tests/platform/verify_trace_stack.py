"""只对本轮新建的空白合成实例核验本机链路、授权及采集侧故障。"""
import argparse
import errno
import json
import re
import secrets
import socket
import subprocess
import time
from threading import Barrier
from concurrent.futures import ThreadPoolExecutor

from verify_record_stack import call
from verify_running_stack import Client, wait_for_health


def inspect_container(name, field):
    return json.loads(subprocess.check_output(
        ["docker", "inspect", "--format", "{{json ." + field + "}}", name], text=True
    ))


def check_refusal():
    with socket.socket() as client:
        # Windows 回环拒绝可能需超过两秒。仅 10061 / ECONNREFUSED 是通过证据。
        client.settimeout(10)
        result = client.connect_ex(("127.0.0.1", 16686))
        if result not in (errno.ECONNREFUSED, 10061):
            raise RuntimeError(f"未证实 Jaeger 拒绝直连，连接结果 {result}")


def exhausted_budget(name):
    restarts = inspect_container(name, "RestartCount")
    budget = inspect_container(name, "HostConfig.RestartPolicy.MaximumRetryCount")
    return (inspect_container(name, "State.Status") == "exited"
            and budget > 0 and restarts == budget)


def verify(port, project, disabled=False, exhausted=False):
    if not __debug__:
        raise RuntimeError("验收必须启用 Python 断言。")
    if not re.fullmatch("m1verify[a-z0-9]+", project):
        raise ValueError("须使用 m1verify 开头的专属合成项目。")
    app, collector, jaeger = (project + "-" + name + "-1" for name in ("app", "collector", "jaeger"))
    if inspect_container(app, "NetworkSettings.Ports").get("8000/tcp") != [
        {"HostIp": "127.0.0.1", "HostPort": str(port)}
    ]:
        raise RuntimeError("专属回环端口与实际绑定不符。")
    for container in (collector, jaeger):
        mapping = inspect_container(container, "NetworkSettings.Ports")
        assert not any(mapping.values())
        if exhausted and container == collector:
            assert exhausted_budget(collector)
        else:
            assert inspect_container(container, "State.Running")
        print("PASS", container, "宿主机端口映射", mapping)
    check_refusal()
    print("PASS 宿主机直连 127.0.0.1:16686 被拒")
    url = f"http://127.0.0.1:{port}"
    guest = Client(url)
    assert wait_for_health(guest)
    guest.prime()
    if call(guest, "setup/status")[1].get("admin_exists") is not False:
        raise RuntimeError("需要全新空白库。")
    credentials = {name: dict(username=name, password="Z!" + secrets.token_urlsafe(24))
                   for name in ("owner", "finance")}

    def login(name):
        client = Client(url)
        client.prime()
        call(client, "auth/login", credentials[name])
        return client

    call(guest, "setup", dict(credentials["owner"], workspace_kind="demo"), (201,))
    admin, demo = login("owner"), login("owner")
    call(admin, "accounts", dict(credentials["finance"], workspace_code="DEMO",
                                 role="finance", shop_codes=["US-01"]), (201,))
    finance = login("finance")
    call(demo, "demo/identities")
    call(demo, "demo/identity", {"username": "demo-operator"})
    for client in (guest, finance, demo):
        assert client.call("/operations")[0] == 403
        call(client, "operations", expected=(403,))
    signature = "private-order-" + secrets.token_hex(10)
    inputs = dict(order_id=signature, sku="A-01", source_id="O1-001", as_of="2026-11-10",
                  sales="1000", discount="50", received="950", refund="100", cost="1400",
                  cost_currency="CNY", platform_fee="120", fulfillment_fee="80", ad_fee="150",
                  rate="7", rate_date="2026-11-10", rate_source="DEMO-FX", rate_version="FX1")
    body = dict(shop="US-01", inputs=inputs)
    preview = call(demo, "records/preview", body)[1]
    assert preview["result"]["contribution_profit"] == "300.00"
    missing = dict(body, inputs=dict(inputs, rate_source=""))
    row = call(demo, "records", missing, (201,))[1]
    assert row["status"] == "待补" and row["event"]["success"]
    state = call(admin, "operations")[1]
    assert signature not in str(state)
    assert all(state["metrics"][k] for k in ("cpu", "memory", "disk", "database"))
    trace = next(t for t in state["traces"] if t["failed_at"] == "calculate")
    trace_id = trace["trace_id"]
    names = [s["name"] for s in trace["steps"]]
    assert names == ["authorize", "validate", "calculate", "present", "persist", "audit"]
    assert trace["slowest"] in names and all(s["duration_ms"] >= 0 for s in trace["steps"])
    assert any(log["trace_id"] == trace_id and log["code"] == "missing_rate" for log in state["logs"])
    print("PASS 六类指标与日志、缺来源真实六步、失败位置和关联日志")
    target = "/operations/jaeger/"
    query = target + "api/v3/traces/" + trace_id
    for client in (guest, finance, demo):
        for path in (target + "trace/" + trace_id, query):
            assert client.call(path)[0] == 403

    def read_one(tid, barrier=None):
        client = login("owner")
        if barrier:
            barrier.wait(timeout=10)
        result = call(client, "operations?trace_id=" + tid)[1]
        assert {t["trace_id"] for t in result["traces"]} == {tid}
        assert {log["trace_id"] for log in result["logs"]} == {tid}

    ids = [t["trace_id"] for t in state["traces"][:2]]
    assert len(set(ids)) == 2
    barrier = Barrier(2)
    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(read_one, ids, [barrier, barrier]))
    if not disabled and not exhausted:
        assert not state["degraded"] and trace["exported"]
        for _ in range(12):
            status, raw, _ = admin.call(query)
            if status == 200:
                break
            time.sleep(0.25)
        assert status == 200 and signature not in raw and trace_id in raw
        assert all(name in raw for name in names)
        assert admin.call(target + "trace/" + trace_id)[0] == 200
        print("PASS 采集器到 Jaeger，管理员单链路查询，普通账号和匿名直链拒绝")
        subprocess.run(["docker", "stop", collector], capture_output=True, check=True, timeout=45)
    else:
        assert state["degraded"] and not trace["exported"]
    assert call(demo, "records/preview", body)[1] == preview
    change = dict(body, inputs=dict(inputs, source_id="O1-002"))
    saved = call(demo, "records", change, (201,))[1]
    assert saved["event"]["success"] and saved["result"] == preview["result"]
    degraded = call(admin, "operations")[1]
    assert degraded["degraded"] and degraded["alerts"] and signature not in str(degraded)
    assert not degraded["traces"][0]["exported"]
    read_one(degraded["traces"][0]["trace_id"])
    assert any(n["target"] == "#operations" for n in call(admin, "workbench")[1]["notifications"])
    if exhausted:
        assert exhausted_budget(collector)
        print("PASS 采集器用尽重启次数后持续停止，业务服务仍可用")
    print("PASS", "手动关闭" if disabled else "采集器不可用", "降级、持续告警、日志、计算与审计")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--project", required=True)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--disabled", action="store_true")
    mode.add_argument("--exhausted", action="store_true")
    args = parser.parse_args()
    verify(args.port, args.project, args.disabled, args.exhausted)
