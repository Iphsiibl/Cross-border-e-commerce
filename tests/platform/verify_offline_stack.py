"""M1 专用无外网验收。构建完成后以全新内部网络、数据库与卷启动，结束时仅回收本次项目。"""
import io
import json
import os
from pathlib import Path
import re
import secrets
import subprocess
import sys
import tarfile
import time


def check_project(name):
    if not __debug__ or not re.fullmatch(r"m1verifyoffline[a-f0-9]{16}", name):
        raise ValueError("仅允许一次性断网测试实例，且必须启用断言。")


def _sync(admin, call):
    scope = dict(shop="US-01", warehouse="REPLAY", source="replay", scenario="repeat",
                 start="2026-11-10", end="2026-11-10")
    preview = call(admin, "sync/preview", scope)[1]
    job = call(admin, "sync/jobs", dict(scope, token=preview["token"]), (201,))[1]["id"]
    for _ in range(120):
        row, = call(admin, "sync/jobs")[1]["jobs"]
        if row["state"] == "completed":
            break
        time.sleep(0.4)
    assert row["id"] == job and row["state"] == "completed"
    assert row["processed"] == row["checkpoint"] == 200
    assert row["coverage"] == dict(normal=40, refund=40, cancelled=40, exception=40, other=40)
    print("PASS 独立工作进程处理离线重复页，合成订单五类各 40 条")


def _probe():
    from verify_review_stack import after_restart, exercise
    from verify_running_stack import Client, wait_for_health
    from verify_import_stack import call

    message = json.load(sys.stdin)
    check_project(message["project"])
    assert os.environ.get("PLATFORM_MODEL_ENABLED") == "0"
    url = "http://127.0.0.1:8000"
    guest = Client(url)
    assert wait_for_health(guest, attempts=60)
    guest.prime()
    creds = message["creds"]

    def login(name):
        client = Client(url)
        client.prime()
        call(client, "auth/login", creds[name])
        return client

    if "keys" in message:
        after_restart(login, *message["keys"])
        if message["operations"]:
            from verify_supply_stack import load
            market = load(login("finance"), "market")
            ads = load(login("finance"), "campaigns")
            assert market["state"]["reports"][-1]["score"] == "73.5"
            assert ads["state"]["proposals"][-1]["snapshot_id"] == message["keys"][2]
            assert not ads["links"]["inventory"]
            print("PASS 断网回切后保留选品历史和广告引用，库存权限仍已撤销")
        if message["service"]:
            from verify_care_stack import check_care
            check_care(login)
        report = call(login("manager"), "operations/summary")[1]
        assert report["tasks"]["total"] == 1 and report["model"]["calls"] == 0
        return

    assert call(guest, "setup/status")[1]["admin_exists"] is False
    call(guest, "setup", dict(creds["manager"], workspace_kind="demo"), (201,))
    admin = login("manager")
    for name in ("finance", "viewer"):
        call(admin, "accounts", dict(creds[name], workspace_code="DEMO", role=name,
                                     shop_codes=["US-01"]), (201,))
    demo = login("manager")
    call(demo, "demo/identities")
    call(demo, "demo/identity", {"username": "demo-operator"})
    inputs = dict(order_id="O1", sku="A-01", source_id="O1-001", as_of="2026-11-10",
                  sales="1000", discount="50", received="950", refund="100", cost="1400",
                  cost_currency="CNY", platform_fee="120", fulfillment_fee="80", ad_fee="150",
                  rate="7", rate_date="2026-11-10", rate_source="DEMO-FX", rate_version="FX1")
    for source in ("DEMO-FX", ""):
        preview = call(demo, "records/preview", dict(shop="US-01", inputs=dict(inputs, rate_source=source)))[1]
        assert preview["result"]["contribution_profit"] == ("300.00" if source else None)
    call(demo, "operations/summary", expected=(403,))
    assert call(admin, "operations")[1]["traces"]
    print("PASS 空库建号、演示身份切换、单笔 300.00 与缺汇率来源反例、核权")

    def inspect_first(user, snapshot, ref):
        quality = call(user, "imports/quality?shop=US-01&period=2026-11")[1]
        assert any(issue["record_id"] == "S3" for issue in quality["issues"])
        _sync(admin, call)
        query = f"periods/{snapshot['id']}/investigation?shop=US-01&ref={ref}"
        call(login("viewer"), query, expected=(403,))
        proof = call(user, query)[1]
        assert proof["mode"] == "rules" and proof["missing"] and proof["checklist"]
        refs = {line["id"] for line in snapshot["rows"]}
        assert {row["tool"] for row in proof["evidence"]} == {"orders", "rates", "settlements"}
        assert all(row["refs"] and set(row["refs"]) <= refs for row in proof["evidence"])
        report = call(admin, "operations/summary")[1]
        assert report["tasks"]["total"] == 1 and report["tasks"]["failed"] == 0
        assert report["interfaces"]["total"] >= 2 and report["interfaces"]["failed"] >= 1
        assert not report["model"]["enabled"] and report["model"]["calls"] == 0
        assert report["alerts"]
        print("PASS 质量报告、三类取证引用、规则降级、失败告警与零模型调用")

    keys = exercise(login, inspect_first=inspect_first)
    if message["operations"]:
        from verify_market_stack import exercise_market
        snapshot = call(login("finance"), f"periods/{keys[2]}?shop=US-01")[1]
        exercise_market(admin, login, snapshot)
    if message["service"]:
        from verify_care_stack import exercise_care
        exercise_care(admin, login, combined=True)
    print(json.dumps(keys))


def _scripts(*, operations=False, service=False):
    # 仅向一次性容器的临时目录传输本次验证所需脚本，不共享宿主机目录。
    stream = io.BytesIO()
    with tarfile.open(fileobj=stream, mode="w") as bundle:
        extra = ("market", "supply") if operations else ()
        if service:
            extra += ("care",)
        for name in ("offline", "review", "period", "import", "record", "running", *extra):
            file = Path(__file__).with_name(f"verify_{name}_stack.py")
            bundle.add(file, arcname="m1/" + file.name, recursive=False)
    return stream.getvalue()


def verify(*, operations=False, service=False):
    project = "m1verifyoffline" + secrets.token_hex(8)
    check_project(project)
    root = Path(__file__).resolve().parents[2]
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(("PLATFORM_", "COMPOSE_"))}
    env.update(COMPOSE_DISABLE_ENV_FILE="1", PLATFORM_DB_PASSWORD=secrets.token_hex(32),
               PLATFORM_SECRET_KEY=secrets.token_hex(40), PLATFORM_BACKUP_DIR="/var/lib/platform-backups")
    compose = ["compose", "-p", project, "-f", "deploy/compose/compose.yaml", "-f", "deploy/compose/offline.yaml"]

    def docker(*args, data=None, capture=True):
        return subprocess.run(["docker", *args], cwd=root, env=env, check=True, input=data,
                              stdout=subprocess.PIPE if capture else None, timeout=300).stdout

    def inspect(resource, name, template):
        result = docker(resource, "inspect", "--format", "{{json " + template + "}}", name)
        return json.loads(result)

    def isolated():
        networks = {project + "_platform", project + "_monitoring"}
        for name in networks:
            assert inspect("network", name, ".Internal") is True
        for service in ("db", "app", "worker", "collector", "jaeger"):
            container = project + "-" + service + "-1"
            attached = inspect("container", container, ".NetworkSettings.Networks")
            assert attached and set(attached) <= networks
            assert not any((inspect("container", container, ".NetworkSettings.Ports") or {}).values())
        print("PASS 五个服务只连接两个内部网络，无宿主机端口映射")

    app = project + "-app-1"
    payload = dict(project=project, operations=operations, service=service,
                   creds={n: dict(username=n, password="Tw!" + secrets.token_urlsafe(24))
                                           for n in ("manager", "viewer", "finance")})

    def phase():
        output = docker("exec", "-i", "-e", "PYTHONPATH=/app", app, "python", "/tmp/m1/verify_offline_stack.py",
                        "--probe", data=json.dumps(payload).encode())
        lines = output.decode().splitlines()
        for line in lines:
            if line.startswith("PASS "):
                print(line)
        return lines

    assert not docker(*compose, "ps", "-aq").strip()
    docker(*compose, "build", "app", "worker", capture=False)
    try:
        docker(*compose, "up", "-d", "--no-build", "--pull", "never", "--wait", capture=False)
        isolated()
        docker("cp", "-", app + ":/tmp", data=_scripts(operations=operations, service=service))
        payload["keys"] = json.loads(phase()[-1])
        docker("restart", app)
        isolated()
        phase()
        if service:
            from verify_care_stack import PRIVATE
            logs = subprocess.check_output(["docker", "logs", app], stderr=subprocess.STDOUT, env=env, timeout=30)
            assert PRIVATE.encode() not in logs
            print("PASS 维护回切后客服私有标记未进入应用日志，未实调模型或渠道")
    finally:
        docker(*compose, "down", "-v", capture=False)


if __name__ == "__main__":
    if sys.argv[1:] == ["--probe"]:
        _probe()
    elif sys.argv[1:] == ["--operations"]:
        verify(operations=True)
    elif sys.argv[1:] == ["--service"]:
        verify(operations=True, service=True)
    elif len(sys.argv) == 1:
        verify()
    else:
        raise SystemExit("仅支持自动新建的一次性本机项目。")
