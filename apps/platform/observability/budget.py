"""ACC-599 本机回放次数预算。只接受服务端已授权的工作区和受控无参函数。

同一追踪卷的进程共享累计次数。先提交预留再执行，失败或超时不返还次数。
这里没有网络客户端，不记录输入、输出、异常正文或实际费用。
"""
from __future__ import annotations

from collections.abc import Callable
from contextlib import closing
import os
from pathlib import Path
import sqlite3
from typing import TypeVar

from django.conf import settings


T = TypeVar("T")


def _limit() -> int:
    limit = getattr(settings, "PLATFORM_MODEL_LIMIT", 0)
    if (getattr(settings, "PLATFORM_MODEL_ENABLED", False) is True
            and type(limit) is int and 0 < limit < 2**63):
        return limit
    return 0


def _path() -> Path:
    directory = Path(os.environ.get("PLATFORM_TRACE_DIR", ""))
    file = directory / "model-budget.sqlite3"
    if not directory.is_absolute() or not directory.is_dir() or file.is_symlink():
        raise OSError
    return file


def _reserve(workspace: int, limit: int) -> bool:
    with closing(sqlite3.connect(_path())) as db, db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("""
            CREATE TABLE IF NOT EXISTS usage (
                workspace INTEGER PRIMARY KEY,
                used INTEGER NOT NULL DEFAULT 0 CHECK (used >= 0),
                denied INTEGER NOT NULL DEFAULT 0,
                failures INTEGER NOT NULL DEFAULT 0,
                timeouts INTEGER NOT NULL DEFAULT 0
            )
        """)
        db.execute("INSERT OR IGNORE INTO usage(workspace) VALUES(?)", (workspace,))
        result = db.execute("UPDATE usage SET used=used+1 WHERE workspace=? AND used<?", (workspace, limit))
        if result.rowcount == 1:
            return True
        db.execute("UPDATE usage SET denied=denied+1 WHERE workspace=?", (workspace,))
        return False


def invoke(workspace_id: int, callback: Callable[[], T]) -> T | None:
    """回放函数须在自身时限内结束，超时抛出 TimeoutError。拒绝和失败均降级到离线结果。"""
    limit = _limit()
    if not limit or type(workspace_id) is not int or not 0 < workspace_id < 2**63 or not callable(callback):
        return None
    try:
        if not _reserve(workspace_id, limit):
            return None
    except (sqlite3.Error, OSError, ValueError):
        return None
    try:
        return callback()
    except Exception as exc:
        try:
            with closing(sqlite3.connect(_path())) as db, db:
                db.execute("UPDATE usage SET failures=failures+1, timeouts=timeouts+? WHERE workspace=?",
                           (int(isinstance(exc, TimeoutError)), workspace_id))
        except (sqlite3.Error, OSError, ValueError):
            pass  # 预留已提交。诊断写入失败不能触发重试或泄露回放内容。
        return None


def summary(workspace_id: int, alerts: list[str]) -> dict:
    limit = _limit()
    row = None
    enabled = bool(limit)
    try:
        path = _path()
        if path.exists():
            with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
                row = db.execute("SELECT used, denied, failures, timeouts FROM usage WHERE workspace=?",
                                 (workspace_id,)).fetchone()
            if row and any(type(n) is not int or n < 0 for n in row):
                raise ValueError
    except (sqlite3.Error, OSError, ValueError):
        if enabled or os.environ.get("PLATFORM_TRACE_DIR"):
            alerts.append("模型回放预算记录不可读，无法核实累计次数。")
        enabled, row = False, None
    used, denied, failures, timeouts = row or (0, 0, 0, 0)
    if denied or (limit and used >= limit):
        alerts.append("模型回放次数预算已用尽或曾拒绝超额调用。")
    if failures:
        alerts.append("模型回放有失败记录，已降级为离线调查。")
    if timeouts:
        alerts.append("模型回放出现超时。")
    return {"enabled": enabled, "calls": used, "limit": limit, "used": used,
            "denied": denied, "timeouts": timeouts}
