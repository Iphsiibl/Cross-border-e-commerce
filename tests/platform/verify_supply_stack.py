"""仅在独立空白合成库执行采购并发、撤权、重启、回切。"""
import argparse
from concurrent.futures import ThreadPoolExecutor
import secrets
import subprocess
from threading import Barrier

from verify_import_stack import start_demo
from verify_record_stack import call
from verify_running_stack import Client, wait_for_health


def grant(owner, username, roles, revision=0, warehouses=()):
    call(owner, "duties", dict(username=username, shop="US-01", roles=roles, warehouses=list(warehouses),
                               revision=revision, reason="空白库合成演练"))


def load(client, domain="supply"):
    return call(client, f"domains/{domain}?shop=US-01")[1]


def add_user(owner, name, role="viewer"):
    credentials = dict(username=name, password="Aa!" + secrets.token_urlsafe(27))
    call(owner, "accounts", dict(credentials, role=role, workspace_code="DEMO", shop_codes=["US-01"]), (201,))
    user = Client(owner.base_url)
    user.prime()
    call(user, "auth/login", credentials)
    return user


def command(client, book, action, data=None, key=None, domain="supply", expected=(200,)):
    body = dict(shop="US-01", revision=book["revision"], action=action, key=key or action,
                data=data if data is not None else book["sample"][action])
    return call(client, f"domains/{domain}", body, expected)


def race(users, run):
    gate = Barrier(len(users))

    def submit(i):
        gate.wait(timeout=20)
        return run(users[i], i)

    with ThreadPoolExecutor(max_workers=len(users)) as pool:
        return list(pool.map(submit, range(len(users))))


def cycle(project, owner, login):
    subprocess.run(["docker", "restart", project + "-app-1"], check=True, stdout=subprocess.DEVNULL)
    assert wait_for_health(owner)
    owner = login("manager")
    target = {"id": call(owner, "maintenance/backup", {}, (201,))[1]["id"]}
    ticket = call(owner, "maintenance/preview", target)[1]
    call(owner, "maintenance/restore", dict(target, token=ticket["token"], confirm=True))


def high_value(owner, planner, reviewer, warehouses):
    controller, director = [add_user(owner, name) for name in ("controller", "director")]
    for role in ("controller", "director"):
        grant(owner, role, [role], warehouses=warehouses)
    book = load(planner)
    plan = book["sample"]["plan100"]
    plan.update(key="high", sku="HIGH-100")
    plan["rule"].update(unit_cost="8000", budget="1000000")
    quotes = book["sample"]["quotes"]
    quotes.update(plan_id=2)
    quotes["quotes"][0]["price"] = "8000"
    for action, data in (("plan", plan), ("quotes", quotes),
                         ("choose", dict(book["sample"]["choose"], plan_id=2)),
                         ("review_plan", dict(book["sample"]["review_plan"], plan_id=2)),
                         ("draft", dict(plan_id=2, key="PO-HIGH")), ("submit", dict(id=2))):
        book = command(planner, book, action, data, key="high-" + action)[1]
    decision = dict(id=2, reason="已核验合成凭据")
    command(director, book, "approve", decision, key="early", expected=(403,))
    for i, user in enumerate((reviewer, controller, director)):
        book = command(user, book, "approve", decision, key=f"high-approve-{i}")[1]
    book = command(planner, book, "execute", dict(id=2, scenario="unknown"), key="high-write")[1]
    assert book["state"]["purchases"][1]["status"] == "checking"
    return book


def verify(project, port):
    owner, login = start_demo(project, port)
    warehouses = ["CN", "OVERSEAS", "FBA"]
    grant(owner, "finance", ["planner", "buyer"], warehouses=warehouses)
    grant(owner, "viewer", ["manager"], warehouses=warehouses)
    planner, reviewer = login("finance"), login("viewer")
    book = load(planner)
    for action in ["plan", "quotes", "choose", "review_plan", "draft", "submit", "approve"]:
        user = reviewer if action == "approve" else planner
        data = book["sample"]["plan100" if action == "plan" else action]
        book = command(user, book, action, data)[1]
    grant(owner, "viewer", [], 1)
    command(planner, book, "execute", expected=(403,))
    grant(owner, "viewer", ["manager"], 2, warehouses)
    clients = [login("finance") for _ in range(5)]
    results = race(clients, lambda user, i: command(user, book, "execute", key=f"write{i}", expected=(200, 409)))
    assert sorted(code for code, _ in results) == [200, 409, 409, 409, 409]
    book = load(planner)
    order, = book["state"]["purchases"]
    assert order["receipt"] and sum(e["action_type"] == "erp_write" for e in order["events"]) == 1
    print("PASS 审批撤权拦截，五个独立会话并发执行只生成一张模拟单")
    book = command(planner, book, "ship")[1]
    results = race(clients, lambda user, i: command(user, book, "receive"))
    assert all(row["revision"] == book["revision"] + 1 for code, row in results)
    book = load(planner)
    for action in ("inspect", "stock"):
        book = command(planner, book, action)[1]
    order, = book["state"]["purchases"]
    assert (order["outstanding"], order["pending"], order["stocked"]) == (40, 5, 55)
    for action, qty in (("receive", 40), ("inspect", 45), ("stock", 45)):
        data = book["sample"][action].copy()
        data.update(qty=qty, evidence=data["evidence"] + "-2")
        book = command(planner, book, action, data, key=action + "-2")[1]
    book = command(planner, book, "close")[1]
    order, = book["state"]["purchases"]
    assert order["status"] == "closed" and order["stocked"] == 100
    book = high_value(owner, planner, reviewer, warehouses)
    cycle(project, owner, login)
    after = load(login("finance"))
    assert after["state"] == book["state"] and after["events"] == book["events"]
    call(login("viewer"), "domains/supply/export?shop=US-01", expected=(403,))
    planner = login("finance")
    after = command(planner, after, "verify", dict(id=2), key="query-after")[1]
    pending = after["state"]["purchases"][1]
    assert pending["status"] == "checking" and not pending["receipt"]
    command(planner, after, "execute", dict(id=2, scenario="normal"), key="no-retry", expected=(400,))
    assert not any(e["action_type"] == "erp_write" for e in pending["events"])
    print("PASS 高额三人审批，越级拒绝，恢复后未知回执仍只查证")
    print("PASS 同键收货五次只入账一次，部分到货、补齐关闭、重启与备份回切、越权导出拒绝")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--project", required=True)
    parser.add_argument("--port", type=int, required=True)
    args = parser.parse_args()
    verify(args.project, args.port)
