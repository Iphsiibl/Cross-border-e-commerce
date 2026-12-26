"""管理员显式授权的合成测试。按工作区预留，独立于离线回放预算。"""
from contextlib import closing, contextmanager
import os
from pathlib import Path
import sqlite3
from time import time

from django.views.decorators.http import require_http_methods

from accounts.http import BadRequest, error_response, json_response, read_payload
from . import deepseek, operations


@contextmanager
def _ledger():
    root = Path(os.environ.get("PLATFORM_TRACE_DIR", ""))
    path = root / "model-control.sqlite3"
    if not root.is_absolute() or not root.is_dir() or path.is_symlink():
        raise OSError
    with closing(sqlite3.connect(path)) as db, db:
        db.row_factory = sqlite3.Row
        db.execute("BEGIN IMMEDIATE")
        db.execute("""CREATE TABLE IF NOT EXISTS events (
            workspace INTEGER NOT NULL, revision INTEGER NOT NULL, actor INTEGER NOT NULL,
            action TEXT NOT NULL, started INTEGER NOT NULL, passed INTEGER, elapsed_ms INTEGER,
            input_tokens INTEGER, output_tokens INTEGER, max_cost_micro_cny INTEGER,
            PRIMARY KEY (workspace, revision)
        )""")
        yield db


def _state(db, workspace: int) -> dict:
    def latest(condition):
        return db.execute("SELECT * FROM events WHERE workspace=? AND " + condition +
                          " ORDER BY revision DESC LIMIT 1", (workspace,)).fetchone()

    switch = latest("action IN ('enable','disable')")
    test = latest("action='test'")
    result = dict(available=deepseek.configured(), enabled=switch is not None and switch["action"] == "enable",
                  revision=max(switch["revision"] if switch else 0, test["revision"] if test else 0),
                  busy=False, last=None)
    if test:
        if test["passed"] is None and time() - test["started"] < 60:
            result["busy"] = True
        else:
            # 进程异常退出且超过等待期限时，保留原预留，结果记为未通过，绝不补发。
            result["last"] = dict(passed=test["passed"] == 1, elapsed_ms=test["elapsed_ms"] or 0,
                                  input_tokens=test["input_tokens"], output_tokens=test["output_tokens"],
                                  max_cost_micro_cny=test["max_cost_micro_cny"])
    return result


def _command(request):
    if request.GET:
        raise BadRequest
    if request.method == "GET":
        if request.body:
            raise BadRequest
        return None, None
    payload = read_payload(request)
    action, revision = payload.get("action"), payload.get("revision")
    if type(revision) is not int or revision < 0:
        raise BadRequest
    if action == "test":
        if payload.pop("confirm", None) is not True:
            raise BadRequest
    elif action not in ("enable", "disable"):
        raise BadRequest
    if set(payload) != {"action", "revision"}:
        raise BadRequest
    return action, revision


def _allowed(db, workspace: int, state: dict, action: str, expected: int) -> bool:
    if action == "disable":
        # 同一标签页测试尚未返回时，允许关闭，不能跨越其他开关变更。
        if not state["enabled"] or expected == state["revision"]:
            return state["enabled"]
        return expected + 1 == state["revision"] and db.execute(
            "SELECT 1 FROM events WHERE workspace=? AND revision=? AND action='test'",
            (workspace, state["revision"])).fetchone() is not None
    return (expected == state["revision"] and state["available"] and not state["busy"]
            and state["enabled"] == (action == "test"))


@require_http_methods(["GET", "POST"])
@operations.admin_access
def control(request):
    workspace = request.platform_scope.workspace.pk
    try:
        action, expected = _command(request)
        with _ledger() as db:
            state = _state(db, workspace)
            if not action:
                return json_response(state)
            if not _allowed(db, workspace, state, action, expected):
                return error_response("model_conflict", "模型状态已变化或当前操作不可用，请刷新。", 409)
            revision = state["revision"] + 1
            db.execute("INSERT INTO events(workspace, revision, actor, action, started) VALUES(?,?,?,?,?)",
                       (workspace, revision, request.user.pk, action, int(time())))
            if action != "test":
                return json_response(_state(db, workspace))

        # 事务提交后才出站。执行期间其他管理员可查看状态或关闭开关。
        record = deepseek.run_fixed_sample()
        with _ledger() as db:
            db.execute("""UPDATE events SET passed=?, elapsed_ms=?, input_tokens=?,
                          output_tokens=?, max_cost_micro_cny=? WHERE workspace=? AND revision=?""",
                       (record["passed"], record["elapsed_ms"], record.get("input_tokens"),
                        record.get("output_tokens"), record.get("max_cost_micro_cny"), workspace, revision))
            return json_response(_state(db, workspace))
    except (BadRequest, RecursionError):
        return error_response("model_request", "仅支持开关或逐次确认固定样例。", 400)
    except (OSError, sqlite3.Error, ValueError):
        return error_response("model_unavailable", "无法核对模型测试记录，请稍后刷新。", 503)
