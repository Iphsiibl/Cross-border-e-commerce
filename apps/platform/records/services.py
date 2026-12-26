"""按实际会话授权并执行单笔复算。写锁覆盖授权复核、去重、版本和审计。"""
from __future__ import annotations

from django.db import DatabaseError, connection, transaction
from django.db.models import F, Q
from django.http import HttpRequest

from accounts import services as accounts
from accounts.models import WorkspaceMembership
from observability import tracing
from records.calculation import calculate
from records.models import Record, RecordEvent
from records.queries import scoped
from workbench import services as board
from workbench.models import Notification
from workspaces.models import Shop
from workspaces.services import WorkspaceNotConfigured


class Rejected(Exception):
    def __init__(self, code: str, detail: str, status: int, reload_id: int | None = None):
        super().__init__(detail)
        self.code = code
        self.status = status
        self.reload_id = reload_id


def _lock_access(request: HttpRequest) -> None:
    scope = request.platform_scope
    # 与账号授权变更锁同一成员行。演示切换时，原操作者也必须仍有切换权限。
    members = WorkspaceMembership.objects.filter(workspace=scope.workspace).filter(
        Q(pk=scope.membership.pk) | Q(account__user_id=request.user.pk)
    )
    if connection.vendor == "sqlite":
        # SQLite 没有行锁，首次读取前先取得写锁，避免并发读锁升级。
        WorkspaceMembership.objects.filter(pk=scope.membership.pk).update(revision=F("revision"))
    list(members.order_by("pk").select_for_update(of=("self",)).values_list("pk", flat=True))
    try:
        request.platform_scope = accounts.session_scope(request, [scope.workspace.code])
    except (accounts.AccountNotProvisioned, accounts.WorkspaceScopeDenied, WorkspaceNotConfigured) as exc:
        raise board.ScopeDenied from exc


def authorize(request: HttpRequest, code: str, action: str) -> Shop:
    if action == "save":
        _lock_access(request)
    shop = board.require_shop(request, code)
    if action == "save":
        # 串行化同店不同账号的首次保存，避免两个并发请求都读到空版本链。
        shop = Shop.objects.select_related("workspace").select_for_update(of=("self",)).get(pk=shop.pk)
    return shop


def validate(inputs: dict, *, saving: bool) -> None:
    if not isinstance(inputs, dict):
        raise Rejected("invalid_input", "请提交订单表单。", 400)
    for key in ("source_id", "order_id", "sku"):
        value = inputs.get(key, "")
        if not isinstance(value, str) or len(value) > 128:
            raise Rejected("invalid_input", "编号和 SKU 请使用不超过 128 个字符的文本。", 400)
    try:
        for value in inputs.values():
            if isinstance(value, str):
                value.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise Rejected("invalid_input", "请核对输入文本。", 400) from exc
    if saving and not inputs.get("source_id", "").strip():
        raise Rejected("missing_fields", "保存前请补齐稳定的来源记录号。", 400)


def present(result: dict) -> dict:
    return {"result": result}


def persist(scope: accounts.Scope, shop: Shop, inputs: dict, result: dict,
            previous: Record | None) -> tuple[Record, bool]:
    source_id = inputs["source_id"].strip()
    if previous and previous.source_id != source_id:
        raise Rejected("invalid_input", "修订时不能更换来源记录号。", 400)
    current = (scoped(scope, shop).filter(source=scope.identity.source, source_id=source_id)
               .select_related("event", "shop__workspace").order_by("-version").first())
    if current:
        if previous and previous.pk != current.pk:
            raise Rejected("record_conflict", "存在更新的版本，请重读后修订。", 409, current.pk)
        if current.inputs == inputs:
            return current, False
        if not previous:
            raise Rejected("record_conflict", "来源记录号已保存，请重读后修订。", 409, current.pk)
    row = Record.objects.create(
        shop=shop, source=scope.identity.source, source_id=source_id,
        order_id=inputs["order_id"], sku=inputs["sku"], as_of=inputs["as_of"],
        inputs=inputs, result=result, status=result["record_status"], previous=current,
        version=current.version + 1 if current else 1,
    )
    kind = Notification.Kind.SAVED
    if current:
        kind = (Notification.Kind.COMPLETED if current.status == Record.Status.INCOMPLETE
                and row.status == Record.Status.SAVED else Notification.Kind.REVISED)
    board.publish_notification(member=scope.membership, shop=shop, event_key=f"record:{row.pk}",
                               record_id=str(row.pk), kind=kind)
    return row, True


def audit(scope: accounts.Scope, shop: Shop, action: str, reason: str,
          record: Record | None = None, *, rejected_target: Record | None = None) -> None:
    target = record or rejected_target
    RecordEvent.objects.create(
        member=scope.membership, shop=shop, actor=scope.identity.actor,
        username=scope.identity.username, source=scope.identity.source, action=action,
        target_id=rejected_target.pk if rejected_target else None,
        version=target.version if target else None, record=record,
        success=record is not None, reason=reason,
    )


def run(request: HttpRequest, data: dict, *, save: bool, previous_id: int | None = None):
    action = "revise" if previous_id is not None else "save"
    shop = previous = None
    try:
        # 先退出业务事务，释放写锁后再处理追踪导出与降级提醒。
        with tracing.Calculation(action if save else "preview") as trace, transaction.atomic():
            with trace.step("authorize"):
                operation = "save" if save else "calculate"
                shop = authorize(request, data.get("shop"), operation)
                scope = request.platform_scope
                try:
                    accounts.require_action(scope.membership, operation)
                except accounts.RoleNotPermitted as exc:
                    raise Rejected("role_not_permitted", "当前身份没有财务权限。", 403) from exc
                if previous_id is not None:
                    previous = scoped(scope, shop).filter(pk=previous_id, source=scope.identity.source).first()
                    if previous is None:
                        raise board.ScopeDenied
                trace.scope = {"workspace_id": scope.workspace.pk, "shop_id": shop.pk,
                               "actor_id": request.user.pk, "member_id": scope.membership.pk}
            with trace.step("validate"):
                inputs = data.get("inputs")
                validate(inputs, saving=save)
            with trace.step("calculate") as step:
                try:
                    result = calculate(inputs)
                except (ValueError, ArithmeticError) as exc:
                    raise Rejected("invalid_input", "请核对编号、日期、金额和汇率字段。", 400) from exc
                if result["record_status"] == Record.Status.INCOMPLETE:
                    step.failed = True
                    trace.code = "missing_rate" if "汇率来源" in result["missing"] else "failed"
            with trace.step("present"):
                preview = present(result)
            if not save:
                return preview, 200
            with trace.step("persist"):
                row, created = persist(scope, shop, inputs, result, previous)
            if created:
                with trace.step("audit"):
                    audit(scope, shop, action, "已修订" if previous_id else "已保存", row)
            trace.record_id = str(row.pk)
            return row, 201 if created else 200
    except (Rejected, DatabaseError) as exc:
        if save and shop is not None:
            # 业务事务已经回滚。拒绝仅记原因码，不记录输入、异常正文或回滚的编号。
            reason = exc.code if isinstance(exc, Rejected) else "record_write_failed"
            audit(request.platform_scope, shop, action, reason, rejected_target=previous)
        raise
