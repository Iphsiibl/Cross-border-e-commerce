"""在全新 Compose 演示库验证 T-606。只操作本次创建的合成账号和文件。"""
import argparse
from concurrent.futures import ThreadPoolExecutor
import re
import secrets
import subprocess
import time

from verify_record_stack import call
from verify_running_stack import Client, wait_for_health


def verify(port, project):
    if not re.fullmatch("m1verify[a-z0-9]+", project):
        raise ValueError("须使用 m1verify 开头的新测试实例。")
    app = project + "-app-1"
    binding = subprocess.check_output(["docker", "port", app, "8000/tcp"], text=True)
    if binding.strip() != f"127.0.0.1:{port}":
        raise ValueError("端口与本机测试容器不符。")
    url = f"http://127.0.0.1:{port}"
    admin = Client(url)
    assert wait_for_health(admin)
    admin.prime()
    if call(admin, "setup/status")[1].get("admin_exists") is not False:
        raise RuntimeError("仅可在全新空白实例演练。")
    creds = {name: {"username": name, "password": "Ab!" + secrets.token_urlsafe(28)}
             for name in ("owner", "writer")}

    def login(name):
        client = Client(url)
        client.prime()
        call(client, "auth/login", creds[name])
        return client

    call(admin, "maintenance", expected=(403,))
    call(admin, "setup", dict(creds["owner"], workspace_kind="demo"), (201,))
    admin = login("owner")
    call(admin, "accounts", dict(creds["writer"], workspace_code="DEMO", role="finance",
                                  shop_codes=["US-01"]), (201,))
    writer = login("writer")
    call(writer, "maintenance/backup", {}, (403,))
    inputs = dict(order_id="O1", sku="A-01", source_id="O1-001", as_of="2026-11-10",
                  sales="1000", discount="50", received="950", refund="100", cost="1400",
                  cost_currency="CNY", platform_fee="120", fulfillment_fee="80", ad_fee="150",
                  rate="7", rate_date="2026-11-10", rate_source="DEMO-FX", rate_version="FX1")
    body = dict(shop="US-01", inputs=inputs)
    history = "records?shop=US-01"
    first = call(writer, "records", body, (201,))[1]
    assert first["result"]["contribution_profit"] == "300.00"
    item = call(admin, "maintenance/backup", {}, (201,))[1]
    assert call(admin, "maintenance")[1]["last_success"] == item
    target = {"id": item["id"]}
    report = call(admin, "maintenance/verify", target)[1]
    assert report["valid"] and report["counts"]["records"] == 1
    assert report == call(admin, "maintenance/verify", target)[1]
    print("PASS 管理员创建独立备份、越权拒绝、两次校验一致")

    def preview(client, selected):
        proof = call(client, "maintenance/preview", selected)[1]
        return dict(selected, token=proof["token"], confirm=True)

    action = preview(admin, target)
    call(admin, "maintenance/restore", dict(action, confirm=False), (400,))
    second = dict(body, inputs=dict(inputs, order_id="O2", source_id="O2-001"))
    call(writer, "records", second, (201,))
    assert call(writer, history)[1]["total"] == 2
    broken = call(admin, "maintenance/backup", {}, (201,))[1]
    broken_target = {"id": broken["id"]}
    broken_action = preview(admin, broken_target)
    assert re.fullmatch("[0-9a-f]{32}", broken["id"])
    subprocess.run(["docker", "exec", app, "python", "-c",
                    "import pathlib,sys; pathlib.Path('/var/lib/platform-backups',"
                    "sys.argv[1]+'.json').open('ab').write(b'!')", broken["id"]], check=True)
    call(admin, "maintenance/restore", broken_action, (400,))
    call(admin, "maintenance/verify", broken_target, (400,))
    assert call(writer, history)[1]["total"] == 2
    print("PASS 未确认与预览后损坏均不切换，原记录可查")
    action = preview(admin, target)
    rival = login("owner")
    other = preview(rival, target)
    # 保持只读表锁，令第一个恢复停在事务内。确认拿到独占咨询锁后再发起竞争。
    psql = ["docker", "exec", "-i", project + "-db-1", "psql", "-XAtq",
            "-U", "platform", "-d", "platform", "-v", "ON_ERROR_STOP=1"]
    with subprocess.Popen(psql, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True) as holder:
        holder.stdin.write("BEGIN; LOCK TABLE records_record IN SHARE MODE; SELECT 1;\n")
        holder.stdin.flush()
        assert holder.stdout.readline().strip() == "1"
        with ThreadPoolExecutor(max_workers=1) as pool:
            task = pool.submit(call, admin, "maintenance/restore", action)
            try:
                sql = ("SELECT count(*) FROM pg_locks WHERE locktype='advisory' "
                       "AND mode='ExclusiveLock' AND granted AND objid=606568;")
                for _ in range(40):
                    if subprocess.check_output(psql + ["-c", sql], text=True).strip() == "1":
                        break
                    time.sleep(0.05)
                else:
                    raise AssertionError("未观察到切换锁")
                for client, path, data in [(writer, "records", second),
                                           (rival, "maintenance/restore", other)]:
                    assert call(client, path, data, (503,))[1]["code"] == "maintenance_busy"
            finally:
                holder.stdin.write("ROLLBACK;\n")
                holder.stdin.flush()
            previous = task.result(timeout=30)[1]["previous_id"]
    for client in (admin, writer, rival):
        call(client, history, expected=(401,))
    admin, writer = login("owner"), login("writer")
    assert call(writer, history)[1]["total"] == 1
    assert call(writer, f"records/{first['id']}?shop=US-01")[1] == first
    call(writer, "records?shop=US-02", expected=(403,))
    state = call(admin, "maintenance")[1]
    assert sum(e["success"] and e["action"] == "restore" for e in state["events"]) == 1
    assert state["last_success"]["id"] == previous
    assert any(not e["success"] and e["backup_id"] == broken["id"] for e in state["events"])
    print("PASS 实际并发恢复与写入 503，仅切换一次，三会话失效，重登金额和权限一致")
    call(admin, "maintenance/restore", preview(admin, {"id": previous}))
    writer = login("writer")
    assert call(writer, history)[1]["total"] == 2
    third = dict(body, inputs=dict(inputs, order_id="O3", source_id="O3-001"))
    assert call(writer, "records", third, (201,))[1]["event"]["success"]
    assert call(writer, history)[1]["total"] == 3
    print("PASS 恢复前副本可回切，随后保存及审计成功")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--project", required=True)
    args = parser.parse_args()
    verify(args.port, args.project)
