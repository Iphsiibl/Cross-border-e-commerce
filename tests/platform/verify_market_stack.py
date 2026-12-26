"""仅对独立空白演示实例运行。使用合成文件和本地响应，禁止外部请求。"""
import argparse

from verify_import_stack import start_demo
from verify_period_stack import load_period, plan
from verify_record_stack import call
from verify_supply_stack import command, cycle, grant, load, race


def perform(user, book, action, sample=None, *, domain="market", expected=(200,), **overrides):
    data = dict(book["sample"][sample or action], **overrides)
    key = f"{action}-{book['revision']}"
    return command(user, book, action, data, key, domain, expected)[1]


def marketing(owner, user):
    book = load(user, "market")
    for action in ("permit", "collect", "page", "file"):
        book = perform(user, book, action if action == "permit" else "collect", action)
    book = perform(user, book, "run")
    book = perform(user, book, "run", "full")
    five, full = book["state"]["reports"]
    assert len(five["stages"]) == 9 and five["score"] is None
    assert full["score"] == "73.5" and full["evidence_count"] == 1
    for action in ("decide", "launch", "retrospect"):
        book = perform(user, book, action)
    book = perform(user, book, "collect", "manual")
    book = perform(user, book, "run", "full")
    waiting = book["state"]["reports"][-1]
    assert waiting["pending"] and waiting["score"] is None
    book = perform(user, book, "resolve")
    book = perform(user, book, "run", "full")
    assert book["state"]["reports"][-1]["score"] == "73.5"
    assert book["state"]["reports"][-2] == waiting
    for sample in ("rate", "empty", "denied"):
        book = perform(user, book, "collect", sample)
    batches = book["state"]["batches"][-3:]
    assert [(b["status"], b["attempts"]) for b in batches] == [("limited", 3), ("isolated", 1), ("denied", 1)]
    count = call(owner, "domain-notices")[1]["sources"]
    assert count and count == len(book["state"]["alerts"])
    print("PASS 许可、三路回放、两版报告、人工决策、上市复盘、故障隔离和管理员提醒")
    return book


def campaigns(owner, user, login, snapshot=None):
    if snapshot is None:
        load_period(user)
        snapshot = call(user, "periods", plan(user), (201,))[1]
    supply = load(user)
    stock = supply["sample"]["plan100"]
    stock.update(sku="A-01", as_of="2026-11-30", shipments=[], source="独立库存演练")
    stock["stock"]["FBA"]["transit"] = 0
    command(user, supply, "plan", stock)

    def act(book, action, sample=None, **changes):
        return perform(user, book, action, sample, domain="campaigns", **changes)

    book = load(user, "campaigns")
    assert len(book["links"]["inventory"]) == 1
    assert snapshot["id"] in {p["snapshot_id"] for p in book["links"]["profits"]}
    book = act(book, "report")
    assert book["state"]["reports"][0]["groups"][0]["acos"] == "16.00%"
    book = act(book, "propose")
    act(book, "decide", expected=(403,))
    users = [login("viewer") for _ in range(2)]
    results = race(users, lambda client, i: command(
        client, book, "decide", key=f"approve-{i}", domain="campaigns", expected=(200, 409)))
    assert sorted(code for code, _ in results) == [200, 409]
    book = act(load(user, "campaigns"), "report", "after")
    book = act(book, "record", promotion=True)
    review, = book["state"]["experiments"]
    assert "促销" in review["conclusion"] and review["rollback"]
    book = act(book, "report", "linked_report")
    book = act(book, "propose", "linked_propose", report_id=3, snapshot_id=snapshot["id"])
    linked = book["state"]["proposals"][-1]
    assert linked["plan_id"] == 1 and linked["snapshot_id"] == snapshot["id"]
    grant(owner, "finance", ["operator", "ads_lead"], 1)
    visible = load(user, "campaigns")
    assert not visible["links"]["inventory"] and "独立库存演练" not in str(visible["state"])
    print("PASS 同窗合计 16.00%、自审拒绝、并发仅一批、促销干扰、同范围库存与利润引用及撤权")
    return book


def exercise_market(owner, login, snapshot=None):
    grant(owner, "finance", ["operator", "ads_lead", "planner"], warehouses=["CN", "OVERSEAS", "FBA"])
    grant(owner, "viewer", ["ads_lead"])
    user = login("finance")
    market = marketing(owner, user)
    ads = campaigns(owner, user, login, snapshot)
    return market, ads


def verify(project, port):
    owner, login = start_demo(project, port)
    market, ads = exercise_market(owner, login)
    cycle(project, owner, login)
    for domain, original in (("market", market), ("campaigns", ads)):
        restored = load(login("finance"), domain)
        assert restored["state"] == original["state"] and restored["events"] == original["events"]
    call(login("viewer"), "domains/market?shop=US-01", expected=(403,))
    print("PASS 重启、恢复后选品与广告原值、历史及权限")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--project", required=True)
    parser.add_argument("--port", type=int, required=True)
    args = parser.parse_args()
    verify(args.project, args.port)
