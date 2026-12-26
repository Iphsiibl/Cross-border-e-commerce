"""FR-097。按同店写锁和快照修订号确认操作，从事件还原每项复核进度。"""
from django.db import transaction

from finance.basis.model import to_decimal
from imports import ledger
from imports.models import Entry
from periods.services import authorized_snapshot

from .models import ReviewEvent


_ARGUMENTS = {
    "lock": {"confirm", "previous_id"},
    "allocate": {"ref", "amount", "rule", "reason"},
    "claim": {"ref"},
    "evidence": {"ref", "reason"},
    "review": {"ref", "reason", "correction_id"},
    "close": {"ref", "reason", "correction_id"},
}
_STATES = {"claim": "claimed", "evidence": "documented", "review": "reviewed", "close": "closed"}


def _invalid():
    return ledger.ImportFailure("invalid_review", "请核对复核动作、原始凭证和费用调整依据。", 400)


def _stale():
    return ledger.ImportFailure("review_stale", "锁期版本或复核进度已变化，请刷新后核对。", 409)


def _id(value):
    if type(value) is not int or not 0 < value < 2**63:
        raise _invalid()
    return value


def _text(value):
    if not isinstance(value, str) or not value.strip():
        raise _invalid()
    # 账期需可导出 Excel。XML 1.0 文本且为公式防护前缀预留一个字符。
    if (len(value.encode("utf-16-le")) > 32766 * 2
            or any((c < " " and c not in "\r\n\t") or c in "\ufffe\uffff" for c in value)):
        raise _invalid()
    return value.strip()


def _analysis(snapshot, changes):
    from periods.analysis import summarize
    return summarize(snapshot, changes)


def _locks(snapshot):
    return ReviewEvent.objects.filter(
        action="lock", snapshot__shop_id=snapshot.shop_id, snapshot__period=snapshot.period,
    ).order_by("-pk")


def _state(snapshot):
    items = {
        diff["refs"][1]: dict(ref=diff["refs"][1], state="open", owner="", evidence="",
                              reason="", correction_id=None)
        for diff in snapshot.settlement["differences"]
    }
    state = dict(revision=0, locked=False, previous_id=None, items=list(items.values()), events=[])
    changes = []
    for event in snapshot.review_events.order_by("revision"):
        state["revision"] = event.revision
        state["events"].append({
            "actor": event.actor, "time": event.time.isoformat(), "action": event.action,
            "reason": event.reason, "ref": event.ref,
        })
        if event.action == "lock":
            state.update(locked=True, previous_id=event.target_id, analysis=event.analysis)
        elif event.action == "allocate":
            state["events"][-1].update(amount=event.amount, rule=event.rule)
            changes.append(dict(ref=event.ref, amount=event.amount, rule=event.rule, reason=event.reason))
        else:
            item = items[event.ref]
            item["state"] = _STATES[event.action]
            if event.action == "claim":
                item["owner"] = event.actor
            elif event.action == "evidence":
                item["evidence"] = event.reason
            else:
                item.update(reason=event.reason, correction_id=event.target_id)
    return state, changes


@ledger._service
def overview(request, shop: str, pk: int, *, export=False) -> dict:
    snapshot = authorized_snapshot(request, shop, pk)
    if export and "finance" not in request.platform_scope.membership.roles:
        raise ledger._denied()
    previous = _locks(snapshot).values_list("snapshot_id", flat=True).first()
    state, changes = _state(snapshot)
    if not state["locked"]:
        state.update(previous_id=previous, analysis=_analysis(snapshot, changes))
    return state


def _successor(snapshot, target, original, current):
    """校验原始来源的整条更正链，不能用同金额的其他单据代替。"""
    rows = {r["id"]: r for r in snapshot.rows}
    for old, new in zip(original["refs"], current["refs"], strict=True):
        if old == new:
            continue
        row = rows[old]
        chain = Entry.objects.filter(
            batch__shop_id=snapshot.shop_id, batch__period=snapshot.period, batch__kind=row["kind"],
            batch__source=row["source"], record_id=row["record_id"],
            batch__version__gt=snapshot.version, batch__version__lte=target.version,
        ).order_by("batch__version").values_list("pk", "previous_id", "reason")
        for pk, previous, reason in chain:
            if previous != old or not reason.strip():
                return False
            old = pk
        if old != new:
            return False
    return original["refs"] != current["refs"]


def _correction(snapshot, ref, target_id):
    # 复核指定的是已锁版本。后续再次锁期不应改变此前选定的核平凭证。
    locks = _locks(snapshot)
    lock = locks.filter(snapshot_id=target_id, snapshot__version__gt=snapshot.version).select_related(
        "snapshot",
    ).first()
    if not lock:
        raise _stale()
    links = dict(locks.values_list("snapshot_id", "target_id"))
    current = target_id
    while current != snapshot.pk:
        current = links.pop(current, None)
        if current is None:
            raise _stale()
    target = lock.snapshot
    settlement = target.settlement
    original = next(row for row in snapshot.settlement["differences"] if row["refs"][1] == ref)
    keys = ("order_no", "detail_id", "transaction_type", "period", "currency",
            "order_record_id", "settlement_record_id")
    if (settlement["status"] == "已对账" and not settlement["differences"] and not settlement["unmatched"]
            and any(all(pair[k] == original[k] for k in keys) and _successor(snapshot, target, original, pair)
                    for pair in settlement["matched"])):
        return
    raise ledger.ImportFailure("unresolved", "请关联已核平且可追溯到原差异的更正快照。", 409)


def _investigate(snapshot, state, data):
    action, ref = data["action"], _id(data["ref"])
    item = next((i for i in state["items"] if i["ref"] == ref), None)
    if not item:
        raise _invalid()
    allowed = {"claim": ("open",), "evidence": ("claimed", "documented"),
               "review": ("documented",), "close": ("reviewed",)}
    if item["state"] not in allowed[action]:
        raise _stale()
    if action == "claim":
        return {"ref": ref}
    reason = _text(data["reason"])
    if action == "evidence":
        return {"ref": ref, "reason": reason}
    target = _id(data["correction_id"])
    if not state["locked"] or not item["evidence"] or (action == "close" and target != item["correction_id"]):
        raise _stale()
    _correction(snapshot, ref, target)
    return {"ref": ref, "reason": reason, "target_id": target}


def _financial(snapshot, state, changes, data):
    if state["locked"]:
        raise _stale()
    if data["action"] == "lock":
        if data["confirm"] is not True:
            raise _invalid()
        previous = data["previous_id"]
        last = _locks(snapshot).select_related("snapshot").only("snapshot__version", "snapshot__cutoff").first()
        if previous is not None:
            _id(previous)
        if previous != (last.snapshot_id if last else None):
            raise _stale()
        if last and (snapshot.version < last.snapshot.version or snapshot.cutoff <= last.snapshot.cutoff):
            raise _stale()
        return {"target_id": previous, "analysis": _analysis(snapshot, changes)}
    ref = _id(data["ref"])
    if not any(row["id"] == ref for row in snapshot.profit["unallocated"]):
        raise _invalid()
    adjustment = dict(ref=ref, amount=_text(data["amount"]), rule=_text(data["rule"]), reason=_text(data["reason"]))
    to_decimal(adjustment["amount"])
    _analysis(snapshot, [*changes, adjustment])
    return adjustment


@ledger._service
@transaction.atomic
def change(request, pk: int, data: dict) -> dict:
    if not isinstance(data, dict):
        raise _invalid()
    snapshot = authorized_snapshot(request, data.get("shop"), pk, writing=True)
    action, revision = data.get("action"), data.get("revision")
    if (not isinstance(action, str) or action not in _ARGUMENTS or type(revision) is not int
            or set(data) != {"shop", "action", "revision"} | _ARGUMENTS[action]):
        raise _invalid()
    state, changes = _state(snapshot)
    if state["revision"] != revision:
        raise _stale()
    if action in ("lock", "allocate"):
        fields = _financial(snapshot, state, changes, data)
    else:
        fields = _investigate(snapshot, state, data)
    scope = request.platform_scope
    ReviewEvent.objects.create(snapshot=snapshot, revision=revision + 1, actor=scope.identity.actor,
                               member=scope.membership, action=action, **fields)
    return overview(request, data["shop"], pk)
