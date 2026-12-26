"""ACC-599 已授权的运维汇总。60 秒仅为观测阈值，沿用同步每页租约时长。"""
from collections import defaultdict
from math import isfinite
from statistics import fmean

from django.utils import timezone

from accounts.http import error_response, json_response
from finance.precision import display_percent, ratio_percent
from syncjobs import engine
from syncjobs.models import JobEvent

from . import budget, deepseek, operations


_TIMEOUT_MS = 60_000


def _metrics(label, alerts, total, failed, timeouts, durations):
    if failed:
        alerts.append(f"{label}有失败记录，请核对对应明细。")
    if timeouts:
        alerts.append(f"{label}耗时达到 60 秒观测阈值，已标记超时。")
    return {"total": total, "failed": failed, "timeouts": timeouts,
            "average_ms": round(fmean(durations), 2) if durations else None}


def _interfaces(request, alerts):
    from decimal import Decimal

    traces, logs = operations.traces_for(request, None, alerts)
    elapsed = [sum(step["duration_ms"] for step in item["steps"]) for item in traces]
    total, failed = len(traces), sum(log["code"] != "ok" for log in logs)
    if not all(map(isfinite, elapsed)):
        alerts.append("复算接口耗时异常，无法统计。")
        elapsed = []
    summary = _metrics("复算接口", alerts, total, failed, sum(ms >= _TIMEOUT_MS for ms in elapsed), elapsed)
    rate = ratio_percent(Decimal(total - failed), Decimal(total))
    summary["success_rate"] = display_percent(rate) if rate is not None else None
    return summary


def _tasks(request, alerts):
    selected = request.session.get("workbench_shop")
    jobs = [job for job in engine.overview(request)["jobs"]
            if selected is None or job["shop"] == selected]
    failed = sum(job["state"] in ("failed", "incomplete") for job in jobs)
    events = JobEvent.objects.filter(job_id__in=[job["id"] for job in jobs]).order_by("pk")
    # 一项任务可领多页。排队和暂停时间不计入耗时，再领取时旧租约已失效。
    started, overdue = {}, set()
    durations = defaultdict(float)
    for pk, action, stamp in events.values_list("job_id", "action", "time"):
        if pk in started:
            elapsed = (stamp - started.pop(pk)).total_seconds() * 1000
            if elapsed >= _TIMEOUT_MS:
                overdue.add(pk)
            if action == "page" and elapsed >= 0:
                durations[pk] += elapsed
        if action == "claim":
            started[pk] = stamp
    now = timezone.now()
    overdue.update(pk for pk, stamp in started.items() if (now-stamp).total_seconds() * 1000 >= _TIMEOUT_MS)
    return _metrics("同步任务", alerts, len(jobs), failed, len(overdue), durations.values())


@operations.admin_only
def summary(request):
    if request.GET or request.body:
        return error_response("invalid_summary", "运维汇总不接受参数。", 400)
    alerts = []
    try:
        tasks = _tasks(request, alerts)
    except engine.JobError:
        return operations.denied()
    interfaces = _interfaces(request, alerts)
    operations.metrics(alerts)
    model = budget.summary(request.platform_scope.workspace.pk, alerts)
    connection = deepseek.status()
    if connection is not None:
        model["deepseek"] = connection
    return json_response({"interfaces": interfaces, "tasks": tasks, "model": model, "alerts": alerts})
