"""只投影当前账号可见、同店同站且有可核验口径的快照。"""
from imports import ledger
from periods.models import Snapshot
from sourcing.models import SupplyBook
from . import access


def campaign_links(request, shop, roles):
    result = {"inventory": [], "profits": []}
    if set(roles).intersection(access.SUPPLY):
        book = SupplyBook.objects.filter(shop=shop).first()
        for plan in book.state.get("plans", []) if book else []:
            if plan.get("shop") == shop.code and plan.get("status") not in ("paused", "stopped"):
                result["inventory"].append(dict(plan_id=plan["id"], sku=plan["sku"], as_of=plan["as_of"],
                                                available=plan["stock"]["FBA"]["available"], source=plan["source"]))
    try:
        ledger._access(request, shop.code, browse=True)
    except ledger.ImportFailure:
        return result
    snapshots = Snapshot.objects.filter(shop=shop, currency=shop.currency, site=shop.site, timezone=shop.timezone)
    for snapshot in snapshots.only("profit", "period", "cutoff", "currency").order_by("-pk"):
        for row in snapshot.profit.get("skus", []):
            if not row["partial"] and row["currency"] == snapshot.currency and row["computed"]:
                result["profits"].append(dict(snapshot_id=snapshot.pk, sku=row["sku"], period=snapshot.period,
                                              currency=row["currency"], net_sales=row["net_sales"],
                                              contribution_profit=row["contribution_profit"],
                                              cutoff=snapshot.cutoff.isoformat()))
    return result
