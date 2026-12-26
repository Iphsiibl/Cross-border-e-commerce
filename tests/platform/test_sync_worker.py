"""独立进程、维护互斥、站内事件和向前兼容的队列备份。"""
from io import StringIO
import json
import signal
from pathlib import Path
import tempfile
from unittest.mock import Mock

import pytest
import yaml
from django.core.management.base import CommandError
from django.db import connection, transaction
from django.db.migrations.recorder import MigrationRecorder

from backup import archive
from backup.gate import maintenance_lock
from platform_helpers import REPO_DIR
from workbench.models import Notification
from workbench.services import OPERATIONS


def test_no_web_entrypoint_no_external_credentials():
    root = REPO_DIR / "deploy/compose"
    services = yaml.safe_load((root / "compose.yaml").read_text("utf8"))["services"]
    worker = services["worker"]
    assert worker["command"] == ["python", "manage.py", "sync_worker"]
    assert not worker.get("ports") and not worker.get("volumes")
    assert "app" in worker["depends_on"]
    assert worker["depends_on"]["app"]["condition"] == "service_healthy"
    business = {k for k in services["app"]["environment"] if k.startswith("PLATFORM_BUSINESS_")}
    assert business and business <= worker["environment"].keys()
    for key, value in worker["environment"].items():
        assert "ERP" not in key and "TOKEN" not in key
        assert services["app"]["environment"][key] == value
    docker = (root / "Dockerfile").read_text("utf8")
    assert "COPY apps/platform/syncjobs/" in docker and "COPY apps/platform/erp_client.py" in docker


def test_notification_target():
    assert OPERATIONS[Notification.Kind.SYNC_COMPLETED] == "#sync"


def test_restore_shows_job_count():
    view = REPO_DIR / "apps/platform/web/src/views/MaintenanceView.vue"
    assert "['jobs', '同步任务']" in view.read_text("utf8")


def test_worker_suspends_during_restore_and_releases_lock(monkeypatch):
    from syncjobs.management.commands import sync_worker
    work = Mock(return_value=True)
    monkeypatch.setattr(sync_worker, "process_page", work)
    command = sync_worker.Command()
    with maintenance_lock(exclusive=True) as acquired:
        assert acquired
        command.handle(once=True)
        work.assert_not_called()
    command.handle(once=True)
    work.assert_called_once_with()
    with maintenance_lock(exclusive=True) as acquired:
        assert acquired


def test_worker_exception_never_prints_provider_content(monkeypatch):
    from syncjobs.management.commands import sync_worker
    monkeypatch.setattr(sync_worker, "process_page", Mock(side_effect=RuntimeError("raw-sensitive-body")))
    stream = StringIO()
    with pytest.raises(CommandError) as exc:
        sync_worker.Command(stderr=stream).handle(once=True)
    assert "raw-sensitive-body" not in str(exc.value) + stream.getvalue()
    with maintenance_lock(exclusive=True) as acquired:
        assert acquired


def test_stop_finishes_current_page_and_restores_signal_handler(monkeypatch):
    from syncjobs.management.commands import sync_worker
    original = signal.getsignal(signal.SIGTERM)
    steps = []

    def finish():
        handler = signal.getsignal(signal.SIGTERM)
        assert callable(handler) and handler != original
        assert not steps
        handler(signal.SIGTERM, None)
        steps.append("committed")
        return True

    monkeypatch.setattr(sync_worker, "process_page", finish)
    stream = StringIO()
    sync_worker.Command(stdout=stream).handle(once=False)
    assert "sync_worker ready" in stream.getvalue()
    assert steps == ["committed"]
    assert signal.getsignal(signal.SIGTERM) == original


@pytest.mark.django_db(transaction=True)
def test_upgrade_from_import_version_and_missing_job_tables(monkeypatch, settings):
    settings.SECRET_KEY = "synthetic-upgrade-test-only"
    names = set(connection.introspection.table_names())
    queue = {"syncjobs_job", "syncjobs_syncorder", "syncjobs_jobevent"}
    assert queue <= names
    with tempfile.TemporaryDirectory() as folder:
        settings.PLATFORM_BACKUP_DIR = folder
        bid = archive.create("manual")["id"]
        assert queue <= set(json.loads((Path(folder) / (bid + ".json")).read_bytes())["tables"])
        with monkeypatch.context() as patch, transaction.atomic():
            previous = [name for name in names - queue if not name.startswith(("quality_", "periods_", "review_", "domains_", "sourcing_", "market_", "campaigns_", "care_"))]
            patch.setattr(connection.introspection, "table_names", lambda *a, **kw: previous)
            with pytest.raises(archive.BackupError):
                archive.create("before_upgrade")
            MigrationRecorder.Migration.objects.filter(app__in=["syncjobs", "quality", "periods", "review", "domains", "sourcing", "market", "campaigns", "care"]).delete()
            old = archive.create("before_upgrade")["id"]
            previous.append("syncjobs_job")
            with pytest.raises(archive.BackupError):
                archive.create("before_upgrade")
            transaction.set_rollback(True)
        info = archive.inspect(old)
        assert info["versions"]["app"] == "V1.2/T-703"
        archive.restore(old, info["digest"])
