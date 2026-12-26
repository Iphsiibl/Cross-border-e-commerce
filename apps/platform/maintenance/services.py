"""实例级手工备份、重大操作前置条件及经确认的恢复。"""
from __future__ import annotations

import re
import secrets
from collections.abc import Callable
from pathlib import Path
from typing import TypeVar

from django.conf import settings
from django.db import DatabaseError, connection, transaction
from django.http import HttpRequest

from accounts.models import WorkspaceMembership
from accounts.services import Scope, actions_for
from maintenance.models import MaintenanceEvent
from workbench.models import Notification
from workbench.services import publish_notification

T = TypeVar("T")
PREVIEW_KEY = "maintenance_preview"
ITEM_FIELDS = ("id", "time", "count", "duration_ms", "trigger")


class Failure(Exception):
    def __init__(self, code: str, detail: str, status: int = 503):
        super().__init__(detail)
        self.code = code
        self.status = status


def overview() -> dict:
    from backup import archive

    name = str(connection.settings_dict["NAME"])
    if connection.vendor == "sqlite":
        location = f"SQLite · {Path(name)}"
    else:
        # 不拼接连接字符串、账号或主机连接参数。
        label = name if re.fullmatch(r"[A-Za-z0-9_.-]+", name) else "本机实例"
        location = f"PostgreSQL · 本机数据卷 · {label}"
    events = list(MaintenanceEvent.objects.values(
        "actor", "time", "action", "backup_id", "previous_id", "version", "success", "reason", "item"
    ))
    items = []
    for event in events:
        item = event.pop("item")
        if event["action"] == "backup" and event["success"]:
            items.append(item)
    return {
        "database": location, "directory": str(settings.PLATFORM_BACKUP_DIR),
        "versions": archive.versions(), "items": items,
        "last_success": items[0] if items else None, "events": events,
    }


def _event(actor: str, action: str, success: bool, reason: str, *,
           backup_id: str = "", previous_id: str = "", item: dict | None = None) -> MaintenanceEvent:
    from backup import archive

    return MaintenanceEvent.objects.create(
        actor=actor, action=action, success=success, reason=reason, backup_id=backup_id,
        previous_id=previous_id, version=archive.versions()["app"], item=item or {},
    )


def record_backup(item: dict, actor: str = "system") -> None:
    """升级到首次引入维护表的版本时，在迁移完成后登记先前生成的副本。"""
    _event(actor, "backup", True, "备份已完成", backup_id=item["id"],
           item={key: item[key] for key in ITEM_FIELDS})


def _alert(actor: str, reason: str) -> None:
    with transaction.atomic():
        event = _event(actor, "backup", False, reason)
        members = WorkspaceMembership.objects.filter(
            is_active=True, workspace__is_active=True, account__is_active=True,
            account__user__is_active=True,
        )
        for member in members:
            if "backup" in actions_for(member.roles):
                publish_notification(member=member, kind=Notification.Kind.BACKUP_FAILED,
                                     event_key=f"backup:failure:{event.pk}")


def create_backup(trigger: str, actor: str) -> dict:
    from backup import archive

    if not str(settings.PLATFORM_BACKUP_DIR).strip():
        error = Failure("directory_required", "请先由管理员指定独立的本机备份目录。", 400)
    else:
        try:
            item = archive.create(trigger)
            record_backup(item, actor)
            return {key: item[key] for key in ITEM_FIELDS}
        except archive.BackupError as exc:
            # 内核的 BackupError 只包含受控的可读原因，其他异常禁止透传。
            error = Failure("backup_failed", str(exc))
        except (OSError, DatabaseError):
            error = Failure("backup_failed", "备份或审计写入失败，请检查目录权限、磁盘空间和数据库。")
    _alert(actor, str(error))
    raise error


def before_upgrade() -> dict:
    """仅供可信应用启动入口在迁移前调用。"""
    return create_backup("before_upgrade", "system")


def before_batch(scope: Scope, operation: Callable[[], T]) -> T:
    """批处理调用方仅传入已经过自身业务授权的本机操作。"""
    def check_admin():
        member = WorkspaceMembership.objects.filter(
            pk=scope.membership.pk, workspace=scope.workspace, workspace__is_active=True,
            account__user__username=scope.identity.actor, account__is_active=True,
            account__user__is_active=True, is_active=True,
        ).first()
        if not member or "backup" not in actions_for(member.roles):
            raise Failure("maintenance_denied", "需要管理员权限。", 403)

    check_admin()
    create_backup("before_batch", scope.identity.actor)
    check_admin()
    return operation()


def _inspect(backup_id: str) -> dict:
    from backup import archive

    try:
        result = archive.inspect(backup_id)
    except (archive.BackupError, OSError) as exc:
        raise Failure("invalid_backup", "无法校验备份，请检查文件、版本与完整性。", 400) from exc
    if (result["id"] != backup_id or result["valid"] is not True or not result["digest"]
            or not result["checks"] or not all(check["ok"] is True for check in result["checks"])):
        raise Failure("invalid_backup", "备份校验未通过，请检查版本与完整性。", 400)
    return result


def inspect_backup(request: HttpRequest, backup_id: str, *, preview: bool = False) -> dict:
    scope = request.platform_scope
    try:
        result = _inspect(backup_id)
    except Failure as exc:
        _event(scope.identity.actor, "verify", False, str(exc), backup_id=backup_id)
        raise
    body = {key: result[key] for key in ("id", "valid", "versions", "counts", "checks")}
    if preview:
        token = secrets.token_urlsafe(32)
        request.session[PREVIEW_KEY] = {
            "token": token, "id": backup_id, "digest": result["digest"],
            "member": scope.membership.pk, "directory": str(settings.PLATFORM_BACKUP_DIR),
        }
        body["token"] = token
    return body


def restore(request: HttpRequest, backup_id: str, token: object, confirm: object) -> dict:
    from backup import archive

    scope = request.platform_scope
    proof = request.session.get(PREVIEW_KEY, {})
    if (confirm is not True or not isinstance(token, str) or not token.isascii()
            or not token or not secrets.compare_digest(proof.get("token", ""), token)
            or proof.get("id") != backup_id or proof.get("member") != scope.membership.pk
            or proof.get("directory") != str(settings.PLATFORM_BACKUP_DIR)):
        raise Failure("preview_required", "请先在当前会话预览该备份并明确确认整库恢复。", 400)
    actor = scope.identity.actor
    previous_id = ""
    try:
        verified = _inspect(backup_id)
        if verified["digest"] != proof["digest"]:
            raise Failure("preview_required", "备份内容已变化，请重新预览并确认。", 400)
        # 副本及其审计先独立提交，恢复失败也不移除。外围中间件保持实例独占。
        previous_id = create_backup("before_restore", actor)["id"]
        with transaction.atomic():
            archive.restore(backup_id, verified["digest"])
            _event(actor, "restore", True, "恢复已完成", backup_id=backup_id, previous_id=previous_id)
    except (Failure, archive.BackupError, DatabaseError, OSError) as exc:
        error = exc if isinstance(exc, Failure) else Failure("restore_failed", "恢复未完成，原库保持不变。")
        _event(actor, "restore", False, str(error), backup_id=backup_id, previous_id=previous_id)
        raise error
    # 内核已在事务内失效全部会话，同时使本次响应删除浏览器旧 cookie。
    request.session = type(request.session)()
    return {"previous_id": previous_id, "detail": "已恢复，请重新登录并核验权限。"}
