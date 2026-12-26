"""已有实例升级前必须成功备份。首次建库及无迁移的重启不需要备份。"""
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.core.management.base import BaseCommand, CommandError
from django.db import connection, transaction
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
            if not item:
                call_command("migrate", interactive=False, verbosity=options["verbosity"])
                return
            from maintenance.services import record_backup

            # 首次建维护表必须与登记副本同时提交，失败时允许下次启动重新演练。
            try:
                with connection.constraint_checks_disabled(), transaction.atomic():
                    call_command("migrate", interactive=False, verbosity=options["verbosity"])
                    record_backup(item, actor="system")
                    connection.check_constraints()
            except Exception:
                raise CommandError("升级或备份登记失败，已停止。请核对原库和备份。") from None
