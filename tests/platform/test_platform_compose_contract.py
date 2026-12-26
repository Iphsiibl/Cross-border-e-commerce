"""本机一键启动的编排约束与前端页面契约。

对应规格：specs/platform/FR-087.yaml ACC-520（仅回环可访问）、ACC-526（不引用外部资源）。
"""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

REPO_DIR = Path(__file__).resolve().parents[2]
COMPOSE_PATH = REPO_DIR / "deploy" / "compose" / "compose.yaml"
DOCKERFILE_PATH = REPO_DIR / "deploy" / "compose" / "Dockerfile"
WEB_DIR = REPO_DIR / "apps" / "platform" / "web"
PLATFORM_DIR = REPO_DIR / "apps" / "platform"


@pytest.fixture(scope="module")
def compose() -> dict:
    return yaml.safe_load(COMPOSE_PATH.read_text(encoding="utf-8"))


def test_every_published_port_binds_loopback_only(compose):
    services = compose["services"]
    assert services, "编排文件必须定义服务。"
    for name, service in services.items():
        for port in service.get("ports", []):
            assert str(port).startswith("127.0.0.1:"), (name, port)


def test_no_fixed_container_names_and_no_external_volumes(compose):
    for name, service in compose["services"].items():
        assert "container_name" not in service, name
        assert "hostname" not in service, name
    for name, volume in (compose.get("volumes") or {}).items():
        assert not (volume or {}).get("external", False), name


def test_volumes_are_named_volumes_only(compose):
    named = set(compose.get("volumes") or {})
    for name, service in compose["services"].items():
        for mount in service.get("volumes", []):
            source = mount.split(":")[0] if isinstance(mount, str) else str(mount.get("source"))
            assert source in named, (name, source)


def test_runtime_network_has_no_external_dependency(compose):
    """编排不得引用外部网络或外部卷，也不给容器额外特权。"""
    assert compose["networks"]["platform"].get("external", False) is False
    for name, service in compose["services"].items():
        assert not service.get("privileged", False), name
        assert not service.get("cap_add"), name
        assert not service.get("extra_hosts"), name


def test_app_service_keeps_models_and_third_party_disabled(compose):
    environment = compose["services"]["app"]["environment"]
    assert environment["PLATFORM_MODEL_ENABLED"] == "0"
    assert environment["PLATFORM_THIRD_PARTY_LOGIN_ENABLED"] == "0"
    assert environment["PLATFORM_DEBUG"] == "0"


def test_database_uses_its_own_name_and_role(compose):
    environment = compose["services"]["db"]["environment"]
    assert environment["POSTGRES_DB"]
    assert environment["POSTGRES_USER"]
    assert environment["POSTGRES_PASSWORD"]


def test_allowed_hosts_only_cover_loopback():
    from platform_helpers import CONFIGURED_ALLOWED_HOSTS

    for host in CONFIGURED_ALLOWED_HOSTS:
        assert host in {"127.0.0.1", "localhost", "[::1]"}, host


def test_dependency_lock_files_exist():
    assert (PLATFORM_DIR / "requirements.txt").is_file()
    assert (PLATFORM_DIR / "requirements.lock.txt").is_file()
    assert (WEB_DIR / "package.json").is_file()
    assert (WEB_DIR / "package-lock.json").is_file()


def test_dockerfile_installs_from_lock_files():
    text = DOCKERFILE_PATH.read_text(encoding="utf-8")
    assert "requirements.lock.txt" in text
    assert "package-lock.json" in text
    assert "npm ci" in text
    assert "npm run build" in text


def test_frontend_shows_identity_workspace_shop_and_source():
    """页面必须同时标明当前身份、当前工作区、店铺与来源。"""
    source = (WEB_DIR / "src" / "views" / "WorkspaceView.vue").read_text(encoding="utf-8")
    for label in ("当前身份", "当前工作区", "店铺", "来源"):
        assert label in source, label


def test_frontend_reads_identity_fields_from_server_payload():
    """页面按服务端返回字段渲染，不自行推断身份或配置。"""
    source = (WEB_DIR / "src" / "views" / "WorkspaceView.vue").read_text(encoding="utf-8")
    for field in ("role_label", "workspace.kind_label", "shop.code", "source"):
        assert field in source, field
    assert "navigator.language" not in source
    assert "navigator.language" not in (WEB_DIR / "src" / "App.vue").read_text(encoding="utf-8")


def test_spa_entry_is_served_from_same_origin():
    """前端与接口同源部署：入口页只引用本地 /static/ 资源。"""
    from django.conf import settings

    assert settings.STATIC_URL == "/static/"
    assert settings.SPA_INDEX_PATH == settings.STATIC_ROOT / "index.html"


def test_runtime_copies_all_local_django_apps():
    """新增 Django 应用也必须进入运行镜像，包括迁移。"""
    from django.conf import settings

    runtime = DOCKERFILE_PATH.read_text(encoding="utf-8").split("AS runtime", 1)[1]
    for app in settings.INSTALLED_APPS:
        module = app.split(".")[0]
        if (PLATFORM_DIR / module).is_dir():
            assert f"COPY apps/platform/{module}/ ./{module}/" in runtime


def test_runtime_includes_existing_finance_engine_and_record_routes():
    runtime = DOCKERFILE_PATH.read_text(encoding="utf-8").split("AS runtime", 1)[1]
    assert "COPY src/finance/ ./src/finance/" in runtime
    assert "COPY apps/platform/records/ ./records/" in runtime
