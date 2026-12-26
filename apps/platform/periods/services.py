"""锁定同店批次边界后取数。来源、规则及结果随快照保留，重跑不追读最新值。"""
from datetime import date, datetime, timezone as tz
import re

from django.db import transaction
from django.utils import timezone

from imports import ledger
from imports.models import Batch
from imports.quality.checks import check

from .models import Snapshot

RULE_VERSION = "V1.3/FR-097/1"
_CUTOFF = re.compile(
    r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}(:[0-9]{2}(\.[0-9]{1,6})?)?"
    r"(Z|[+-][0-9]{2}:[0-5][0-9])"
)


def _period(data):
    period = data.get("period")
    if not isinstance(period, str) or date.fromisoformat(period + "-01").isoformat() != period + "-01":
        raise ValueError
    return period


def summary(snapshot):
    return {
        "id": snapshot.pk, "shop": snapshot.shop.code, "site": snapshot.site,
        "period": snapshot.period, "timezone": snapshot.timezone, "currency": snapshot.currency,
        "version": snapshot.version, "cutoff": snapshot.cutoff.isoformat(),
        "rule_version": snapshot.rule_version, "actor": snapshot.actor, "time": snapshot.time.isoformat(),
    }


def payload(snapshot):
    return {
        **summary(snapshot), "rows": snapshot.rows, "issues": snapshot.issues,
        "profit": snapshot.profit, "settlement": snapshot.settlement,
    }


def listing(request, data):
    shop = ledger._access(request, data["shop"], browse=True)
    period = _period(data)
    # 数据集版本属于店铺。更正行可能移出当前账期，仍须允许选择该次更正后的视图。
    batches = Batch.objects.filter(shop=shop)
    first = batches.filter(period=period).order_by("version").values_list("version", flat=True).first()
    versions = (list(batches.filter(version__gte=first).order_by("-version").values("version", "time"))
                if first else [])
    history = Snapshot.objects.filter(shop=shop, period=period).select_related("shop").defer(
        "rows", "issues", "profit", "settlement",
    ).order_by("-id")
    return {
        "shop": shop.code, "site": shop.site, "currency": shop.currency, "timezone": shop.timezone,
        "period": period, "version": versions[0]["version"] if versions else 0,
        "cutoff": timezone.now().isoformat(),
        "versions": [{"version": r["version"], "time": r["time"].isoformat()} for r in versions],
        "snapshots": [summary(s) for s in history],
    }


def authorized_snapshot(request, shop_code, pk, *, writing=False):
    shop = ledger._access(request, shop_code, lock=writing, browse=not writing)
    if type(pk) is not int or not 0 < pk < 2**63:
        raise ValueError
    query = Snapshot.objects.filter(shop=shop, pk=pk)
    if writing:
        query = query.select_for_update()
    item = query.first()
    if not item:
        raise ledger._denied()
    return item


@transaction.atomic
def run(request, data):
    from . import profit, settlement

    shop = ledger._access(request, data["shop"], lock=True)
    period = _period(data)
    version = data["version"]
    if (type(version) is not int or not 0 < version < 2**31 or not isinstance(data["cutoff"], str)
            or not _CUTOFF.fullmatch(data["cutoff"])
            or data["timezone"] != shop.timezone or data["currency"] != shop.currency):
        raise ValueError
    cutoff = datetime.fromisoformat(data["cutoff"])
    if timezone.is_naive(cutoff) or cutoff > timezone.now():
        raise ValueError
    cutoff = cutoff.astimezone(tz.utc)
    batches = Batch.objects.filter(shop=shop, version__lte=version)
    if not batches.filter(version=version).exists() or batches.filter(time__gt=cutoff).exists():
        raise ledger.ImportFailure("period_stale", "版本尚未导入或晚于所选截点，请刷新范围。", 409)
    identity = dict(shop=shop, period=period, version=version, cutoff=cutoff, currency=shop.currency,
                    timezone=shop.timezone, site=shop.site, rule_version=RULE_VERSION)
    previous = Snapshot.objects.filter(**identity).first()
    if previous:
        return payload(previous), 200
    scope = request.platform_scope
    snapshot = Snapshot.objects.create(**identity, actor=scope.identity.actor, member=scope.membership)
    entries = ledger._current(shop, version).filter(batch__period=period, linked__isnull=True).select_related(
        "approved_conflict",
    ).order_by("batch__version", "line")
    rows = [ledger._item(entry) for entry in entries]
    if not rows:
        raise ledger.ImportFailure("period_empty", "该账期没有可用明细。", 409)
    snapshot.rows = rows
    snapshot.issues = check(rows, period=period)
    snapshot.profit = profit.calculate(rows, period=period, currency=shop.currency)
    snapshot.settlement = settlement.calculate(rows, period=period, currency=shop.currency)
    snapshot.save(update_fields=["rows", "issues", "profit", "settlement"])
    return payload(snapshot), 201
