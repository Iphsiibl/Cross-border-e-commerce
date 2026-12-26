"""FR-095 按服务端身份和店铺预检、确认、追溯。预览令牌不授予任何权限。"""
from __future__ import annotations

import base64
from dataclasses import dataclass
from datetime import date, datetime
from functools import wraps
from hashlib import sha256
import json
import re

from django.conf import settings
from django.core import signing
from django.db import DatabaseError, transaction
from django.db.models import Q
from django.utils import timezone

from accounts import services as accounts
from finance.basis.model import to_decimal
from records.models import Record
from records.services import authorize
from workbench.services import ScopeDenied
from workspaces.models import Shop, Workspace
from workspaces.services import WorkspaceNotConfigured

from .files import FIELDS, FileError
from .models import Batch, Entry, ImportEvent
from .preview import KnownRecord, Scope, preview
from .samples import sample_file


class ImportFailure(Exception):
    def __init__(self, code: str, detail: str, status: int):
        super().__init__(detail)
        self.code, self.detail, self.status = code, detail, status


def _invalid():
    return ImportFailure("invalid_import", "请检查导入参数、文件格式与字段映射。", 400)


def _denied():
    return ImportFailure("import_denied", "当前身份或范围不可访问该导入数据。", 403)


def _stale():
    return ImportFailure("preview_stale", "文件、授权或数据版本已变化，请重新预览。", 409)


def _service(method):
    @wraps(method)
    def guarded(*args, **kwargs):
        try:
            return method(*args, **kwargs)
        except (ScopeDenied, accounts.AccountNotProvisioned, accounts.WorkspaceScopeDenied,
                WorkspaceNotConfigured, Shop.DoesNotExist):
            raise _denied() from None
        except FileError as exc:
            raise ImportFailure("invalid_file", str(exc), 400) from None
        except DatabaseError:
            raise ImportFailure("import_unavailable", "导入数据或审计暂不可用，请重试。", 503) from None
        except (ValueError, OverflowError, RecursionError):
            raise _invalid() from None
    return guarded


def _access(request, code, *, lock=False, browse=False) -> Shop:
    # 与手录共用成员、店铺锁，锁内重新加载操作者和当前演示身份。
    if not lock:
        request.platform_scope = accounts.session_scope(request, [request.platform_scope.workspace.code])
    shop = authorize(request, code, "save" if lock else "calculate")
    roles = request.platform_scope.membership.roles
    if "finance" not in roles and not (browse and "viewer" in roles):
        raise _denied()
    return shop


def _version(shop):
    return Batch.objects.filter(shop=shop).order_by("-version").values_list("version", flat=True).first() or 0


def _current(shop, version):
    return Entry.objects.select_related("batch").filter(
        batch__shop=shop, batch__version__lte=version,
    ).filter(Q(successor__isnull=True) | Q(successor__batch__version__gt=version))


_MANUAL = "手录"
_SAMPLE = "合成样例 A"
_TEMPLATE = "V1.2/FR-094/1"
_SALT = "platform.import.preview.v1"


def _known(shop, version, source, kind):
    records = {}
    entries = _current(shop, version).filter(batch__kind=kind).order_by("pk")
    associated = set()
    for row in entries:
        if not row.linked_id or row.batch.source == source:
            records[row.batch.source, row.record_id] = row
            if row.manual_id:
                associated.add(row.manual_id)
    if kind == "orders":
        manual = Record.objects.filter(shop=shop, successor__isnull=True).order_by("pk")
        for row in manual:
            # 已通过导入行命中的同一手录依据只呈现一次。
            if row.pk not in associated:
                records[_MANUAL, row.source_id] = row
    return records


def _as_known(shop, source, kind, row):
    if isinstance(row, Entry):
        values = row.values
    else:
        values = {key: row.inputs.get(key) for key in ("sku", "sales", "discount", "refund", "received")}
        values.update(shop=shop.code, record_id=row.source_id, order_no=row.order_id)
    return KnownRecord(shop.workspace.code, source, kind, values)


def _digest(data) -> str:
    return sha256(json.dumps(data, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def _sample(raw, values, examples):
    # 不信任客户端来源标签。替换店铺、换表头、重排或忽略列都不能把样例改造成业务依据。
    original = set(raw.values()) - {None, ""}
    if original.intersection({_SAMPLE, "DEMO-FX"}):
        return True
    return any(example.issubset(original) or example.issubset(set(values.values())) for example in examples)


def _rate_conflicts(known, rows):
    # 同来源号的更正优先命中旧版，还须检查新日期与其他行是否矛盾。
    rates = {}
    for row in (*known.values(), *rows):
        values = row.values
        day = values.get("rate_date")
        if day and values.get("direction") and values.get("rate"):
            rates.setdefault((day, values["direction"]), set()).add(values["rate"])
    return {key for key, values in rates.items() if len(values) > 1}


@dataclass
class _Plan:
    version: int
    file_id: str
    binding: str
    rows: list[dict]
    counts: dict
    blocked: bool
    targets: dict[int, Entry | Record]
    known: dict

    @property
    def fingerprint(self):
        return _digest([self.rows, [(line, target.pk) for line, target in self.targets.items()]])


def _cost_differs(values, manual):
    return (manual and manual.get("cost") and manual.get("cost_currency") and values.get("amount")
            and (values.get("currency") != manual["cost_currency"]
                 or to_decimal(values["amount"]) != to_decimal(manual["cost"])))


def _same_detail(entry, values, period):
    return entry.batch.period == period and all(
        entry.values.get(k) == values.get(k) for k in ("order_no", "line_no", "fee_type")
    )


def _prepare(request, shop: Shop, payload: dict) -> _Plan:
    scope = request.platform_scope
    for key in ("source", "kind", "fmt", "period", "filename", "content"):
        text = payload.get(key)
        if not isinstance(text, str) or not text.strip() or "\x00" in text:
            raise _invalid()
    source, kind = payload["source"], payload["kind"]
    if (source != source.strip() or len(source) > 128 or source == _MANUAL or kind not in FIELDS
            or not isinstance(payload.get("mapping", {}), dict) or not isinstance(payload.get("units", {}), dict)):
        raise _invalid()
    data = base64.b64decode(payload["content"], validate=True)
    file_id = sha256(data).hexdigest()
    area = Scope(shop.workspace.code, shop.code, shop.workspace.kind == Workspace.Kind.DEMO)
    demo = area == Scope("DEMO", "US-01", True)
    if not demo and source == _SAMPLE:
        raise _denied()
    version = _version(shop)
    known = _known(shop, version, source, kind)
    mapping = payload.get("mapping", {})
    result = preview(
        data, payload["fmt"], scope=area, source=source, kind=kind, period=payload["period"],
        sheet=payload.get("sheet"), mapping=mapping, units=payload.get("units"),
        existing=(_as_known(shop, src, kind, row) for (src, _), row in known.items()),
    )
    examples = [] if demo else [
        {v for k, v in example.items() if k != "shop" and v}
        for example in json.loads(sample_file(kind, "json"))
    ]
    rows, targets = [], {}
    blocked = False
    seen = set()
    rates = _rate_conflicts(known, result.rows) if kind == "rates" else set()
    manual_costs = {}
    if kind == "fees":
        orders = _current(shop, version).select_related("manual").filter(
            batch__kind="orders", batch__period=payload["period"], linked__isnull=True, manual__isnull=False,
        )
        for order in orders:
            inputs = order.manual.inputs
            if inputs.get("cost") and inputs.get("cost_currency"):
                manual_costs[order.values.get("order_no"), order.values.get("line_no")] = inputs
    existing_costs = {}
    if kind == "orders":
        for fee in _current(shop, version).filter(batch__kind="fees", batch__period=payload["period"],
                                                  linked__isnull=True):
            if fee.values.get("fee_type") == "cost":
                key = (fee.values.get("order_no"), fee.values.get("line_no"))
                existing_costs.setdefault(key, []).append(fee.values)
    for row in result.rows:
        if any("超出授权范围" in e for e in row.errors) or (not demo and _sample(row.raw, row.values, examples)):
            raise _denied()
        rid = row.values.get("record_id")
        resolution = ""
        manual_conflict = False
        reason = row.reason
        if (row.values.get("rate_date"), row.values.get("direction")) in rates:
            reason = "同日同币对汇率不一致，请核对双方依据"
            blocked = True
        elif row.status == "conflict" and len(row.matches) == 1:
            match = row.matches[0]
            target = known.get((match.source, match.values.get("record_id")))
            if target:
                resolution = "correct" if match.source == source else "link"
                targets[row.line] = target
                if kind == "fees" and resolution == "link" and isinstance(target, Entry):
                    if target.values.get("currency") != row.values.get("currency"):
                        blocked, resolution, reason = True, "", "币种不同，须核对原币和来源。"
                    elif target.values.get("amount") != row.values.get("amount"):
                        blocked, resolution, reason = True, "review", "同一费用的来源金额不一致，需送交复核。"
        key = (row.values.get("order_no"), row.values.get("line_no"))
        target = targets.get(row.line)
        if kind == "orders" and target:
            original = target if isinstance(target, Record) else target.manual
            moved = resolution == "correct" and not _same_detail(target, row.values, payload["period"])
            if original and (row.values.get("order_no"), row.values.get("sku")) != (original.order_id, original.sku):
                blocked, resolution, reason = True, "", "订单或 SKU 变化，不能沿用原手录关联。"
            elif (original and (isinstance(target, Record) or moved)
                  and any(_cost_differs(values, original.inputs) for values in existing_costs.get(key, ()))):
                blocked, resolution, reason = True, "", "已导入费用与手录成本不一致，须先核对原值。"
        if (kind == "fees" and not row.errors and row.values.get("fee_type") == "cost"
                and _cost_differs(row.values, manual_costs.get(key))):
            if row.status in ("new", "incomplete") or (resolution == "correct" and target.status != "new"):
                blocked, reason = True, "与关联的手录成本不一致。请先导入手工费用原值与依据，再送交候选复核。"
            elif resolution == "correct":
                if not _same_detail(target, row.values, payload["period"]):
                    blocked, resolution, reason = True, "", "费用归属变化且与手录成本不符，请核对原始明细。"
                elif row.values.get("currency") != target.values.get("currency"):
                    blocked, resolution, reason = True, "", "与手录成本币种不符，须核对原币和来源。"
                elif row.values["amount"] != target.values.get("amount"):
                    blocked, resolution, reason = True, "review", "更正金额与手录成本不符，需送交复核。"
                    manual_conflict = True
        if row.errors or (row.status == "conflict" and not resolution):
            blocked = True
        if row.status != "duplicate" and rid in seen:
            blocked = True
        seen.add(rid)
        rows.append({
            "line": row.line, "raw": row.raw, "values": row.values, "status": row.status,
            "errors": list(row.errors), "missing": list(row.missing), "reason": reason,
            "resolution": resolution, "manual_conflict": manual_conflict,
            "matches": [{"source": m.source, "values": m.values} for m in row.matches],
        })
    binding = _digest([
        request.session.session_key, request.user.pk, scope.membership.pk, scope.membership.revision,
        shop.pk, shop.workspace_id, shop.site, shop.timezone, _TEMPLATE, file_id,
        {k: payload.get(k) for k in ("source", "kind", "fmt", "period", "filename", "sheet", "mapping", "units")},
    ])
    return _Plan(version, file_id, binding, rows, result.counts, blocked, targets, known)


@_service
def propose(request, payload: dict) -> dict:
    from .quality.checks import check

    shop = _access(request, payload.get("shop"))
    observed = timezone.now().isoformat()
    plan = _prepare(request, shop, payload)
    proof = {
        "binding": plan.binding, "version": plan.version, "fingerprint": plan.fingerprint,
        "observed": observed, "correction": any(row["resolution"] == "correct" for row in plan.rows),
        "blocked": plan.blocked,
    }
    token = signing.dumps(proof, key=settings.SESSION_BOOT_ID, salt=_SALT)
    # 预检只读取授权账期，以便检查候选行的订单、汇率及结算引用。
    context = _current(shop, plan.version).filter(batch__period=payload["period"], linked__isnull=True)
    rows = [{"kind": entry.batch.kind, "values": entry.values, "source": entry.batch.source,
             "record_id": entry.record_id, "status": entry.status} for entry in context]
    rows.extend(dict(r, kind=payload["kind"], source=payload["source"], record_id=r["values"].get("record_id"))
                for r in plan.rows)
    return {"token": token, "version": plan.version, "rows": plan.rows, "issues": check(rows, period=payload["period"]),
            "counts": plan.counts, "blocked": plan.blocked}


def _proof(token):
    if not isinstance(token, str) or not token.isascii() or not token:
        raise _stale()
    try:
        return signing.loads(token, key=settings.SESSION_BOOT_ID, salt=_SALT, fallback_keys=[])
    except signing.BadSignature:
        raise _stale() from None


def _entry(batch, row, target, reason, mapping):
    previous = manual = linked = None
    if row["resolution"] == "correct":
        previous = target
        manual, linked = previous.manual_id, previous.linked_id
    elif isinstance(target, Record):
        manual = target.pk
    elif isinstance(target, Entry):
        linked = target.pk
    raw = {key: value for key, value in row["raw"].items() if mapping.get(key, key) in FIELDS[batch.kind]}
    return Entry(
        batch=batch, line=row["line"], record_id=row["values"]["record_id"], raw=raw, values=row["values"],
        status="linked" if linked else ("incomplete" if row["missing"] else "new"),
        reason=reason if previous else "", previous=previous, manual_id=manual, linked_id=linked,
    )


@_service
@transaction.atomic
def commit(request, payload: dict) -> tuple[dict, int]:
    shop = _access(request, payload.get("shop"), lock=True)
    proof = _proof(payload.get("token"))
    plan = _prepare(request, shop, payload)
    if proof["binding"] != plan.binding:
        raise _stale()
    if proof["blocked"] or plan.blocked:
        raise ImportFailure("import_blocked", "请先处理阻断项和未解决的冲突。", 400)
    changes = [row for row in plan.rows if row["status"] != "duplicate"]
    if plan.version != proof["version"]:
        # 原件和改名副本并发，只有整批已存在才能只读重放。更正绝不走此路径。
        if changes or proof["correction"]:
            raise _stale()
    elif proof["fingerprint"] != plan.fingerprint:
        raise _stale()
    if not changes:
        latest = max((plan.known[payload["source"], row["values"]["record_id"]].batch
                      for row in plan.rows), key=lambda batch: batch.version)
        return {"batch_id": latest.pk, "version": plan.version, "count": 0, "duplicates": len(plan.rows)}, 200

    links = payload.get("links", [])
    needed = {row["line"] for row in changes if row["resolution"] == "link"}
    if (not isinstance(links, list) or any(type(line) is not int for line in links)
            or len(links) != len(needed) or set(links) != needed):
        raise ImportFailure("link_required", "请逐行核对并确认匹配的明细。", 400)
    reason = payload.get("reason", "")
    if not isinstance(reason, str) or "\x00" in reason or (proof["correction"] and not reason.strip()):
        raise ImportFailure("reason_required", "更正须填写有效原因。", 400)
    reason.encode()
    scope = request.platform_scope
    batch = Batch.objects.create(
        shop=shop, source=payload["source"], kind=payload["kind"], period=payload["period"],
        version=plan.version + 1, file_id=plan.file_id, template_version=_TEMPLATE,
        site=shop.site, timezone=shop.timezone, observed_at=datetime.fromisoformat(proof["observed"]),
        actor=scope.identity.actor, count=len(changes),
    )
    Entry.objects.bulk_create([
        _entry(batch, row, plan.targets.get(row["line"]), reason.strip(), payload.get("mapping", {}))
        for row in changes
    ])
    ImportEvent.objects.create(
        batch=batch, member=scope.membership, actor=batch.actor, version=batch.version, success=True,
        action="correct" if proof["correction"] else "import", reason="已确认更正" if proof["correction"] else "已确认导入",
    )
    return {"batch_id": batch.pk, "version": batch.version, "count": batch.count,
            "duplicates": plan.counts["duplicate"]}, 201


def _batch(batch):
    return {"id": batch.pk, "source": batch.source, "kind": batch.kind, "period": batch.period,
            "version": batch.version, "file_id": batch.file_id, "actor": batch.actor,
            "time": batch.time.isoformat(), "count": batch.count}


def _item(entry):
    batch = entry.batch
    approved = getattr(entry, "approved_conflict", None)
    return {
        "id": entry.pk, "batch_id": batch.pk, "version": batch.version, "source": batch.source,
        "kind": batch.kind, "period": batch.period, "record_id": entry.record_id, "line": entry.line,
        "file_id": batch.file_id, "template_version": batch.template_version,
        "observed_at": batch.observed_at.isoformat(), "actor": batch.actor, "time": batch.time.isoformat(),
        "status": entry.status, "values": entry.values, "raw": entry.raw, "reason": entry.reason,
        "previous_id": entry.previous_id, "manual_id": entry.manual_id, "linked_id": entry.linked_id,
        "candidate_source": approved.source if approved else None,
        "candidate_record_id": approved.values["record_id"] if approved else None,
        "decided_by": approved.decided_by if approved else None,
        "decided_at": approved.decided_at.isoformat() if approved else None,
    }


@_service
def history(request, filters: dict[str, str]) -> dict:
    for value in filters.values():
        if not isinstance(value, str) or "\x00" in value:
            raise _invalid()
        value.encode()
    shop = _access(request, filters.get("shop"), browse=True)
    latest = _version(shop)
    for key in ("version", "batch_id"):
        if key in filters and not re.fullmatch("[0-9]{1,19}", filters[key]):
            raise _invalid()
    version = int(filters.get("version", latest))
    if version > latest or ("kind" in filters and filters["kind"] not in FIELDS):
        raise _invalid()
    if "date" in filters and date.fromisoformat(filters["date"]).isoformat() != filters["date"]:
        raise _invalid()
    if "period" in filters:
        date.fromisoformat(filters["period"] + "-01")
    if "status" in filters and filters["status"] not in {"new", "incomplete", "linked"}:
        raise _invalid()
    batches = Batch.objects.filter(shop=shop, version__lte=version).order_by("-version")
    if "batch_id" in filters:
        batches = batches.filter(pk=int(filters["batch_id"]))
        if not batches.exists():
            raise _denied()
        entries = Entry.objects.select_related("batch")
    else:
        entries = _current(shop, version)
        if filters.get("status") != "linked":
            entries = entries.filter(linked__isnull=True)
    if "source" in filters:
        source = filters["source"]
        adopted = Entry.objects.filter(approved_conflict__source=source, batch__shop=shop)
        batches = batches.filter(Q(source=source) | Q(pk__in=adopted.values("batch_id")))
    for key in ("kind", "period"):
        if key in filters:
            batches = batches.filter(**{key: filters[key]})
    entries = entries.filter(batch__in=batches).select_related("approved_conflict").order_by("batch__version", "line")
    if "status" in filters:
        entries = entries.filter(status=filters["status"])
    items = []
    for entry in entries:
        values = entry.values
        if any(k in filters and values.get(k) != filters[k] for k in ("sku", "order_no")):
            continue
        if "date" in filters and filters["date"] != (values.get("transaction_date") or values.get("rate_date")):
            continue
        items.append(_item(entry))
    return {"version": version, "items": items, "batches": [_batch(batch) for batch in batches]}
