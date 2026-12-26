"""独立于业务事务和审计的本机复算日志。只保存步骤、状态和服务端范围键。"""
from __future__ import annotations

from contextlib import closing, contextmanager
from datetime import datetime, timezone
import json
import math
import os
from pathlib import Path
import re
import secrets
import sqlite3
import time

from accounts.models import WorkspaceMembership
from accounts.services import actions_for
from observability import exporter
from workbench.models import Notification
from workbench.services import publish_notification

_STEPS = ("authorize", "validate", "calculate", "present", "persist", "audit")
_SCOPE = {"workspace_id", "shop_id", "actor_id", "member_id"}
_FIELDS = _SCOPE | {"trace_id", "time", "operation", "record_id", "steps", "slowest",
                    "failed_at", "code", "exported"}


def _path() -> Path:
    directory = Path(os.environ.get("PLATFORM_TRACE_DIR", ""))
    path = directory / "traces.sqlite3"
    if not directory.is_absolute() or not directory.is_dir() or path.is_symlink():
        raise OSError
    return path


def _valid(row: dict) -> bool:
    # 不信任卷上的文本。结构或步骤异常时拒绝返回，避免把任意内容展示为诊断信息。
    if (set(row) != _FIELDS or row["operation"] not in ("preview", "save", "revise")
            or not re.fullmatch("[0-9a-f]{32}", row["trace_id"])
            or not re.fullmatch(r"(?:[1-9][0-9]{0,18})?", row["record_id"])
            or row["code"] not in ("ok", "missing_rate", "failed")
            or type(row["exported"]) is not bool
            or any(type(row[k]) is not int or row[k] <= 0 for k in _SCOPE)
            or datetime.fromisoformat(row["time"]).isoformat() != row["time"]):
        return False
    steps = row["steps"]
    names = tuple(s["name"] for s in steps)
    preview = row["operation"] == "preview"
    if not (2 <= len(steps) <= (4 if preview else 6) and names == _STEPS[:len(steps)]):
        return False
    if not all(set(s) == {"name", "duration_ms", "failed"} and type(s["failed"]) is bool
               and type(s["duration_ms"]) in (float, int) and math.isfinite(s["duration_ms"])
               and s["duration_ms"] >= 0 for s in steps):
        return False
    # 正常预览必须走到 present，幂等重读走到 persist，只有异常才允许提前终止。
    if row["record_id"] and (preview or len(steps) < 5):
        return False
    if not row["record_id"] and not (preview and len(steps) == 4) and not steps[-1]["failed"]:
        return False
    failure = next((s["name"] for s in reversed(steps) if s["failed"]), "")
    return (row["slowest"] == max(steps, key=lambda s: s["duration_ms"])["name"]
            and row["failed_at"] == failure and (row["code"] == "ok") == (failure == ""))


def _append(row: dict) -> str:
    """按本工作区上次成功导出分隔故障，同一故障只产生一次本地提醒。"""
    with closing(sqlite3.connect(_path(), timeout=0.4)) as db, db:
        db.execute("CREATE TABLE IF NOT EXISTS logs (workspace INTEGER, exported INTEGER, entry TEXT)")
        db.execute("INSERT INTO logs VALUES (?, ?, ?)",
                   (row["workspace_id"], row["exported"], json.dumps(row)))
        if not row["exported"]:
            last = db.execute("SELECT rowid FROM logs WHERE workspace=? AND exported=1 "
                              "ORDER BY rowid DESC LIMIT 1", (row["workspace_id"],)).fetchone()
            return str(last[0]) if last else "initial"
    return ""


def _read() -> list[dict]:
    path = _path()
    if not path.exists():
        return []
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=0.4)) as db:
        rows = [json.loads(text) for text, in db.execute("SELECT entry FROM logs ORDER BY rowid DESC")]
    if not all(_valid(row) for row in rows):
        raise ValueError
    return rows


def read_recent() -> list[dict]:
    """仅供受保护的运维服务按当前授权范围过滤，过滤前不截断、不计数。"""
    try:
        return _read()
    except Exception:
        return []


def status() -> list[str]:
    enabled = os.environ.get("PLATFORM_TRACE_ENABLED") == "1"
    problems = exporter.warnings() if enabled else ["追踪已关闭，监控降级。"]
    try:
        rows = _read()
    except Exception:
        problems.append("本地脱敏日志不可读或步骤不完整，请检查日志卷。")
    else:
        if enabled and rows and not rows[0]["exported"]:
            problems.append("最近一次追踪未成功导出，请核对采集服务。")
    return problems


def _alert(workspace_id: int, episode: str) -> None:
    members = WorkspaceMembership.objects.filter(
        workspace_id=workspace_id, workspace__is_active=True, is_active=True,
        account__is_active=True, account__user__is_active=True,
    )
    for member in members:
        if "trace" in actions_for(member.roles):
            publish_notification(member=member, kind=Notification.Kind.TRACE_DEGRADED,
                                 event_key=f"trace:degraded:{episode}")


class Calculation:
    """每次请求独立计时。授权前不绑定身份，授权失败不产生任何追踪。"""

    def __init__(self, operation: str):
        self.operation = operation
        self.scope: dict[str, int] = {}
        self.record_id = ""
        self.steps: list[exporter.Step] = []
        self.code = "ok"
        self._offset = time.time_ns() - time.perf_counter_ns()

    @contextmanager
    def step(self, name: str):
        step = exporter.Step(name, self._offset + time.perf_counter_ns())
        self.steps.append(step)
        try:
            yield step
        except Exception:
            step.failed = True
            raise
        finally:
            step.end = self._offset + time.perf_counter_ns()

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        if not self.scope or "PLATFORM_TRACE_ENABLED" not in os.environ:
            return
        if exc_type is not None:
            self.code = "failed"
            self.record_id = ""
            self.steps[-1].failed = True
        try:
            self._finish()
        except Exception:
            # 追踪和本地通知不得改写事务结果，也不向调用方暴露底层异常。
            pass

    def _finish(self) -> None:
        trace_id = secrets.token_hex(16)
        steps = [{"name": s.name, "duration_ms": (s.end - s.start) / 1_000_000, "failed": s.failed}
                 for s in self.steps]
        exported = False
        if os.environ.get("PLATFORM_TRACE_ENABLED") == "1":
            try:
                exported = exporter.send(trace_id, self.operation, self.steps, self.code)
            except Exception:
                pass
        row = {
            **self.scope, "trace_id": trace_id, "time": datetime.now(timezone.utc).isoformat(),
            "operation": self.operation, "record_id": self.record_id, "steps": steps,
            "slowest": max(steps, key=lambda s: s["duration_ms"])["name"],
            "failed_at": next((s.name for s in reversed(self.steps) if s.failed), ""),
            "code": self.code, "exported": exported,
        }
        try:
            episode = _append(row)
        except Exception:
            episode = "storage"
        if episode:
            _alert(self.scope["workspace_id"], episode)
