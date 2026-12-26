"""M2 同源入口。每次写入均在事务中复核成员、岗位、版本及操作键。"""
from functools import wraps
from hashlib import sha256
import json
import re

from django.core.exceptions import RequestDataTooBig
from django.db import DatabaseError, connection, transaction
from django.db.models import F
from django.http import HttpResponse
from django.utils import timezone
from django.views.decorators.http import require_GET, require_http_methods

from accounts import services
from accounts.http import error_response, json_response, protected
from accounts.models import WorkspaceMembership
from workbench.services import ScopeDenied, require_shop
from workspaces.models import Shop, Workspace
from workspaces.services import WorkspaceNotConfigured
from . import PublicInputError, access
from .models import Assignment, Operation


def _unique(items):
    obj = dict(items)
    if len(obj) != len(items):
        raise ValueError
    return obj


def _invalid(_):
    raise ValueError


def _data(request):
    if request.method == "GET":
        if request.body or any(len(v) != 1 for _, v in request.GET.lists()):
            raise ValueError
        return request.GET.dict()
    if request.GET or request.content_type != "application/json":
        raise ValueError
    data = json.loads(request.body.decode(), object_pairs_hook=_unique, parse_constant=_invalid)
    if not isinstance(data, dict):
        raise ValueError
    raw = json.dumps(data, allow_nan=False, ensure_ascii=False).encode()
    if b"\\u0000" in raw:
        raise ValueError
    return data


def _lock(request):
    scope = request.platform_scope
    # 先按固定顺序锁定本工作区成员，审批链上的历史签认人也须保持有效。
    rows = WorkspaceMembership.objects.filter(workspace=scope.workspace)
    if connection.vendor == "sqlite":
        rows.filter(pk=scope.membership.pk).update(revision=F("revision"))
    list(rows.select_for_update().order_by("pk").values_list("pk", flat=True))
    request.platform_scope = services.session_scope(request, [scope.workspace.code])


def endpoint(view):
    @protected
    @wraps(view)
    def guarded(request, **kwargs):
        try:
            data = _data(request)
            with transaction.atomic():
                if request.method == "POST":
                    _lock(request)
                return view(request, data, **kwargs)
        except (ScopeDenied, PermissionError, services.AccountNotProvisioned, services.WorkspaceScopeDenied,
                WorkspaceNotConfigured):
            return error_response("domain_denied", "当前身份、店铺或业务岗位无权执行此操作。", 403)
        except access.Conflict:
            return error_response("revision_conflict", "版本或操作内容已变更，请刷新后再核对。", 409)
        except PublicInputError as exc:
            return error_response("invalid_operation", str(exc), 400)
        except (ValueError, KeyError, TypeError, IndexError, ArithmeticError, RecursionError, RequestDataTooBig):
            return error_response("invalid_operation", "请核对输入、前序状态、数值与凭证。", 400)
        except DatabaseError:
            return error_response("domain_unavailable", "数据暂不可用，操作未确认。请刷新核对。", 503)
    return guarded


@require_http_methods(["GET", "POST"])
@endpoint
def duties(request, data):
    if request.method == "POST":
        access.assign(request.platform_scope, data)
    elif data:
        raise ValueError
    return json_response(access.options(request.platform_scope))


def _supports_research(shop):
    return shop.site == "US" and shop.currency == "USD"


def _urgent(**scope):
    from care.models import CareBook
    states = CareBook.objects.filter(**scope).values_list("state", flat=True)
    return sum(1 for state in states for t in state.get("tickets", [])
               if t.get("urgent") and t.get("safety_status") == "pending")


@require_GET
@endpoint
def links(request, data):
    if set(data) != {"shop"}:
        raise ValueError
    scope = request.platform_scope
    shop = require_shop(request, data["shop"])
    row = Assignment.objects.filter(shop=shop, member=scope.membership).order_by("-revision").first()
    roles = set(access.active(scope, shop, row))
    options = {}
    if roles.intersection(access.SUPPLY):
        options["supply"] = "供应链"
    if _supports_research(shop) and roles.intersection(access.MARKET):
        options["market"] = "选品评审"
    if roles.intersection(access.CAMPAIGNS):
        options["campaigns"] = "广告经营"
    if roles.intersection(access.CARE):
        options["care"] = "模拟客服"
    return json_response({"links": options, "urgent": _urgent(shop=shop) if "safety" in roles else 0})


@require_GET
@endpoint
def notices(request, data):
    from accounts.grants import is_manager
    from market.models import ResearchBook

    if data:
        raise ValueError
    scope = request.platform_scope
    if not is_manager(scope):
        raise PermissionError
    states = ResearchBook.objects.filter(shop__workspace=scope.workspace).values_list("state", flat=True)
    return json_response({"sources": sum(len(state.get("alerts", [])) for state in states),
                          "urgent": _urgent(shop__workspace=scope.workspace)})


def _domain(domain):
    if domain == "supply":
        from sourcing.models import SupplyBook
        from sourcing import planning, purchasing
        return SupplyBook, access.SUPPLY, (planning, purchasing)
    if domain == "market":
        from market.models import ResearchBook
        from market import research
        return ResearchBook, access.MARKET, (research,)
    if domain == "campaigns":
        from campaigns.models import CampaignBook
        from campaigns import analysis
        return CampaignBook, access.CAMPAIGNS, (analysis,)
    if domain == "care":
        from care.models import CareBook
        from care import privacy, replies, tickets
        return CareBook, access.CARE, (replies, tickets, privacy)
    raise PermissionError


def _context(request, domain, code):
    scope = request.platform_scope
    shop = require_shop(request, code)
    if request.method == "POST":
        shop = Shop.objects.select_for_update().get(pk=shop.pk)
    model, allowed, modules = _domain(domain)
    assignment = Assignment.objects.filter(shop=shop, member=scope.membership).order_by("-revision").first()
    granted = access.active(scope, shop, assignment)
    roles = [r for r in granted if r in allowed]
    if not roles or (domain == "market" and not _supports_research(shop)):
        raise PermissionError
    ctx = dict(shop=shop.code, demo=scope.workspace.kind == Workspace.Kind.DEMO,
               actor=scope.identity.actor, username=scope.identity.username, roles=roles,
               warehouses=assignment.warehouses, time=timezone.now().isoformat(),
               site=shop.site, currency=shop.currency, timezone=shop.timezone)
    if domain == "campaigns":
        from .references import campaign_links
        ctx["links"] = campaign_links(request, shop, granted)
    if domain == "care":
        from imports.samples import sample_file
        ctx["orders"] = [dict(order=row["order_no"], sku=row["sku"], source="合成样例 A")
                         for row in json.loads(sample_file("orders", "json")) if row["shop"] == shop.code]
    book = model.objects.filter(shop=shop).first() or model(shop=shop)
    return book, modules, ctx


def _apply(request, domain, data, book, modules, ctx, events):
    action, body, key = data["action"], data["data"], data["key"]
    if (not isinstance(action, str) or not isinstance(body, dict) or type(data["revision"]) is not int
            or not isinstance(key, str) or not re.fullmatch("[a-zA-Z0-9._-]{1,80}", key)):
        raise ValueError
    module = next((m for m in modules if action in m.ACTIONS), None)
    if not module or not set(module.ACTIONS[action]).intersection(ctx["roles"]):
        raise PermissionError
    if {"actor", "username", "roles", "role", "authorized", "workspace", "demo", "links"}.intersection(body):
        raise ValueError
    digest = sha256(json.dumps([action, body], sort_keys=True).encode()).hexdigest()
    member = request.platform_scope.membership
    prior = events.filter(key=key).first()
    if prior:
        if prior.digest != digest or prior.member_id != member.pk or prior.actor != ctx["actor"]:
            raise access.Conflict
        return
    if data["revision"] != book.revision:
        raise access.Conflict
    context = dict(ctx, authorized=access.roster(request.platform_scope, book.shop))
    result = module.apply(book.state, action, body, context)
    book.revision += 1
    book.save()
    Operation.objects.create(shop=book.shop, domain=domain, revision=book.revision, member=member,
                             actor=ctx["actor"], username=ctx["username"], key=key, action=action, digest=digest)
    if domain == "care" and action == "inspect_care":
        return result


@require_http_methods(["GET", "POST"])
@endpoint
def business(request, data, domain):
    if set(data) != ({"shop"} if request.method == "GET" else {"shop", "revision", "action", "data", "key"}):
        raise ValueError
    book, modules, ctx = _context(request, domain, data["shop"])
    events = Operation.objects.filter(shop=book.shop, domain=domain)
    private = None
    if request.method == "POST":
        private = _apply(request, domain, data, book, modules, ctx, events)
    history = events.filter(revision__lte=book.revision).order_by("-revision").values(
        "actor", "username", "action", "time", "revision")
    sample = {}
    if ctx["demo"]:
        for module in modules:
            sample.update(module.sample())
    state = book.state
    if domain == "care":
        state = {}
        for module in modules:
            state.update(module.visible(book.state, ctx))
        if private is not None:
            ctx["private"] = private
    return json_response(dict(ctx, revision=book.revision, state=state, sample=sample, events=list(history)))


@require_GET
@endpoint
def download(request, data, domain):
    if domain == "care":
        raise PermissionError
    if set(data) != {"shop"} or domain != "supply":
        raise ValueError
    book, _, ctx = _context(request, domain, data["shop"])
    if not set(ctx["roles"]).intersection({"planner", "buyer"}):
        raise PermissionError
    result = dict(shop=ctx["shop"], source="演示" if ctx["demo"] else "本地台账",
                  revision=book.revision, purchases=book.state.get("purchases", []))
    response = HttpResponse(json.dumps(result, ensure_ascii=False, indent=2), content_type="application/json")
    response["Content-Disposition"] = 'attachment; filename="purchases.json"'
    response["Cache-Control"] = "private, no-store"
    return response
