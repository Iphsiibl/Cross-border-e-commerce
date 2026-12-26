"""T-703 初次升级必须可备份，旧版及含批次的新版都能回切。"""
import json
from pathlib import Path
import tempfile

import pytest
from django.db import connection, transaction

from backup import archive
from platform_helpers import REPO_DIR

pytestmark = pytest.mark.django_db(transaction=True)


@pytest.fixture
def folder(settings):
    settings.SECRET_KEY = "synthetic-only-backup-credential"
    with tempfile.TemporaryDirectory(prefix="local-import-trial-") as directory:
        settings.PLATFORM_BACKUP_DIR = directory
        yield Path(directory)


def test_imports_in_deployment_and_version_manifest(folder, monkeypatch):
    dockerfile = (REPO_DIR / "deploy/compose/Dockerfile").read_text("utf-8")
    assert "COPY apps/platform/imports/" in dockerfile
    item = v12_snapshot(monkeypatch)
    report = archive.inspect(item["id"])
    assert report["counts"]["imports"] == 0
    assert report["versions"]["app"].startswith("V1.2")
    raw = json.loads((folder / (item["id"] + ".json")).read_bytes())
    assert {"imports_batch", "imports_entry", "imports_importevent"} <= set(raw["tables"])


def test_accept_pre_upgrade_without_import_tables_but_reject_partial_loss(folder, monkeypatch):
    all_tables = connection.introspection.table_names()
    old = [name for name in all_tables if not name.startswith(("imports_", "syncjobs_", "quality_", "periods_", "review_", "domains_", "sourcing_", "market_", "campaigns_", "care_"))]
    assert len(old) < len(all_tables)
    with monkeypatch.context() as patch:
        patch.setattr(connection.introspection, "table_names", lambda *a, **kw: old)
        with pytest.raises(archive.BackupError):
            archive.create("manual")
        with pytest.raises(archive.BackupError):
            archive.create("before_upgrade")
        # 此处模拟升级前未安装，已应用迁移时不允许忽略缺失的数据表。
        from django.db.migrations.recorder import MigrationRecorder
        with transaction.atomic():
            MigrationRecorder.Migration.objects.filter(app__in=["imports", "syncjobs", "quality", "periods", "review", "domains", "sourcing", "market", "campaigns", "care"]).delete()
            snapshot = archive.create("before_upgrade")
            old.append("imports_batch")
            with pytest.raises(archive.BackupError):
                archive.create("before_upgrade")
            transaction.set_rollback(True)
    info = archive.inspect(snapshot["id"])
    assert info["versions"]["app"] == "V1.1/T-606"
    assert info["counts"]["imports"] == 0
    with transaction.atomic():
        archive.restore(snapshot["id"], info["digest"])


def v12_snapshot(monkeypatch):
    """模拟尚未迁移账期表的 V1.2 数据库，保留旧版签名清单及恢复断言。"""
    from django.db.migrations.recorder import MigrationRecorder
    names = [t for t in connection.introspection.table_names() if not t.startswith(("periods_", "review_", "domains_", "sourcing_", "market_", "campaigns_", "care_"))]
    with monkeypatch.context() as patch, transaction.atomic():
        patch.setattr(connection.introspection, "table_names", lambda *a, **kw: names)
        MigrationRecorder.Migration.objects.filter(app__in=["periods", "review", "domains", "sourcing", "market", "campaigns", "care"]).delete()
        item = archive.create("before_upgrade")
        transaction.set_rollback(True)
    return item
