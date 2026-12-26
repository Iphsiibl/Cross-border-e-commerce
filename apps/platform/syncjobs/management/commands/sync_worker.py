"""独立进程每次只领取一页。释放维护锁之后才等待下一次轮询。"""
import signal
from threading import Event

from django.core.management.base import BaseCommand, CommandError
from django.db import close_old_connections

from backup.gate import maintenance_lock


def process_page() -> bool:
    from imports.quality.services import run_due
    from syncjobs.engine import run_once
    return run_once() or run_due()


class Command(BaseCommand):
    help = "处理本机到期的订单同步任务"

    def add_arguments(self, parser):
        parser.add_argument("--once", action="store_true", help="只尝试处理一页后退出")

    def handle(self, *args, **options):
        stop = Event()
        if options["once"]:
            return self._run(stop, once=True)
        previous = signal.signal(signal.SIGTERM, lambda *_: stop.set())
        try:
            self.stdout.write("sync_worker ready")
            self._run(stop, once=False)
        finally:
            signal.signal(signal.SIGTERM, previous)

    def _run(self, stop, *, once):
        failures = 0
        while not stop.is_set():
            close_old_connections()
            try:
                with maintenance_lock(exclusive=False) as acquired:
                    busy = acquired and process_page()
                failures = 0
            except Exception:
                # 提供者异常可能含原始响应。队列可按租约恢复，连续基础设施故障交给容器限次重启。
                failures += 1
                if once or failures >= 3:
                    raise CommandError("同步进程异常，已停止。请检查数据库及任务中心。") from None
                self.stderr.write("同步暂不可用，稍后重试。")
                stop.wait(2 ** failures)
                continue
            finally:
                close_old_connections()
            if once:
                return
            stop.wait(0.25 if busy else 1)
