"""在独立空库跑同步进程。只对该测试项目的合成账号变更授权及控制 worker。"""
import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import re
import secrets
import subprocess
import time

from verify_record_stack import call
from verify_running_stack import Client, wait_for_health


def verify(project, port):
    if not __debug__ or not re.fullmatch("m1verify[a-z0-9]+", project):
        raise RuntimeError("需要启用断言，且仅支持独立 m1verify 测试项目。")
    app = project + "-app-1"
    worker = project + "-worker-1"

    def docker(*args):
        return subprocess.check_output(["docker", *args], text=True, timeout=50).strip()

    if docker("port", app, "8000/tcp") != f"127.0.0.1:{port}":
        raise RuntimeError("容器端口与项目不匹配。")
    url = f"http://127.0.0.1:{port}"
    client = Client(url)
    if not wait_for_health(client):
        raise RuntimeError("应用未启动。")
    client.prime()
    if call(client, "setup/status")[1].get("admin_exists") is not False:
        raise RuntimeError("仅在空白实例运行。")
    auth = dict(username="owner", password="Ad!" + secrets.token_urlsafe(27))
    call(client, "setup", dict(auth, workspace_kind="demo"), (201,))
    call(client, "auth/login", auth)
    root = "sync/jobs"

    def submit(scenario, scheduled_at=""):
        body = dict(shop="US-01", warehouse="REPLAY", source="replay", scenario=scenario,
                    start="2026-11-10", end="2026-11-10", scheduled_at=scheduled_at)
        preview = call(client, "sync/preview", body)[1]
        assert preview["total"] == 200 and preview["source"] == "replay"
        return call(client, root, dict(body, token=preview["token"]), (201,))[1]["id"]

    def row(pk):
        return next(item for item in call(client, root)[1]["jobs"] if item["id"] == pk)

    def wait(pk, *states):
        for _ in range(180):
            item = row(pk)
            if item["state"] in states:
                return item
            time.sleep(0.25)
        raise AssertionError((pk, item["state"], item["checkpoint"], item["reason"]))

    def once():
        docker("exec", app, "python", "manage.py", "sync_worker", "--once")

    def shell(code):
        return docker("exec", app, "python", "manage.py", "shell", "-c", code).splitlines()[-1]

    for _ in range(30):
        if "sync_worker ready" in docker("logs", "--tail", "10", worker):
            break
        time.sleep(0.5)
    else:
        raise RuntimeError("后台进程尚未就绪。")
    docker("stop", worker)
    assert docker("inspect", "--format", "{{.State.ExitCode}}", worker) == "0"
    first = submit("repeat")
    assert row(first)["processed"] == 0
    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(lambda _: once(), range(2)))
    page = row(first)
    assert page["processed"] == page["checkpoint"] == 50
    call(client, f"{root}/{first}/pause", {})
    once()
    assert row(first)["state"] == "paused" and row(first)["processed"] == 50
    call(client, f"{root}/{first}/resume", {})
    docker("start", worker)
    result = wait(first, "completed")
    assert result["processed"] == result["checkpoint"] == 200
    assert result["trace_id"] == page["trace_id"]
    assert result["coverage"] == dict(normal=40, refund=40, cancelled=40, exception=40, other=40)
    print("PASS 并发领取、暂停、独立进程重启、重叠页去重和追踪关联", result["coverage"])
    planned = (datetime.now(timezone.utc) + timedelta(seconds=5)).isoformat()
    late = submit("refund", planned)
    assert row(late)["processed"] == 0
    change = wait(late, "completed")
    assert change["processed"] == 200 and change["coverage"]["refund"] == 41
    assert change["coverage"]["normal"] == 39
    limited = wait(submit("rate"), "completed")
    assert limited["processed"] == 200
    drift = wait(submit("drift"), "incomplete")
    assert drift["checkpoint"] == 50
    renamed = wait(submit("renamed"), "failed")
    assert renamed["checkpoint"] == 50 and renamed["reason"]
    notices = call(client, "workbench")[1]["notifications"]
    assert len([n for n in notices if n["target"] == "#sync"]) == 3
    print("PASS 定时回查、延迟退款、限流、量变及改名停在首个检查点、3 条通知")
    docker("stop", worker)
    pk = submit("normal")
    once()
    assert row(pk)["processed"] == 50
    shell("from accounts.models import WorkspaceMembership as M; "
          "print(M.objects.filter(initial_admin=True).update(is_active=False))")
    time.sleep(2)
    once()
    check = shell(f"from syncjobs.models import Job,SyncOrder; j=Job.objects.get(pk={int(pk)}); "
                  "print(j.state,j.processed,SyncOrder.objects.filter(job=j).count())")
    assert check in ("failed 50 50", "cancelled 50 50"), check
    print("PASS 首次检查点后撤权，续跑停止且明细仍为 50")
    docker("start", worker)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--project", required=True)
    parser.add_argument("--port", type=int, required=True)
    args = parser.parse_args()
    verify(args.project, args.port)
