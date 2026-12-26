"""本机逻辑快照。只恢复明确支持的业务表，不导出认证材料或会话。"""
from __future__ import annotations

from datetime import date, datetime
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import stat
import tempfile
from time import monotonic
from uuid import uuid4

from django.apps import apps
from django.conf import settings
from django.contrib.auth.models import User
from django.contrib.sessions.models import Session
from django.core import signing
from django.db import connection, transaction
from django.db.migrations.recorder import MigrationRecorder
from django.utils import timezone

from accounts.models import (
    AccountProfile, ErpGrant, IdentitySwitchEvent, SetupState, WarehouseGrant, WorkspaceMembership,
)
from audit.models import AuthorizationEvent
from imports.models import Batch, Entry, ImportEvent
from imports.quality.models import Conflict, Scan, SourceRule
from periods.models import Snapshot
from periods.review.models import ReviewEvent
from domains.models import Assignment, Operation
from sourcing.models import SupplyBook
from market.models import ResearchBook
from campaigns.models import CampaignBook
from care.models import CareBook
from care.privacy import for_backup
from records.models import Record, RecordEvent
from syncjobs.models import Job, JobEvent, SyncOrder
from workbench.models import Notification, ScopeEvent
from workspaces.models import Shop, Warehouse, Workspace


class BackupError(Exception):
    """仅用于可以向管理员展示的固定错误说明。"""


# 所有字段均须逐项审阅。新模型或字段在完成格式升级前不得自动进入产物。
_TABLES = {
    Workspace: "id code display_name kind site timezone currency source_label is_active created_at",
    Shop: "id workspace_id code display_name site timezone currency created_at",
    Warehouse: "id workspace_id code display_name created_at",
    SetupState: "id created_at",
    AccountProfile: "id user_id role workspace_id default_shop_id is_active created_at",
    WorkspaceMembership: "id account_id workspace_id role shop_id extra_roles revision initial_admin is_active created_at",
    WorkspaceMembership.shops.through: "id workspacemembership_id shop_id",
    WarehouseGrant: "id membership_id shop_id warehouse_id",
    ErpGrant: "id membership_id shop_id warehouse_id",
    IdentitySwitchEvent: "id workspace_id actor previous_username previous_role time object_id action version success reason",
    AuthorizationEvent: "id workspace_id actor time object_id action version success reason",
    Record: "id shop_id source source_id order_id sku as_of inputs result status time version previous_id",
    RecordEvent: "id member_id shop_id actor username source action record_id target_id version time success reason",
    Notification: "id member_id shop_id event_key kind record_id time read_at",
    ScopeEvent: "id actor member_id shop_id time action version success reason",
    Batch: "id shop_id source kind period version file_id template_version site timezone observed_at actor time count",
    Entry: "id batch_id line record_id raw values status reason previous_id manual_id linked_id",
    ImportEvent: "id batch_id member_id actor action version time success reason",
    Job: ("id member_id shop_id warehouse_id source scenario start end state revision version processed "
          "total checkpoint attempts reason trace_id scheduled_at available_at lease_until lease_id "
          "token_hash created_at updated_at"),
    SyncOrder: "id job_id order_key category day",
    JobEvent: "id job_id actor action state checkpoint reason time",
    SourceRule: "id shop_id field source version actor time",
    Conflict: ("id entry_id field source file_id line raw values observed_at rule_id version actor time "
               "state reason decided_by decided_at decided_version successor_id"),
    Scan: "id shop_id period member_id revision actor_id scheduled_at version state issues time",
    Snapshot: ("id shop_id member_id actor period version cutoff site timezone currency rule_version time "
               "rows issues profit settlement"),
    ReviewEvent: "id snapshot_id revision member_id actor time action ref target_id reason rule amount analysis",
    Assignment: "id member_id member_revision shop_id revision actor time roles warehouses reason",
    Operation: "id domain shop_id revision member_id actor username time action key digest",
    SupplyBook: "id shop_id revision state",
    ResearchBook: "id shop_id revision state",
    CampaignBook: "id shop_id revision state",
    CareBook: "id shop_id revision state",
}
_IMPORTS = {model._meta.db_table for model in (Batch, Entry, ImportEvent)}
_JOBS = {model._meta.db_table for model in (Job, SyncOrder, JobEvent)}
_QUALITY = {model._meta.db_table for model in (SourceRule, Conflict, Scan)}
_PERIODS = {Snapshot._meta.db_table}
_REVIEW = {ReviewEvent._meta.db_table}
_SUPPLY = {model._meta.db_table for model in (Assignment, Operation, SupplyBook)}
_MARKET = {ResearchBook._meta.db_table, CampaignBook._meta.db_table}
_CARE = {CareBook._meta.db_table}
_USERS = "auth_user"
_MAINTENANCE = "maintenance_maintenanceevent"
_COLUMNS = {model._meta.db_table: fields.split() for model, fields in _TABLES.items()}
_COLUMNS[_USERS] = ["id", "username", "date_joined", "is_active"]
_COLUMNS[_MAINTENANCE] = "id actor time action backup_id previous_id success reason version item".split()
_TRIGGERS = ("manual", "before_upgrade", "before_batch", "before_restore")
_SCHEMA_ERROR = "数据库结构与当前备份格式不匹配，须先适配业务表和字段，已停止操作。"


def _v11() -> dict[str, str]:
    return {
        "app": "V1.1/T-606",
        "database": f"{connection.vendor}/accounts-4.workspaces-2.audit-1.workbench-2.records-1",
        "spec": "FR-092/1",
    }


def _imports_version() -> dict[str, str]:
    return {"app": "V1.2/T-703", "database": _v11()["database"] + ".imports-1", "spec": "FR-095/1"}


def _jobs_version() -> dict[str, str]:
    return {"app": "V1.2/T-704", "database": _imports_version()["database"] + ".syncjobs-1", "spec": "FR-096/1"}


def _quality_version() -> dict[str, str]:
    return {"app": "V1.2/T-705", "database": _jobs_version()["database"] + ".quality-1", "spec": "FR-096/1"}


def _period_version() -> dict[str, str]:
    """逻辑版本使用数据库厂商和业务迁移基线，可在无原库的校验进程内复核。"""
    return {"app": "V1.3/T-801", "database": _quality_version()["database"] + ".periods-1", "spec": "FR-097/1"}


def _review_version() -> dict[str, str]:
    return {"app": "V1.3/T-802", "database": _period_version()["database"] + ".review-1", "spec": "FR-097/1"}


def _supply_version() -> dict[str, str]:
    return {"app": "V1.4/T-911", "database": _review_version()["database"] + ".domains-1.sourcing-1", "spec": "FR-098/1"}


def _market_version() -> dict[str, str]:
    return {"app": "V1.5/T-921", "database": _supply_version()["database"] + ".market-1.campaigns-1", "spec": "FR-099/1"}


def versions() -> dict[str, str]:
    return {"app": "V1.6/T-931", "database": _market_version()["database"] + ".care-1", "spec": "FR-100/1"}


# 只允许从完整的既有版本升级。检查旧文件时无需访问原库或迁移记录。
_EXTENSIONS = [
    ("imports", _IMPORTS, _v11),
    ("syncjobs", _JOBS, _imports_version),
    ("quality", _QUALITY, _jobs_version),
    ("periods", _PERIODS, _quality_version),
    ("review", _REVIEW, _period_version),
    ("domains", _SUPPLY, _review_version),
    ("market", _MARKET, _supply_version),
    ("care", _CARE, _market_version),
]


def _layouts():
    missing = set()
    yield versions(), set(_COLUMNS)
    for _, tables, previous in reversed(_EXTENSIONS):
        missing.update(tables)
        yield previous(), set(_COLUMNS) - missing


def _signer():
    if not settings.SECRET_KEY.strip() or settings.SECRET_KEY == "dev-only-insecure-key-change-me-in-local-env":
        raise BackupError("请先配置本机独立的应用密钥，再执行备份或恢复。")
    return signing.Signer(salt="platform.local-backup.v1", fallback_keys=[])


def _directory() -> Path:
    configured = getattr(settings, "PLATFORM_BACKUP_DIR", "")
    if not isinstance(configured, (str, Path)):
        raise BackupError("请指定有效的本地备份目录。")
    root = Path(configured)
    if not root.is_absolute() or root.drive.startswith("\\\\") or ".." in root.parts:
        raise BackupError("请指定已存在的独立本地备份目录，须使用绝对路径。")
    mount = os.environ.get("PLATFORM_BACKUP_MOUNT")
    if mount is not None and root != Path(mount):
        raise BackupError("容器备份目录必须显式指向已挂载的本机目录。")
    if any(p.is_symlink() or p.is_junction() for p in (root, *root.parents)) or not root.is_dir():
        raise BackupError("备份目录不存在或包含链接。")
    repo = settings.BASE_DIR if settings.BASE_DIR == Path("/app") else settings.REPO_DIR
    if root.resolve().is_relative_to(repo.resolve()) or any((p / ".git").exists() for p in (root, *root.parents)):
        raise BackupError("请将备份目录设在仓库工作树之外。")
    return root


def _schema(*, upgrading: bool = False) -> dict:
    models = {m._meta.db_table: m for m in apps.get_models(include_auto_created=True)
              if m._meta.app_label not in {"auth", "contenttypes", "sessions"}}
    expected = set(_COLUMNS) - {_USERS}
    if _MAINTENANCE not in models:
        expected.remove(_MAINTENANCE)
    tables = set(connection.introspection.table_names())
    if upgrading:
        for app, group, _ in reversed(_EXTENSIONS):
            if not group.isdisjoint(tables) or MigrationRecorder.Migration.objects.filter(app=app).exists():
                break
            expected.difference_update(group)
            for table in group:
                models.pop(table, None)
    if upgrading and _MAINTENANCE not in tables:
        expected.discard(_MAINTENANCE)
        models.pop(_MAINTENANCE, None)
    actual = {t for t in tables if not t.startswith(("django_", "auth_"))}
    if set(models) != expected or actual != expected:
        raise BackupError(_SCHEMA_ERROR)
    with connection.cursor() as cursor:
        for table, model in models.items():
            cursor.execute(f"SELECT * FROM {connection.ops.quote_name(table)} WHERE 1=0")
            if ({f.attname for f in model._meta.concrete_fields} != set(_COLUMNS[table])
                    or {col[0] for col in cursor.description} != set(_COLUMNS[table])):
                raise BackupError(_SCHEMA_ERROR)
    return models


def _rows(model) -> list[dict]:
    fields = _COLUMNS[model._meta.db_table]
    rows = list(model.objects.order_by("pk").values(*fields))
    for row in rows:
        if model is CareBook:
            row["state"] = for_backup(row["state"])
        for key, value in row.items():
            if isinstance(value, (date, datetime)):
                row[key] = value.isoformat()
    return rows


def _snapshot(trigger: str) -> dict:
    nested = connection.in_atomic_block
    with transaction.atomic():
        if connection.vendor == "postgresql" and not nested:
            with connection.cursor() as cursor:
                cursor.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        models = _schema(upgrading=trigger == "before_upgrade")
        if connection.vendor == "postgresql" and nested:
            # 外层已发生查询时无法切换隔离级别。全部表锁到齐后才开始读取。
            names = ", ".join(connection.ops.quote_name(n) for n in sorted([*models, _USERS]))
            with connection.cursor() as cursor:
                cursor.execute(f"LOCK TABLE {names} IN SHARE MODE")
        tables = {name: _rows(model) for name, model in models.items()}
        tables[_USERS] = _rows(User)
        tables.setdefault(_MAINTENANCE, [])
        return tables


def _encode(value) -> bytes:
    return json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=True,
                      separators=(",", ":")).encode("utf-8")


def _digest(value) -> str:
    return sha256(_encode(value)).hexdigest()


def _manifest(tables) -> dict:
    return {name: {"count": len(rows), "sha256": _digest(rows)} for name, rows in tables.items()}


def _publish(folder: Path, bid: str, raw: bytes) -> None:
    # 临时文件与最终产物同盘。只清理本次失败写入的未发布临时文件。
    with tempfile.NamedTemporaryFile(dir=folder, delete=False) as tmp:
        path = Path(tmp.name)
        try:
            tmp.write(raw)
            tmp.flush()
            os.fsync(tmp.fileno())
            tmp.close()
            os.replace(path, folder / f"{bid}.json")
        finally:
            tmp.close()
            path.unlink(missing_ok=True)


def create(trigger: str) -> dict:
    started = monotonic()
    try:
        folder = _directory()
        signer = _signer()
        if trigger not in _TRIGGERS:
            raise BackupError("不支持的备份触发方式。")
        bid = uuid4().hex
        tables = _snapshot(trigger)
        version = next(v for v, names in _layouts() if names == set(tables))
        manifest = {"id": bid, "trigger": trigger, "versions": version, "tables": _manifest(tables)}
        raw = _encode({"manifest": manifest, "signature": signer.sign(_digest(manifest)), "tables": tables})
        _publish(folder, bid, raw)
        return {"id": bid, "time": timezone.now().isoformat(), "count": sum(map(len, tables.values())),
                "duration_ms": int((monotonic() - started) * 1000), "trigger": trigger}
    except BackupError:
        raise
    except OSError:
        raise BackupError("备份写入失败，请检查本地目录权限和剩余磁盘空间。") from None
    except Exception:
        raise BackupError("无法创建完整的数据库快照，已停止操作。") from None


def _read_file(bid: str) -> bytes:
    if not isinstance(bid, str) or not re.fullmatch(r"[0-9a-f]{32}", bid):
        raise BackupError("备份标识无效。")
    path = _directory() / f"{bid}.json"
    if path.is_symlink() or not path.is_file():
        raise BackupError("备份文件不存在或包含链接。")
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
    with os.fdopen(os.open(path, flags), "rb") as stream:
        st = os.fstat(stream.fileno())
        if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1:
            raise BackupError("仅支持独立的本机备份文件。")
        return stream.read()


def _verified(bid: str) -> tuple[dict, dict]:
    # 在隔离内存中完整验证之后交给恢复事务。校验不查询当前数据或运行输入中的指令。
    try:
        raw = _read_file(bid)
        package = json.loads(raw)
        manifest, tables = package["manifest"], package["tables"]
        if (set(package) != {"manifest", "signature", "tables"} or raw != _encode(package)
                or _signer().unsign(package["signature"]) != _digest(manifest)
                or manifest["id"] != bid or manifest["trigger"] not in _TRIGGERS):
            raise BackupError("备份标识、签名或文件内容校验失败。")
        expected = next((names for v, names in _layouts() if v == manifest["versions"]), None)
        if expected is None:
            raise BackupError("备份版本不匹配，请使用相匹配的应用和数据库。")
        if set(tables) != expected or _manifest(tables) != manifest["tables"]:
            raise BackupError("备份缺少业务表或内容摘要不匹配。")
        for name, rows in tables.items():
            if any(set(row) != set(_COLUMNS[name]) for row in rows):
                raise BackupError("备份记录字段与版本不匹配。")

        def count(*models):
            return sum(len(tables[m._meta.db_table]) for m in models)

        checks = [{"name": label, "ok": True} for label in ("本机签名", "版本清单", *sorted(tables))]
        # 旧版本尚未安装的表使用空集回切，恢复前副本仍能找回新增记录。
        tables.update({name: [] for name in set(_COLUMNS) - expected})
        counts = {
            "records": count(Record),
            "imports": count(Entry),
            "jobs": count(Job),
            "conflicts": count(Conflict),
            "snapshots": count(Snapshot),
            "grants": count(WorkspaceMembership, WorkspaceMembership.shops.through, ErpGrant, WarehouseGrant),
            "events": count(AuthorizationEvent, IdentitySwitchEvent, ScopeEvent, RecordEvent, ImportEvent, JobEvent)
                      + count(ReviewEvent, Assignment, Operation) + len(tables[_MAINTENANCE]),
        }
        return {"id": bid, "valid": True, "versions": manifest["versions"], "counts": counts,
                "checks": checks, "digest": sha256(raw).hexdigest()}, tables
    except BackupError:
        raise
    except Exception:
        raise BackupError("备份不可读取、已损坏或签名无效，校验失败。") from None


def inspect(backup_id: str) -> dict:
    return _verified(backup_id)[0]


def _accounts(saved: list[dict]) -> None:
    current = {r["id"]: r for r in _rows(User)}
    active = set()
    for row in saved:
        local = current.get(row["id"])
        if not local or any(row[k] != local[k] for k in ("username", "date_joined")):
            raise BackupError("备份账号与本机账号不匹配，无法安全恢复授权。")
        if row["is_active"]:
            active.add(row["id"])
    # 不覆盖新口令。后建的账号保留认证记录但不再允许登录，以便用恢复前副本还原。
    User.objects.exclude(pk__in=active).update(is_active=False)
    User.objects.filter(pk__in=active).update(is_active=True)


def restore(backup_id: str, digest: str) -> None:
    """调用方先取得维护互斥锁、复核权限并保留副本。恢复及其审计同一外层事务提交。"""
    info, tables = _verified(backup_id)
    if info["digest"] != digest:
        raise BackupError("备份与预览不一致，请重新校验。")
    try:
        with transaction.atomic():
            models = _schema()
            _accounts(tables[_USERS])
            # PROTECT 禁止逐条删除有前版的修订链，按反向依赖逐表清空后恢复原主键。
            with connection.cursor() as cursor:
                for model in reversed(_TABLES):
                    table = connection.ops.quote_name(model._meta.db_table)
                    cursor.execute(f"DELETE FROM {table}")
            for model in _TABLES:
                for row in tables[model._meta.db_table]:
                    # raw 保留原时间戳，不触发 auto_now_add 重写历史事件时间。
                    model(**row).save_base(raw=True, force_insert=True)
            if _MAINTENANCE in models:
                event = models[_MAINTENANCE]
                present = set(event.objects.values_list("pk", flat=True))
                for row in tables[_MAINTENANCE]:
                    if row["id"] not in present:
                        event(**row).save_base(raw=True, force_insert=True)
            connection.check_constraints()
            Session.objects.all().delete()
    except BackupError:
        raise
    except Exception:
        raise BackupError("恢复失败，已回滚业务数据、授权与会话。") from None
