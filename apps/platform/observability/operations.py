"""工作区与店铺内的脱敏运维投影。资源统计只使用本机只读接口。"""
from __future__ import annotations

import math
import os
import re
import shutil
import time
from datetime import datetime
from functools import wraps
from pathlib import Path

from django.conf import settings
from django.db import DatabaseError, connection
from django.views.decorators.http import require_GET

from accounts.http import error_response, json_response, protected
from accounts.models import DEMO_ROLE, DEMO_USERNAME, WorkspaceMembership
from accounts.services import actions_for
from config.views import spa_index
from workbench.services import authorized_shops
from workspaces.models import Workspace

TRACE_ID = re.compile("[0-9a-f]{32}")
STEPS = ("authorize", "validate", "calculate", "present", "persist", "audit")
OPERATIONS = ("preview", "save", "revise")
CODES = ("ok", "missing_rate", "failed")


def _source():
    from observability import tracing
    return tracing


def denied():
    return error_response("operations_denied", "当前身份无权访问该运维资源。", 403)


def admin_only(view):
    return require_GET(admin_access(view))


def admin_access(view):
    @protected
    @wraps(view)
    def authorized(request, *args, **kwargs):
        scope = request.platform_scope
        action = "trace" if "resource" in kwargs else "operations"
        if (scope.identity.workspace["code"] != scope.workspace.code
                or action not in actions_for(scope.membership.roles)):
            return denied()
        return view(request, *args, **kwargs)

    @wraps(view)
    def wrapper(request, *args, **kwargs):
        try:
            if not request.user.is_authenticated:
                return denied()
            response = authorized(request, *args, **kwargs)
            response["Cache-Control"] = "no-store"
            return response
        except DatabaseError:
            return error_response("operations_unavailable", "数据库不可用，无法核验运维权限。", 503)
    return wrapper


def _memory() -> str:
    if os.name == "nt":
        import ctypes

        class MemoryStatus(ctypes.Structure):
            _fields_ = [("length", ctypes.c_uint32), ("load", ctypes.c_uint32),
                        ("total", ctypes.c_uint64), ("available", ctypes.c_uint64),
                        ("other", ctypes.c_uint64 * 5)]

        status = MemoryStatus()
        status.length = ctypes.sizeof(status)
        if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
            raise OSError
        return f"系统可用 {status.available / 2**30:.1f} / {status.total / 2**30:.1f} GiB"
    for line in Path("/proc/self/status").read_text(encoding="ascii").splitlines():
        if line.startswith("VmRSS:"):
            return f"进程驻留 {int(line.split()[1]) / 1024:.1f} MiB"
    raise OSError


def _database() -> str:
    with connection.cursor() as cursor:
        cursor.execute("SELECT 1")
        if cursor.fetchone() != (1,):
            raise DatabaseError
    return f"{connection.vendor} 已连接"


def metrics(alerts: list[str]) -> dict:
    readings = {}
    for name, label, read in (
        ("cpu", "CPU", lambda: f"进程累计 {time.process_time():.2f} 秒"),
        ("memory", "内存", _memory),
        ("disk", "磁盘", lambda: f"应用卷可用 {shutil.disk_usage(settings.BASE_DIR).free / 2**30:.1f} GiB"),
        ("database", "数据库", _database),
    ):
        try:
            readings[name] = read()
        except (OSError, ValueError, DatabaseError):
            alerts.append(f"{label}状态读取失败")
            readings[name] = "暂不可用"
    return readings


def _visible(request, rows):
    scope = request.platform_scope
    shops = authorized_shops(scope)
    selected = request.session.get("workbench_shop")
    if selected is not None:
        shops = shops.filter(code=selected)
    allowed = set(shops.values_list("pk", flat=True))
    # 初始管理员无业务店铺授权。仅可追溯自己切换内置演示身份后执行的操作。
    demo = set()
    if scope.workspace.kind == Workspace.Kind.DEMO:
        members = WorkspaceMembership.objects.filter(
            workspace=scope.workspace, role=DEMO_ROLE, is_active=True,
            account__workspace=scope.workspace, account__user__username=DEMO_USERNAME,
            account__user__is_active=True, account__is_active=True,
            shops__workspace=scope.workspace,
        )
        if selected is not None:
            members = members.filter(shops__code=selected)
        demo = set(members.values_list("pk", "shops__pk"))
    for row in rows:
        if (not isinstance(row, dict) or row.get("workspace_id") != scope.workspace.pk
                or not all(type(row.get(k)) is int for k in ("workspace_id", "shop_id", "member_id", "actor_id"))):
            continue
        if row["shop_id"] in allowed or (
            row["actor_id"] == request.user.pk and (row["member_id"], row["shop_id"]) in demo
        ):
            yield row


def _projection(row: dict) -> tuple[dict, dict]:
    if (not TRACE_ID.fullmatch(row["trace_id"]) or row["operation"] not in OPERATIONS
            or row["code"] not in CODES or not re.fullmatch("[0-9]{0,20}", row["record_id"])
            or type(row["exported"]) is not bool):
        raise ValueError
    datetime.fromisoformat(row["time"])
    steps = []
    for step in row["steps"]:
        duration = step["duration_ms"]
        if (step["name"] not in STEPS or type(step["failed"]) is not bool
                or type(duration) not in (int, float) or not math.isfinite(duration) or duration < 0):
            raise ValueError
        steps.append({"name": step["name"], "duration_ms": duration, "failed": step["failed"]})
    names = [step["name"] for step in steps]
    if (not names or names != list(STEPS[:len(names)]) or row["slowest"] not in names
            or row["failed_at"] not in ["", *names]):
        raise ValueError
    trace = {key: row[key] for key in (
        "trace_id", "time", "operation", "record_id", "slowest", "failed_at", "exported"
    )}
    trace["steps"] = steps
    log = {key: row[key] for key in ("trace_id", "time", "code")}
    return trace, log


def traces_for(request, trace_id: str | None, alerts: list[str]) -> tuple[list, list]:
    traces, logs = [], []
    try:
        rows = _source().read_recent()
    except (OSError, ValueError):
        alerts.append("本地日志读取失败。")
        return traces, logs
    for row in _visible(request, rows):
        if trace_id and row.get("trace_id") != trace_id:
            continue
        try:
            trace, log = _projection(row)
        except (TypeError, KeyError, ValueError, OverflowError):
            message = "部分链路字段或步骤不完整，已跳过。"
            if message not in alerts:
                alerts.append(message)
            continue
        traces.append(trace)
        logs.append(log)
        if trace_id or len(traces) == 50:
            break
    return traces, logs


@admin_only
def page(request):
    return spa_index(request)


@admin_only
def overview(request):
    trace_id = request.GET.get("trace_id")
    if request.GET and (set(request.GET) != {"trace_id"} or len(request.GET.getlist("trace_id")) != 1
                        or not TRACE_ID.fullmatch(trace_id)):
        return error_response("invalid_trace", "请提供单个有效链路编号。", 400)
    alerts = []
    traces, logs = traces_for(request, trace_id, alerts)
    if trace_id and not traces:
        return denied()
    try:
        alerts.extend(_source().status())
    except (OSError, ValueError):
        alerts.append("追踪状态读取失败。")
    readings = metrics(alerts)
    return json_response({
        "metrics": readings, "degraded": bool(alerts), "alerts": alerts, "traces": traces, "logs": logs,
    })
