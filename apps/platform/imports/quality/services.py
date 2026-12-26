"""质量中心。沿用导入权限和店铺写锁，候选金额只在人工确认后进入有效版本。"""
from datetime import date, datetime
from types import SimpleNamespace

from django.db import connection, transaction
from django.db.models import F, Q
from django.utils import timezone

from accounts import grants, services as accounts
from accounts.models import WorkspaceMembership
from finance.basis.model import to_decimal
from imports import ledger
from imports.files import FIELDS
from imports.models import Batch, Entry, ImportEvent
from workspaces.models import Shop
from workspaces.services import WorkspaceNotConfigured

from .models import Conflict, Scan, SourceRule


_COST = "fees.amount"
_FIELDS = (_COST, "orders.sales", "rates.rate", "actual.amount", "expected.expected_amount")


def _invalid():
    return ledger.ImportFailure("invalid_quality", "请核对账期、来源、扫描时间或复核依据。", 400)


def _stale():
    return ledger.ImportFailure("quality_stale", "原始明细、来源规则或复核状态已变化，请重新核对。", 409)


def _area(request, data, *, writing=True):
    shop = ledger._access(request, data.get("shop"), lock=writing, browse=not writing)
    period = data.get("period")
    if not isinstance(period, str) or date.fromisoformat(period + "-01").isoformat() != period + "-01":
        raise _invalid()
    return shop, period


def _text(value):
    if not isinstance(value, str) or not value.strip() or "\x00" in value:
        raise _invalid()
    value.encode()
    return value.strip()


def _latest(shop, field):
    return SourceRule.objects.filter(shop=shop, field=field).order_by("-version").first()


def _check(rows, period):
    from .checks import check
    return check(rows, period=period)


def _issues(shop, period, version):
    entries = ledger._current(shop, version).filter(
        batch__period=period, linked__isnull=True,
    ).order_by("batch__version", "line")
    rows = [
        {"kind": row.batch.kind, "record_id": row.record_id, "source": row.batch.source,
         "values": row.values, "status": row.status}
        for row in entries
    ]
    return _check(rows, period)


def _case(case):
    return {
        "id": case.pk, "record_id": case.entry.record_id, "field": case.field,
        "original": case.entry.values["amount"], "candidate": case.values["amount"],
        "currency": case.values["currency"], "original_source": case.entry.batch.source,
        "candidate_source": case.source, "rule_version": case.rule.version if case.rule_id else 0,
        "state": case.state, "reason": case.reason, "version": case.decided_version or case.version,
        "candidate_record_id": case.values["record_id"], "candidate_file_id": case.file_id,
        "line": case.line, "successor_id": case.successor_id, "decided_by": case.decided_by,
        "decided_at": case.decided_at.isoformat() if case.decided_at else None,
    }


@ledger._service
def overview(request, data) -> dict:
    shop, period = _area(request, data, writing=False)
    version = ledger._version(shop)
    rules = SourceRule.objects.filter(shop=shop).order_by("field", "-version")
    active = {}
    for row in rules:
        active.setdefault(row.field, {"field": row.field, "source": row.source, "version": row.version})
    cases = Conflict.objects.filter(entry__batch__shop=shop, entry__batch__period=period).select_related(
        "entry__batch", "rule"
    ).order_by("-pk")
    scans = Scan.objects.filter(shop=shop, period=period).order_by("-pk")
    return {
        "version": version, "issues": _issues(shop, period, version), "rules": list(active.values()),
        "cases": [_case(c) for c in cases],
        "scans": [{"id": s.pk, "scheduled_at": s.scheduled_at.isoformat(), "state": s.state,
                   "version": s.version, "issues": s.issues} for s in scans],
    }


@ledger._service
@transaction.atomic
def rule(request, data):
    shop, _ = _area(request, data)
    field, version = data.get("field"), data.get("version")
    source = _text(data.get("source"))
    if field not in _FIELDS or len(source) > 128 or type(version) is not int:
        raise _invalid()
    old = _latest(shop, field)
    if version != (old.version if old else 0):
        raise _stale()
    SourceRule.objects.create(shop=shop, field=field, source=source, version=version + 1,
                              actor=request.platform_scope.identity.actor)


@ledger._service
@transaction.atomic
def schedule(request, data):
    shop, period = _area(request, data)
    scheduled = datetime.fromisoformat(_text(data.get("scheduled_at")))
    if timezone.is_naive(scheduled):
        raise _invalid()
    member = request.platform_scope.membership
    Scan.objects.create(shop=shop, period=period, scheduled_at=scheduled, member=member,
                        revision=member.revision, actor=request.user, version=ledger._version(shop))


def _permitted(scan):
    # 原操作者和所切换的身份都必须仍有效。按手录写入的相同顺序锁定成员和店铺。
    members = WorkspaceMembership.objects.filter(workspace=scan.shop.workspace).filter(
        Q(pk=scan.member_id) | Q(account__user_id=scan.actor_id)
    )
    list(members.order_by("pk").select_for_update(of=("self",)).values_list("pk", flat=True))
    member = scan.member
    session = {}
    if member.account.user_id != scan.actor_id:
        session["demo_user_id"] = member.account.user_id
    try:
        scope = accounts.session_scope(SimpleNamespace(user=scan.actor, session=session), [scan.shop.workspace.code])
    except (accounts.AccountNotProvisioned, accounts.WorkspaceScopeDenied, WorkspaceNotConfigured):
        return False
    return (scope.membership.pk == scan.member_id and scope.membership.revision == scan.revision
            and "finance" in scope.membership.roles and scope.identity.workspace["code"] == scope.workspace.code
            and grants.visible_shops(scope).select_for_update(of=("self",)).filter(pk=scan.shop_id).exists()
            and ledger._version(scan.shop) == scan.version)


@transaction.atomic
def run_due() -> bool:
    """一次只领取一个到期扫描，读取和落库同一事务。"""
    if connection.vendor == "sqlite":
        Scan.objects.filter(pk=-1).update(revision=F("revision"))
    scan = Scan.objects.select_for_update(skip_locked=True).filter(
        scheduled_at__lte=timezone.now(), state="queued",
    ).order_by("scheduled_at", "pk").first()
    if not scan:
        return False
    if _permitted(scan):
        scan.issues = _issues(scan.shop, scan.period, scan.version)
        scan.state = "completed"
    else:
        scan.state = "failed"
    scan.save(update_fields=["state", "issues"])
    return True


def _verify_cost(entry, values):
    original = entry.values
    if (entry.status != "new" or not all(original.get(k) and values.get(k) for k in FIELDS["fees"])
            or any(original[k] != values[k] for k in ("shop", "order_no", "line_no", "fee_type", "currency"))
            or to_decimal(original["amount"]) == to_decimal(values["amount"])):
        raise ledger.ImportFailure("invalid_cost", "仅可核对同一明细、同一币种且依据齐全的费用差异。", 400)


@ledger._service
@transaction.atomic
def review(request, data):
    shop, period = _area(request, data)
    line = data.get("line")
    if type(line) is not int or line < 1 or data.get("kind") != "fees":
        raise _invalid()
    proof = ledger._proof(data.get("token"))
    plan = ledger._prepare(request, shop, data)
    if (proof["binding"] != plan.binding or proof["version"] != plan.version
            or proof["fingerprint"] != plan.fingerprint):
        raise ledger._stale()
    row = next((r for r in plan.rows if r["line"] == line), None)
    target = plan.targets.get(line)
    if (not row or row["resolution"] != "review" or row["status"] != "conflict"
            or row["errors"] or row["missing"] or len(row["matches"]) != 1 or not isinstance(target, Entry)):
        raise _invalid()
    entry = ledger._current(shop, plan.version).filter(
        pk=target.pk, batch__kind="fees", batch__period=period, linked__isnull=True,
    ).first()
    if not entry or (entry.batch.source == data["source"] and not row.get("manual_conflict")):
        raise _stale()
    _verify_cost(entry, row["values"])
    current = _latest(shop, _COST)
    # 同一规则下的同一份文件、同一行重发不重复建单。规则变更保留原核单。
    key = dict(entry=entry, field=_COST, source=data["source"], file_id=plan.file_id, line=line, rule=current)
    if any(c.values == row["values"] for c in Conflict.objects.filter(**key)):
        return
    mapping = data.get("mapping", {})
    raw = {k: v for k, v in row["raw"].items() if mapping.get(k, k) in FIELDS["fees"]}
    Conflict.objects.create(
        **key, raw=raw, values=row["values"], observed_at=datetime.fromisoformat(proof["observed"]),
        version=plan.version, actor=request.platform_scope.identity.actor,
    )


def _adopt(case, scope, shop, version):
    # 保留原明细的来源号及关联，只更正被核准的金额与依据。候选行号可回到原始文件。
    old = case.entry
    batch = Batch.objects.create(
        shop=shop, source=old.batch.source, kind="fees", period=old.batch.period,
        version=version, file_id=case.file_id, template_version=ledger._TEMPLATE,
        site=shop.site, timezone=shop.timezone, observed_at=case.observed_at,
        actor=scope.identity.actor, count=1,
    )
    values = {**old.values, "amount": case.values["amount"], "basis": case.values["basis"]}
    case.successor = Entry.objects.create(
        batch=batch, line=case.line, record_id=old.record_id, raw=case.raw, values=values,
        status="new", previous=old, manual_id=old.manual_id, reason=case.reason,
    )
    ImportEvent.objects.create(
        batch=batch, member=scope.membership, actor=batch.actor, version=version,
        action="correct", success=True, reason="已人工复核费用差异",
    )


@ledger._service
@transaction.atomic
def resolve(request, data):
    shop, period = _area(request, data)
    pk, choice = data.get("id"), data.get("decision")
    if type(pk) is not int or pk <= 0 or choice not in ("adopt", "keep"):
        raise _invalid()
    case = Conflict.objects.select_for_update(of=("self",)).select_related("entry__batch").filter(
        pk=pk, entry__batch__shop=shop, entry__batch__period=period,
    ).first()
    if not case:
        raise ledger._denied()
    version = ledger._version(shop)
    if (case.state != "pending" or case.rule != _latest(shop, case.field)
            or not ledger._current(shop, version).filter(pk=case.entry_id, linked__isnull=True).exists()):
        raise _stale()
    _verify_cost(case.entry, case.values)
    case.reason = _text(data.get("reason"))
    case.decided_by = request.platform_scope.identity.actor
    case.decided_at = timezone.now()
    if choice == "adopt":
        version += 1
        _adopt(case, request.platform_scope, shop, version)
        case.state = "adopted"
    else:
        case.state = "kept"
    case.decided_version = version
    case.save(update_fields=["reason", "decided_by", "decided_at", "state", "decided_version", "successor"])
