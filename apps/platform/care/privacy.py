"""合成工单抽查、受控留存与到期清理。与系统维护备份分离。"""
from copy import deepcopy
from datetime import datetime

from domains import PublicInputError

_FIELDS = {
    "inspect_care": {"ticket_id", "order", "reason"},
    "retention": {"dialogue", "attachment", "backup", "reason"},
    "private_copy": {"ticket_id", "reason"},
    "hold": {"ticket_id", "enabled", "reason"},
    "purge": {"confirm"},
}
ACTIONS = {action: ("care_admin",) for action in _FIELDS}


def sample():
    return {}


def _admin(ctx):
    return (ctx["demo"] and ctx["shop"] == "US-01" and "care_admin" in ctx["roles"]
            and ctx["username"] == ctx["actor"])


def visible(state, ctx):
    if not _admin(ctx):
        return {}
    return dict(retention=state.get("retention"), holds=state.get("holds", []),
                copies=[{"ticket_id": c["ticket_id"], "time": c["time"]} for c in state.get("copies", [])],
                privacy_log=state.get("privacy_log", []))


def _dialogue(message, *, archive=False):
    message.update(conversation="", event="", data={}, result={}, redacted=True)
    # 不释放来信防重标识。未知回执仍可查证，但无正文时一律不能发出。
    if message["status"] in ("queued", "retry"):
        message["status"] = "manual" if archive else "purged"
        message["next_at"] = None


def _notes(ticket):
    for event in ticket.get("history", []):
        event["note"] = ""
    for row in ticket.get("returns", []):
        row.update(evidence="", batch="", supplier="")


def for_backup(state):
    """常规维护卷不携带私密对话、附件和客服抽查副本。"""
    result = deepcopy(state)
    result.pop("copies", None)
    for message in result.get("messages", []):
        _dialogue(message, archive=True)
        message["attachment"] = ""
    for ticket in result.get("tickets", []):
        _notes(ticket)
    return result


def _expire(state, now):
    if not state.get("retention"):
        raise PublicInputError("请先配置三类留存期限。")
    rules, holds = state["retention"], state.get("holds", [])
    counts = {"dialogue": 0, "attachment": 0, "backup": 0}

    def expired(item, category):
        age = datetime.fromisoformat(now) - datetime.fromisoformat(item["time"])
        return age.days >= rules[category]

    for message in state.get("messages", []):
        if message["ticket_id"] in holds:
            continue
        if not message.get("redacted") and expired(message, "dialogue"):
            _dialogue(message)
            counts["dialogue"] += 1
        if message.get("attachment") and expired(message, "attachment"):
            message["attachment"] = ""
            counts["attachment"] += 1
    for ticket in state.get("tickets", []):
        if ticket["id"] not in holds and expired(ticket, "dialogue"):
            _notes(ticket)
    copies = state.get("copies", [])
    state["copies"] = [c for c in copies if c["ticket_id"] in holds or not expired(c, "backup")]
    counts["backup"] = len(copies) - len(state["copies"])
    return counts


def _select(state, action, data, ctx):
    tid = data["ticket_id"]
    order = data.get("order", "")
    if (not isinstance(order, str) or order != order.strip() or len(order) > 128
            or (tid is None and action != "inspect_care")
            or (tid is not None and (type(tid) is not int or tid <= 0 or order))):
        raise PublicInputError("请按店铺、订单或工单中的一个范围抽查。")
    tickets = [t for t in state.get("tickets", []) if t["shop"] == ctx["shop"]
               and (tid is None or t["id"] == tid) and (not order or t["order"] == order)]
    if not tickets:
        raise PublicInputError("未找到符合当前范围的工单。")
    ids = {t["id"] for t in tickets}
    messages = [m for m in state.get("messages", []) if m["ticket_id"] in ids]
    return deepcopy(dict(tickets=tickets, messages=messages))


def apply(state, action, data, ctx):
    if not _admin(ctx) or action not in ACTIONS:
        raise PermissionError
    if not isinstance(data, dict) or set(data) != _FIELDS[action]:
        raise ValueError
    reason = data.get("reason", "确认清理到期合成内容")
    if not isinstance(reason, str) or not 0 < len(reason.strip()) <= 300:
        raise PublicInputError("请填写抽查或留存操作的依据。")
    log = dict(action=action, time=ctx["time"], actor=ctx["actor"], reason=reason.strip())
    private = None
    if action == "retention":
        policy = {key: data[key] for key in ("dialogue", "attachment", "backup")}
        if not all(type(n) is int and 0 <= n <= 2**31 - 1 for n in policy.values()):
            raise PublicInputError("请分别填写非负整数天数，零天表示可立即清理。")
        state["retention"] = policy
        log["policy"] = policy
    elif action == "purge":
        if data["confirm"] is not True:
            raise PublicInputError("请先确认清理到期内容。")
        log["counts"] = _expire(state, ctx["time"])
    else:
        selected = _select(state, action, data, ctx)
        tid = data["ticket_id"]
        log["tickets"] = [t["id"] for t in selected["tickets"]]
        if action == "inspect_care":
            private = selected
        elif action == "private_copy":
            state.setdefault("copies", []).append(dict(ticket_id=tid, time=ctx["time"], content=selected))
        else:
            holds = set(state.get("holds", []))
            if type(data["enabled"]) is not bool or (tid in holds) == data["enabled"]:
                raise PublicInputError("请核对工单的受控留存状态。")
            log["enabled"] = data["enabled"]
            (holds.add if data["enabled"] else holds.remove)(tid)
            state["holds"] = sorted(holds)
    state.setdefault("privacy_log", []).append(log)
    return private
