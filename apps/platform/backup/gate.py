"""在会话读取前进入，直至响应的会话保存完成。"""
from contextlib import contextmanager
from threading import Lock

from django.db import connection
from django.http import JsonResponse

# PostgreSQL 使用数据库内的会话级锁，跨 Gunicorn worker 互斥。
_KEY = 606568
_mutex = Lock()
_readers = 0
_exclusive = False


@contextmanager
def _local_lock(exclusive: bool):
    """仅供单进程 SQLite 开发与回归。"""
    global _readers, _exclusive
    with _mutex:
        acquired = not _exclusive and (not exclusive or not _readers)
        if acquired:
            if exclusive:
                _exclusive = True
            else:
                _readers += 1
    try:
        yield acquired
    finally:
        if acquired:
            with _mutex:
                if exclusive:
                    _exclusive = False
                else:
                    _readers -= 1


@contextmanager
def maintenance_lock(*, exclusive: bool):
    if connection.vendor != "postgresql":
        with _local_lock(exclusive) as acquired:
            yield acquired
        return

    suffix = "" if exclusive else "_shared"
    with connection.cursor() as cursor:
        cursor.execute(f"SELECT pg_try_advisory_lock{suffix}(%s)", [_KEY])
        acquired = cursor.fetchone()[0]
    session = connection.connection
    try:
        yield acquired
    finally:
        if acquired and connection.connection is session:
            try:
                with connection.cursor() as cursor:
                    cursor.execute(f"SELECT pg_advisory_unlock{suffix}(%s)", [_KEY])
            except Exception:
                connection.close()
                raise


class RestoreGate:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        path = request.path_info.rstrip("/")
        if not path.startswith("/api/") or path == "/api/health":
            return self.get_response(request)
        exclusive = request.method == "POST" and path == "/api/maintenance/restore"
        with maintenance_lock(exclusive=exclusive) as acquired:
            if acquired:
                return self.get_response(request)
            return JsonResponse({
                "code": "maintenance_busy",
                "detail": "恢复或其他操作正在进行，请稍后重试。",
            }, status=503)
