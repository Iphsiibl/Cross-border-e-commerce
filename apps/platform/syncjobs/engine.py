"""只读同步。每次领取一页，事务外取数，复核租约、身份和版本后原子推进。"""
from __future__ import annotations

from datetime import date, datetime, timedelta
from hashlib import sha256
import secrets

from django.conf import settings
from django.core import signing
from django.db import DatabaseError, connection, transaction
from django.db.models import Count, F, Q
from django.utils import timezone

from accounts import grants, services as accounts
from accounts.models import ErpGrant, WorkspaceMembership
from erp_client import OrderPage, Rejected
from imports.models import Batch
from workbench.services import publish_notification
from workspaces.models import Shop, Workspace
from workspaces.services import WorkspaceNotConfigured

from .models import Job, JobEvent, SyncOrder

_LIMIT = 50
_MAX_ATTEMPTS = 3
_INTERVAL = timedelta(seconds=1)
_LEASE = timedelta(seconds=60)
_SCENARIOS = ("normal", "repeat", "refund", "renamed", "rate", "drift")
_CATEGORIES = ("normal", "refund", "cancelled", "exception", "other")
_SALT = "platform.sync.preview.v1"
_DENIED = "同步授权失效或来源拒绝访问，已停止。"
_CHANGED = "授权版本或店铺数据版本已变化，请重新预览。"
_INCOMPLETE = "覆盖量、记录唯一性或订单日期未通过核对，请重新预览。"
_FORMAT = "来源字段或格式已变化，请核对后重试。"
_TEMPORARY = "来源暂不可用，请检查连接或限流情况。"
_INTERRUPTED = "执行中断，已保留上次成功检查点。"
_RETRYABLE = (_TEMPORARY, _FORMAT, _INTERRUPTED)


class JobError(Exception):
    def __init__(self, code: str, detail: str, status: int):
        super().__init__(detail)
        self.code, self.detail, self.status = code, detail, status


def _denied():
    return JobError("sync_denied", _DENIED, 403)


def _invalid():
    return JobError("invalid_sync", "请核对订单范围、日期、回放场景及定时时间。", 400)


def _stale():
    return JobError("sync_stale", _CHANGED, 409)


def _now():
    return timezone.now()


def _read_page(**kwargs):
    from .source import read_page
    return read_page(**kwargs)


def _write_lock():
    # SQLite 先取得写锁，防止两个读事务同时升级。部署环境由 PostgreSQL 行锁仲裁。
    if connection.vendor == "sqlite":
        Job.objects.filter(pk=-1).update(attempts=F("attempts"))


def _scope(member_id: int, *, lock: bool):
    members = WorkspaceMembership.objects.select_related("account__user")
    if lock:
        members = members.select_for_update(of=("self",))
    member = members.filter(pk=member_id, is_active=True).first()
    if not member:
        raise _denied()
    try:
        scope = accounts.resolve_scope(member.account.user)
    except (accounts.AccountNotProvisioned, accounts.WorkspaceScopeDenied, WorkspaceNotConfigured):
        raise _denied() from None
    if scope.membership.pk != member_id or not grants.is_manager(scope):
        raise _denied()
    return scope


def _admin(request, *, lock=False):
    scope = _scope(request.platform_scope.membership.pk, lock=lock)
    if scope.membership.account.user_id != request.user.pk or request.session.get("demo_user_id") is not None:
        raise _denied()
    return scope


def _targets(scope):
    workspace = scope.workspace
    if workspace.kind == Workspace.Kind.DEMO:
        if not scope.membership.initial_admin or workspace.code != "DEMO":
            return {}
        shop = Shop.objects.filter(workspace=workspace, code="US-01").first()
        return {("replay", "US-01", "REPLAY"): (shop, None)} if shop else {}
    return {
        ("erp", pair.shop.code, pair.warehouse.code): (pair.shop, pair.warehouse)
        for pair in grants.visible_warehouses(scope).order_by("shop__code", "warehouse__code")
    }


def _target(scope, key, *, lock):
    pair = _targets(scope).get(key)
    if not pair:
        raise _denied()
    shop, warehouse = pair
    if lock:
        Shop.objects.select_for_update().get(pk=shop.pk)
        if warehouse and not ErpGrant.objects.select_for_update().filter(
            membership=scope.membership, shop=shop, warehouse=warehouse
        ).exists():
            raise _denied()
    version = Batch.objects.filter(shop=shop).order_by("-version").values_list("version", flat=True).first()
    return shop, warehouse, version or 0


def _key(job):
    return job.source, job.shop.code, job.warehouse.code if job.warehouse_id else "REPLAY"


def _check(job):
    scope = _scope(job.member_id, lock=True)
    shop, warehouse, version = _target(scope, _key(job), lock=True)
    if shop.pk != job.shop_id or (warehouse and warehouse.pk != job.warehouse_id):
        raise _denied()
    if scope.membership.revision != job.revision or version != job.version:
        raise _stale()


def _plan(request, payload, *, submit=False):
    scope = _admin(request, lock=submit)
    keys = {"source", "shop", "warehouse", "start", "end", "scenario", "scheduled_at"}
    if submit:
        keys.add("token")
    if not isinstance(payload, dict) or payload.keys() - keys:
        raise _invalid()
    source = payload.get("source")
    scenario = payload.get("scenario", "normal")
    key = source, payload.get("shop"), payload.get("warehouse")
    if (not all(isinstance(k, str) and k for k in key) or scenario not in _SCENARIOS
            or (source == "erp" and scenario != "normal")):
        raise _invalid()
    shop, warehouse, version = _target(scope, key, lock=submit)
    try:
        start, end = (date.fromisoformat(payload[k]) for k in ("start", "end"))
        stamp = payload.get("scheduled_at", "")
        scheduled = None if stamp in ("", None) else datetime.fromisoformat(stamp)
    except (KeyError, ValueError, TypeError):
        raise _invalid() from None
    if (start > end or start.isoformat() != payload["start"] or end.isoformat() != payload["end"]
            or (scheduled and timezone.is_naive(scheduled))):
        raise _invalid()
    return Job(member=scope.membership, shop=shop, warehouse=warehouse, source=source, scenario=scenario,
               start=start, end=end, scheduled_at=scheduled, revision=scope.membership.revision, version=version)


def _binding(request, job):
    return [sha256(request.session.session_key.encode()).hexdigest(), request.user.pk, job.member_id,
            job.revision, job.version, job.shop_id, job.warehouse_id, *_key(job), job.scenario,
            job.start.isoformat(), job.end.isoformat(), job.scheduled_at.isoformat() if job.scheduled_at else ""]


def _fetch(job):
    source, shop, warehouse = _key(job)
    return _read_page(source=source, shop=shop, warehouse=warehouse, start=job.start, end=job.end,
                      scenario=job.scenario, offset=job.checkpoint, limit=_LIMIT, attempt=job.attempts)


def _orders(job, page: OrderPage):
    if (type(page.total) is not int or not len(page.items) <= page.total < 2**63
            or len(page.items) > _LIMIT):
        raise Rejected("format")
    _, shop, warehouse = _key(job)
    rows = {}
    for item in page.items:
        if not isinstance(item, dict) or (item.get("store_name"), item.get("shipping_warehouse")) != (shop, warehouse):
            raise Rejected("scope")
        number = item.get("order_sn")
        if not isinstance(number, str) or not number.strip():
            raise Rejected("format")
        try:
            day = datetime.fromisoformat(item["order_time"]).date() if item.get("order_time") else None
            digest = sha256(number.encode()).hexdigest()
        except (TypeError, ValueError):
            raise Rejected("format") from None
        if day and not job.start <= day <= job.end:
            raise Rejected("scope")
        category = item.get("status")
        if item.get("refund_status") == "refunded":
            category = "refund"
        if category not in _CATEGORIES:
            category = "other"
        rows[digest] = SyncOrder(job=job, order_key=digest, day=day, category=category)
    return rows


def _failure(error):
    if error.code in ("denied", "scope", "credentials") or error.status in (401, 403):
        return _DENIED
    if error.code == "certificate":
        return "来源证书校验失败，已停止。"
    if error.code == "format":
        return _FORMAT
    return _TEMPORARY


def preview(request, payload: dict) -> dict:
    job = _plan(request, payload)
    try:
        page = _fetch(job)
        orders = _orders(job, page)
    except Rejected as exc:
        reason = _failure(exc)
        if reason == _DENIED:
            raise _denied() from None
        raise JobError("sync_unavailable", reason, 503) from None
    # 取数期间可能撤权。返回汇总前重新核验。
    with transaction.atomic():
        _check(job)
    counts = dict.fromkeys(_CATEGORIES, 0)
    for order in orders.values():
        counts[order.category] += 1
    token = signing.dumps({"binding": _binding(request, job), "total": page.total,
                           "nonce": secrets.token_hex(16)}, key=settings.SESSION_BOOT_ID, salt=_SALT)
    label = "本机合成回放" if job.source == "replay" else "模拟 ERP 只读抽样"
    missing = sum(row.day is None for row in orders.values())
    detail = f"{label}，仅展示首批 {len(orders)} 个不同订单的覆盖，未验证完整账期。"
    if missing:
        detail += f"其中 {missing} 单缺少订单日期。"
    return {"total": page.total, "source": job.source, "token": token, "coverage": counts,
            "detail": detail}


def _event(job, actor, action):
    JobEvent.objects.create(job=job, actor=actor, action=action, state=job.state,
                            checkpoint=job.checkpoint, reason=job.reason)


def _actions(job):
    if job.state in ("queued", "running"):
        return ["pause", "cancel"]
    if job.state == "paused":
        return ["resume", "cancel"]
    if job.state == "failed" and job.attempts < _MAX_ATTEMPTS and job.reason in _RETRYABLE:
        return ["retry", "cancel"]
    return ["cancel"] if job.state in ("failed", "incomplete") else []


def _item(job, counts=None):
    if counts is None:
        counts = dict.fromkeys(_CATEGORIES, 0)
        counts.update(SyncOrder.objects.filter(job=job).values_list("category").annotate(n=Count("pk")))
    source, shop, warehouse = _key(job)
    return {
        "id": job.pk, "state": job.state, "shop": shop, "warehouse": warehouse, "source": source,
        "start": job.start.isoformat(), "end": job.end.isoformat(), "processed": job.processed,
        "total": job.total, "checkpoint": job.checkpoint, "attempts": job.attempts,
        "reason": job.reason, "trace_id": job.trace_id, "scenario": job.scenario,
        "scheduled_at": job.scheduled_at.isoformat() if job.scheduled_at else "",
        "coverage": counts, "actions": _actions(job),
    }


def overview(request) -> dict:
    scope = _admin(request)
    targets = _targets(scope)
    # 先过滤允许的店仓组合。进度与分类数从同一条查询读取，避免翻页提交时混用两个时点。
    allowed = Q(pk__in=[])
    for shop, warehouse in targets.values():
        allowed |= Q(shop=shop, warehouse=warehouse)
    jobs = Job.objects.filter(allowed, member=scope.membership).select_related("shop", "warehouse")
    jobs = jobs.annotate(**{
        key: Count("syncorder", filter=Q(syncorder__category=key)) for key in _CATEGORIES
    }).order_by("-pk")
    return {
        "shops": [{"shop": shop, "warehouse": warehouse, "source": source}
                  for source, shop, warehouse in targets],
        "jobs": [_item(job, {k: getattr(job, k) for k in _CATEGORIES}) for job in jobs if _key(job) in targets],
    }


@transaction.atomic
def create(request, payload: dict) -> dict:
    _write_lock()
    job = _plan(request, payload, submit=True)
    token = payload.get("token")
    if not isinstance(token, str) or not token.isascii():
        raise _stale()
    try:
        proof = signing.loads(token, key=settings.SESSION_BOOT_ID, salt=_SALT, fallback_keys=[])
    except signing.BadSignature:
        raise _stale() from None
    if proof["binding"] != _binding(request, job):
        raise _stale()
    job.token_hash = sha256(token.encode()).hexdigest()
    existing = Job.objects.filter(token_hash=job.token_hash).first()
    if existing:
        return _item(existing)
    job.trace_id = secrets.token_hex(16)
    job.total = proof["total"]
    job.available_at = _now()
    job.save()
    _event(job, request.user.username, "schedule" if job.scheduled_at else "submit")
    return _item(job)


@transaction.atomic
def control(request, pk: int, action: str) -> dict:
    _write_lock()
    job = Job.objects.select_for_update().filter(pk=pk, member=request.platform_scope.membership).first()
    if not job:
        raise _denied()
    _admin(request, lock=True)
    _check(job)
    if action not in _actions(job):
        raise JobError("invalid_transition", "当前任务不支持该操作，请刷新状态。", 409)
    if action == "retry":
        job.attempts += 1
    job.state = {"pause": "paused", "cancel": "cancelled"}.get(action, "queued")
    job.reason = ""
    job.save()
    _event(job, request.user.username, action)
    return _item(job)


def _save(job, state, reason=""):
    job.state = state
    job.reason = reason
    job.lease_id = ""
    job.lease_until = None
    job.save()
    _event(job, "worker", "page")


@transaction.atomic
def _claim():
    # PostgreSQL 只在领取事务持有全局锁。请求期间由持久租约阻止重复领取。
    if connection.vendor == "postgresql":
        with connection.cursor() as cursor:
            cursor.execute("SELECT pg_try_advisory_xact_lock(704591)")
            if not cursor.fetchone()[0]:
                return None
    _write_lock()
    now = _now()
    if Job.objects.filter(Q(lease_until__gt=now) | Q(available_at__gt=now)).exists():
        return None
    queue = Job.objects.select_for_update()
    job = queue.filter(state="running").first()
    if job:
        job.attempts += 1
        if job.attempts >= _MAX_ATTEMPTS:
            _save(job, "failed", _INTERRUPTED)
            return job
    else:
        job = queue.filter(Q(scheduled_at__isnull=True) | Q(scheduled_at__lte=now),
                           state="queued", available_at__lte=now).order_by("available_at", "pk").first()
    if not job:
        return None
    try:
        _check(job)
    except JobError as exc:
        _save(job, "failed", exc.detail)
        return job
    job.state = "running"
    job.reason = ""
    job.lease_id = secrets.token_hex(16)
    job.lease_until = now + _LEASE
    job.available_at = now + _INTERVAL
    job.save()
    _event(job, "worker", "claim")
    return job


def _apply(job, page):
    orders = _orders(job, page)
    if page.total != job.total:
        _save(job, "incomplete", _INCOMPLETE)
        return
    existing = SyncOrder.objects.filter(job=job)
    new = len(orders) - existing.filter(order_key__in=orders).count()
    if job.processed + new > job.total or (not new and job.processed < job.total):
        _save(job, "incomplete", _INCOMPLETE)
        return
    # 延迟退款更新已有订单的覆盖类型；同一页、重叠页和重投都不会重复加计。
    SyncOrder.objects.bulk_create(list(orders.values()), update_conflicts=True,
                                  unique_fields=["job", "order_key"], update_fields=["category", "day"])
    job.processed += new
    job.checkpoint = job.processed
    if job.processed < job.total:
        _save(job, "queued")
    elif existing.filter(day__isnull=True).exists():
        _save(job, "incomplete", _INCOMPLETE)
    else:
        _save(job, "completed")
        publish_notification(member=job.member, event_key=f"sync:{job.pk}", kind="sync_completed")


@transaction.atomic
def _finish(claim, page=None, error=None):
    _write_lock()
    job = Job.objects.select_for_update().filter(pk=claim.pk, lease_id=claim.lease_id).first()
    if not job:
        return
    # 同一租约内暂停、甚至立即续跑，都不能覆盖来源的不可重试拒绝。已取消的任务保持取消。
    if job.state in ("paused", "queued") and isinstance(error, Rejected):
        reason = _failure(error)
        if reason not in _RETRYABLE:
            _save(job, "failed", reason)
            return
    if job.state != "running":
        # 取数期间有暂停或取消。保留控制结果，丢弃刚收到的整页。
        job.lease_id = ""
        job.lease_until = None
        job.save(update_fields=["lease_id", "lease_until"])
        return
    try:
        _check(job)
    except JobError as exc:
        _save(job, "failed", exc.detail)
        return
    if error:
        if isinstance(error, Rejected):
            if error.code == "http" and error.status == 429:
                job.attempts += 1
                if job.attempts < _MAX_ATTEMPTS:
                    job.available_at = _now() + timedelta(seconds=2 ** job.attempts)
                    _save(job, "queued", "来源限流，正在等待重试。")
                    return
            _save(job, "failed", _failure(error))
        else:
            _save(job, "failed", _INTERRUPTED)
        return
    try:
        _apply(job, page)
    except Rejected as exc:
        _save(job, "failed", _failure(exc))


def run_once() -> bool:
    """外层命令持有恢复共享锁。一次最多取一页，不在等待网络时锁住业务事务。"""
    job = _claim()
    if not job:
        return False
    if job.state == "running":
        try:
            page = _fetch(job)
            _finish(job, page=page)
        except (Rejected, DatabaseError, OSError, ValueError) as exc:
            # 本页、通知或事件失败时事务已回滚，独立登记失败位置，绝不保存异常原文。
            _finish(job, error=exc)
    return True
