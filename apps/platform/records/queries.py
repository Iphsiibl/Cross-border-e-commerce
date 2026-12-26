"""历史只回读保存的输入、结果与审计。工作台展示各来源对象的最新一版。"""
from datetime import date

from accounts.http import BadRequest
from accounts.services import Scope
from records.models import Record, RecordEvent
from workspaces.models import Shop


def scoped(scope: Scope, shop: Shop):
    return Record.objects.filter(shop=shop, shop__workspace=scope.workspace)


def history(scope: Scope, shop: Shop, filters):
    rows = scoped(scope, shop).select_related("event", "shop__workspace")
    if order_id := filters.get("order_id"):
        if "\x00" in order_id:
            raise BadRequest("订单号格式不正确。")
        rows = rows.filter(order_id=order_id)
    if status := filters.get("status"):
        if status not in Record.Status.values:
            raise BadRequest("记录状态仅支持待补或已保存。")
        rows = rows.filter(status=status)
    if day := filters.get("as_of"):
        try:
            if date.fromisoformat(day).isoformat() != day:
                raise ValueError
        except ValueError as exc:
            raise BadRequest("请使用有效的观察日 YYYY-MM-DD。") from exc
        rows = rows.filter(as_of=day)
    return rows


def payload(row: Record) -> dict:
    event = row.event
    return {
        "id": row.pk, "order_id": row.order_id, "sku": row.sku, "as_of": row.as_of,
        "shop": row.shop.code, "workspace": row.shop.workspace.code, "source": row.source,
        "version": row.version, "previous_id": row.previous_id, "status": row.status,
        "time": row.time, "inputs": row.inputs, "result": row.result,
        "event": {
            "actor": event.actor, "username": event.username, "action": event.action,
            "object_id": event.record_id, "time": event.time, "version": event.version,
            "success": event.success, "reason": event.reason, "source": event.source,
        },
    }


def summaries(scope: Scope, shop: Shop, limit: int) -> tuple[list[dict], list[dict]]:
    rows = scoped(scope, shop).filter(successor__isnull=True)
    def items(records):
        return [
            {"id": row.pk, "order_id": row.order_id, "sku": row.sku, "shop": shop.code,
             "time": row.time, "status": row.status,
             "contribution_profit": row.result["contribution_profit"]}
            for row in records[:limit]
        ]
    return items(rows), items(rows.filter(status=Record.Status.INCOMPLETE))


def rejected(scope: Scope, shop: Shop):
    return RecordEvent.objects.filter(
        member=scope.membership, shop=shop, shop__workspace=scope.workspace, success=False,
    )
