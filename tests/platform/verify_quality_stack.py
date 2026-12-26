"""从独立空库验证手工费用与合成 ERP 文件的冲突。不得用于外部 ERP。"""
import argparse
from base64 import b64decode, b64encode
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import json
from threading import Barrier
import time

from verify_import_stack import call, proposed, source, start_demo


def expense(label, amount):
    data = source("fees", "json")
    first = json.loads(b64decode(data["content"]))[0]
    first.update(amount=amount, basis=label)
    return dict(data, source=label, content=b64encode(json.dumps([first]).encode()).decode())


def verify(project, port):
    owner, login = start_demo(project, port)
    users = login("finance"), login("finance")
    analyst, reader = users[0], login("viewer")
    root = "imports/quality"
    query = "?shop=US-01&period=2026-11"
    scope = dict(shop="US-01", period="2026-11")
    original = expense("手工台账", "1400")
    candidate = expense("合成 ERP 文件", "1450")
    call(analyst, "imports/confirm", proposed(analyst, original), (201,))
    rule = dict(scope, source=candidate["source"], field="fees.amount", version=0)
    call(analyst, root + "/rule", rule)
    report = call(analyst, "imports/preview", candidate)[1]
    assert report["blocked"] and report["rows"][0]["resolution"] == "review"
    assert "unlinked" in {i["type"] for i in report["issues"]}
    line = report["rows"][0]["line"]
    bound = dict(candidate, token=report["token"])
    call(analyst, "imports/confirm", dict(bound, links=[line]), (400,))
    call(analyst, root + "/review", dict(bound, line=line))
    current = call(reader, root + query)[1]
    case, = current["cases"]
    assert current["version"] == case["rule_version"] == 1
    assert case["state"] == "pending" and case["original_source"] == original["source"]
    when = datetime.now(timezone.utc) + timedelta(seconds=2)
    call(analyst, root + "/schedule", dict(scope, scheduled_at=when.isoformat()))
    for _ in range(50):
        scan, = call(reader, root + query)[1]["scans"]
        if scan["state"] == "completed":
            break
        time.sleep(0.3)
    assert scan["state"] == "completed" and scan["issues"] == current["issues"]
    print("PASS 费用冲突隔离、配置 v1、预检/使用前/后台定时检查关联失败")
    proof = dict(scope, id=case["id"], decision="adopt", reason="核对脱敏成本凭证 D-01")
    call(reader, root + "/resolve", proof, (403,))
    call(analyst, root + "/resolve", dict(proof, reason=""), (400,))
    before = dict(id=call(owner, "maintenance/backup", {}, (201,))[1]["id"])
    barrier = Barrier(2)

    def resolve(client):
        barrier.wait(timeout=10)
        return call(client, root + "/resolve", proof, (200, 409))[0]

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(resolve, users)) == [200, 409]
    after = call(reader, root + query)[1]
    assert after["cases"][0]["state"] == "adopted" and after["version"] == 2
    for version, expected in ((1, "1400"), (2, "1450")):
        item, = call(reader, "imports" + query + f"&version={version}")[1]["items"]
        assert item["values"]["amount"] == expected
    ticket = call(owner, "maintenance/preview", before)[1]
    assert ticket["counts"]["conflicts"] == 1
    call(owner, "maintenance/restore", dict(before, token=ticket["token"], confirm=True))
    reverted = call(login("viewer"), root + query)[1]
    assert reverted["cases"] == current["cases"] and reverted["scans"] == [scan]
    print("PASS 查看者和无依据拒绝、并发采纳仅一次、1400/1450 两版本、恢复到待核")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--project", required=True)
    parser.add_argument("--port", type=int, required=True)
    args = parser.parse_args()
    verify(args.project, args.port)
