"""已有实例升级前必须成功备份。首次建库及无迁移的重启不需要备份。"""
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.core.management.base import BaseCommand, CommandError
from django.db import connection
from django.db.migrations.executor import MigrationExecutor

from backup.gate import maintenance_lock


def _pending():
    executor = MigrationExecutor(connection)
    return bool(executor.migration_plan(executor.loader.graph.leaf_nodes()))


def _installed():
    user = get_user_model()
    return user._meta.db_table in connection.introspection.table_names() and user.objects.exists()


def _prepare_upgrade():
    from backup import archive
    from maintenance import services
    from maintenance.models import MaintenanceEvent

    if MaintenanceEvent._meta.db_table in connection.introspection.table_names():
        services.before_upgrade()
        return None
    # 首次引入维护模块，等事件表建好后再登记本次副本。
    return archive.create("before_upgrade")


class Command(BaseCommand):
    help = "先备份现有实例，再执行待应用迁移。"

    def handle(self, *args, **options):
        with maintenance_lock(exclusive=True) as acquired:
            if not acquired:
                raise CommandError("实例正在使用，已停止升级。")
            item = None
            if _pending() and _installed():
                try:
                    item = _prepare_upgrade()
                except Exception:
                    raise CommandError("升级前备份失败，已停止升级。请检查备份目录、密钥及磁盘空间。") from None
            call_command("migrate", interactive=False, verbosity=options["verbosity"])
            if item:
                from maintenance.services import record_backup
                record_backup(item, actor="system")
