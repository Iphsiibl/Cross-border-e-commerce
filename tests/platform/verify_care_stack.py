"""仅新建的合成库。断网容器内复用相同的客服入口和业务断言。"""
import argparse
import subprocess
import time

from verify_import_stack import call, start_demo
from verify_running_stack import wait_for_health
from verify_supply_stack import add_user, command, grant, load, race


PRIVATE = "PRIVATE-T931-FIXTURE"


def act(user, book, action, sample=None, *, expected=(200,), **changes):
    body = dict(book["sample"].get(sample or action, {}), **changes)
    return command(user, book, action, body, f"{action}-{book['revision']}", "care", expected)[1]


def exercise_care(owner, login, *, combined=False):
    admin = add_user(owner, "caseadmin", "admin")
    grant(owner, "caseadmin", ["care_admin"])
    grant(owner, "finance", ["service", "knowledge"] + (["operator"] if combined else []), 2 if combined else 0)
    grant(owner, "viewer", ["safety"] + (["ads_lead"] if combined else []), 1 if combined else 0)
    agent, safety = login("finance"), login("viewer")
    book = load(agent, "care")
    book = act(agent, book, "article")
    book = act(agent, book, "publish")
    clients = [login("finance") for _ in range(5)]
    mail = dict(book["sample"]["receive"], attachment=PRIVATE)
    results = race(clients, lambda c, i: command(c, book, "receive", mail, f"in-{i}", "care", (200, 409)))
    assert sorted(code for code, _ in results) == [200, 409, 409, 409, 409]
    book = act(agent, load(agent, "care"), "receive", **mail)
    first, = book["state"]["messages"]
    assert first["status"] == "delivered" and first["attempts"] == 1
    assert first["citations"][0]["version"] == 1 and PRIVATE not in str(book)
    act(agent, book, "inspect_care", expected=(403,), ticket_id=1, order="", reason="越权")
    call(safety, "domains/care/export?shop=US-01", expected=(403,))
    audit = act(admin, book, "inspect_care", ticket_id=1, order="", reason="演练核对")
    m, = audit["private"]["messages"]
    assert PRIVATE == m["attachment"] and "退货" in m["result"]["translation"]
    assert "return" in m["result"]["answer"].lower() and m["receipts"][0]["outcome"] == "delivered"
    assert PRIVATE not in str(load(admin, "care")) and PRIVATE not in str(call(owner, "operations")[1])
    print("PASS 五会话竞争和重复来信只模拟发送一次，外语翻译、原始引用和抽查留痕，越权和导出拒绝")

    book = load(agent, "care")
    for sample in ("apply_return", "receive_one"):
        book = act(agent, book, "return_stage", sample)
    metrics = book["state"]["metrics"]
    assert {k: v["value"] for k, v in metrics.items()} == dict(
        return_requests="1", received_returns="1", refund_amount=None, closed_tickets="0")
    assert book["state"]["rate"] == "未知"
    book = act(agent, book, "receive", "injection")
    book = act(agent, book, "receive", "smoke")
    assert all(m["status"] == "manual" and m["attempts"] == 0 for m in book["state"]["messages"][1:])
    assert call(safety, "domain-options?shop=US-01")[1]["urgent"] == 1
    assert call(owner, "domain-notices")[1]["urgent"] == 1
    assert [t["id"] for t in load(safety, "care")["state"]["tickets"]] == [3]
    book = act(agent, book, "submit_review", id=3)
    act(agent, book, "close", id=3, expected=(400,))
    book = act(safety, book, "acknowledge", id=3)
    assert call(owner, "domain-notices")[1]["urgent"] == 0
    book = act(safety, book, "safety_review", id=3)
    book = act(agent, book, "close", id=3)
    assert book["state"]["metrics"]["closed_tickets"]["value"] == "1"
    results = race(clients[:2], lambda c, i: command(c, book, "evidence", dict(id=1, note=PRIVATE),
                                                    f"note-{i}", "care", (200, 409)))
    assert sorted(code for code, _ in results) == [200, 409]
    book = load(agent, "care")
    assert PRIVATE not in str(book)
    print("PASS 两件申请实收一件、退款和退货率未知，注入拦截、安全接收复核与双窗口补证冲突")

    for i, (changes, model, method) in enumerate([
        (dict(vector=False), "primary", "keyword"),
        (dict(primary=False), "backup", "hybrid"),
        (dict(primary=False, backup=False), "template", "hybrid"),
        (dict(primary=False, backup=False, template=False), "manual", "hybrid"),
    ]):
        book = act(agent, book, "receive", event=f"alt-{i}", **changes)
        last = book["state"]["messages"][-1]
        assert (last["model"], last["retrieval"]) == (model, method)
    book = act(agent, book, "receive", event="lost", outcome="unknown")
    assert book["state"]["messages"][-1]["id"] == 8
    act(agent, book, "dispatch", id=8, expected=(400,))
    book = act(agent, book, "receive", event="backoff", outcome="failed")
    for delay in (2, 4):
        time.sleep(delay + 0.1)
        book = act(agent, book, "dispatch", id=9, outcome="failed")
    retry = book["state"]["messages"][-1]
    assert retry["attempts"] == 3 and retry["status"] == "manual"
    book = act(agent, book, "receive", event="inqueue", outcome="queued")
    book = act(admin, book, "switch")
    book = act(admin, book, "switch", enabled=False)
    assert book["state"]["messages"][-1]["status"] == "manual"
    act(agent, book, "dispatch", id=10, expected=(400,))
    book = act(agent, book, "article", body="# 退货流程\n请联系人工客服申请退货。")
    book = act(agent, book, "publish", article_id=2)
    book = act(agent, book, "receive", event="v2")
    messages = book["state"]["messages"]
    assert [m["citations"][0]["version"] for m in (messages[0], messages[-1])] == [1, 2]
    book = act(agent, book, "withdraw", article_id=2)
    book = act(agent, book, "receive", event="withdrawn")
    assert book["state"]["messages"][-1]["status"] == "manual"
    print("PASS 向量、主备、模板逐级降级，明确未送达有限退避，紧急停用不补发，撤回和历史引用")

    book = act(admin, book, "retention", dialogue=0, attachment=0, backup=0, reason="零天合成演练")
    book = act(admin, book, "private_copy", ticket_id=1, reason="核验到期例外")
    book = act(admin, book, "hold", ticket_id=1, enabled=True, reason="受控留存合成例外")
    book = act(admin, book, "purge", confirm=True)
    assert len(book["state"]["copies"]) == 1
    book = act(admin, book, "inspect_care", ticket_id=None, order="O2", reason="按订单核对")
    assert PRIVATE in str(book["private"]) and book["private"]["messages"][1]["redacted"]
    book = act(admin, book, "hold", ticket_id=1, enabled=False, reason="解除演练留存")
    book = act(admin, book, "purge", confirm=True)
    assert not book["state"]["copies"]
    audit = act(admin, book, "inspect_care", ticket_id=None, order="", reason="清理后核对")
    assert PRIVATE not in str(audit) and all(m["redacted"] for m in audit["private"]["messages"])
    print("PASS 授权抽查、受控留存例外、对话附件和客服副本分别到期清理")


def check_care(login):
    user = login("finance")
    book = load(user, "care")
    assert len(book["state"]["messages"]) == 12
    assert PRIVATE not in str(book)
    book = act(user, book, "receive", attachment=PRIVATE)
    assert len(book["state"]["messages"]) == 12
    act(user, book, "dispatch", id=8, expected=(400,))
    book = act(user, book, "verify", id=8, outcome="unknown")
    message = book["state"]["messages"][7]
    assert message["attempts"] == 1 and message["status"] == "manual"
    assert book["state"]["messages"][0]["attempts"] == 1
    print("PASS 恢复后保留防重标识，未知回执查证未果转人工，无再次发送")


def verify(project, port):
    owner, login = start_demo(project, port)
    exercise_care(owner, login)
    subprocess.run(["docker", "restart", project + "-app-1"], check=True, stdout=subprocess.DEVNULL)
    assert wait_for_health(owner)
    owner = login("manager")
    target = {"id": call(owner, "maintenance/backup", {}, (201,))[1]["id"]}
    ticket = call(owner, "maintenance/preview", target)[1]
    call(owner, "maintenance/restore", dict(target, token=ticket["token"], confirm=True))
    check_care(login)
    logs = subprocess.check_output(["docker", "logs", project + "-app-1"], stderr=subprocess.STDOUT)
    assert PRIVATE.encode() not in logs


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--project", required=True)
    parser.add_argument("--port", type=int, required=True)
    args = parser.parse_args()
    verify(args.project, args.port)
