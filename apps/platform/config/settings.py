"""本机平台设置。

口径说明：
- 服务只在本机回环地址提供，部署时由 Docker Compose 把 127.0.0.1 映射到宿主机端口。
- 身份只来自服务端会话。请求、命令行参数和页面都不得自报角色、工作区或店铺。
- 站点、时区、币种和演示店铺取本机显式配置（环境变量），不按浏览器语言或地区推断。
- 不安装 LocaleMiddleware：请求头语言不会影响任何服务端取值。
- M1 不开启真实模型调用，不配置任何外部身份提供方或令牌。
"""

from __future__ import annotations

import os
import secrets
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
REPO_DIR = BASE_DIR.parent.parent
# Compose 将平台置于 /app，原利润桥位于 /app/src；本机源码在仓库根下。
SOURCE_DIR = BASE_DIR / "src" if (BASE_DIR / "src").is_dir() else REPO_DIR / "src"
if str(SOURCE_DIR) not in sys.path:
    sys.path.insert(0, str(SOURCE_DIR))


def _env_flag(name: str, default: bool = False) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _env_list(name: str, default: str) -> list[str]:
    raw = os.environ.get(name, default)
    return [item.strip() for item in raw.split(",") if item.strip()]


# --- 基础安全 ---------------------------------------------------------------
SECRET_KEY = os.environ.get(
    "PLATFORM_SECRET_KEY", "dev-only-insecure-key-change-me-in-local-env"
)
DEBUG = _env_flag("PLATFORM_DEBUG", False)
ALLOWED_HOSTS = _env_list("PLATFORM_ALLOWED_HOSTS", "127.0.0.1,localhost,[::1]")
CSRF_TRUSTED_ORIGINS = _env_list("PLATFORM_CSRF_TRUSTED_ORIGINS", "http://127.0.0.1:5174")
APPEND_SLASH = False

# --- 应用 -------------------------------------------------------------------
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
INSTALLED_APPS = [
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.staticfiles",
    "accounts",
    "audit",
    "workbench",
    "records",
    "imports",
    "imports.quality",
    "syncjobs",
    "periods",
    "periods.review",
    "domains",
    "sourcing",
    "market",
    "campaigns",
    "care",
    "maintenance",
    "workspaces",
]

MIDDLEWARE = [
    "backup.gate.RestoreGate",
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]
# 故意不安装 LocaleMiddleware：请求语言不得影响工作区、店铺、站点、时区与币种。

ROOT_URLCONF = "config.urls"
WSGI_APPLICATION = "config.wsgi.application"
ASGI_APPLICATION = "config.asgi.application"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {"context_processors": []},
    }
]

# --- 数据库 -----------------------------------------------------------------
_db_engine = os.environ.get("PLATFORM_DB_ENGINE", "").strip().lower()
if not _db_engine:
    _db_engine = "postgresql" if os.environ.get("PLATFORM_DB_HOST") else "sqlite"

if _db_engine == "postgresql":
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.postgresql",
            "NAME": os.environ.get("PLATFORM_DB_NAME", "platform"),
            "USER": os.environ.get("PLATFORM_DB_USER", "platform"),
            "PASSWORD": os.environ.get("PLATFORM_DB_PASSWORD", ""),
            "HOST": os.environ.get("PLATFORM_DB_HOST", "127.0.0.1"),
            "PORT": os.environ.get("PLATFORM_DB_PORT", "5433"),
            "CONN_MAX_AGE": 0,
            "OPTIONS": {"connect_timeout": 10},
        }
    }
elif _db_engine == "sqlite":
    _sqlite_dir = REPO_DIR / ".local" / "db"
    _sqlite_dir.mkdir(parents=True, exist_ok=True)
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.sqlite3",
            "NAME": os.environ.get("PLATFORM_DB_NAME", str(_sqlite_dir / "platform.sqlite3")),
            "OPTIONS": {"timeout": 30},
            "TEST": {
                "NAME": str(REPO_DIR / ".local" / "pytest" / "platform_test.sqlite3"),
            },
        }
    }
    (REPO_DIR / ".local" / "pytest").mkdir(parents=True, exist_ok=True)
else:  # pragma: no cover - 配置错误
    raise ValueError(f"不支持的 PLATFORM_DB_ENGINE：{_db_engine}")

# --- 认证与会话 -------------------------------------------------------------
# 口令哈希与口令策略都交 Django 成熟认证组件处理：使用框架默认哈希器，
# 以及 Django 自带的默认口令校验器集合。这里不另写任何强度规则。
AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

AUTHENTICATION_BACKENDS = ["django.contrib.auth.backends.ModelBackend"]

SESSION_ENGINE = "accounts.sessions"
# 容器入口为同一服务的全部 worker 提供统一标识。单进程开发服务自行生成。
SESSION_BOOT_ID = os.environ.get("PLATFORM_SESSION_BOOT_ID") or secrets.token_hex(32)
SESSION_COOKIE_NAME = "platform_sessionid"
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
SESSION_COOKIE_SECURE = _env_flag("PLATFORM_SECURE_COOKIES", False)
CSRF_COOKIE_NAME = "platform_csrftoken"
CSRF_COOKIE_HTTPONLY = False  # 同源前端需读取该 cookie 才能提交 POST
CSRF_COOKIE_SAMESITE = "Lax"

LOGIN_URL = "/api/auth/login"

LANGUAGE_CODE = "zh-hans"
TIME_ZONE = "UTC"
USE_I18N = True
USE_TZ = True

# --- 静态资源与单页应用 -----------------------------------------------------
STATIC_URL = "/static/"
# 前端构建产物目录；Vue 与 Element Plus 分开开发，构建后与后端同源部署。
STATIC_ROOT = BASE_DIR / "web" / "dist"
STATICFILES_DIRS: list[str] = []
SPA_INDEX_PATH = STATIC_ROOT / "index.html"
WHITENOISE_USE_FINDERS = DEBUG
WHITENOISE_AUTOREFRESH = DEBUG

# --- 本机显式配置 -----------------------------------------------------------
# 目录须由管理员单独配置，未指定时拒绝备份。
PLATFORM_BACKUP_DIR = os.environ.get("PLATFORM_BACKUP_DIR", "")

# 演示工作区与店铺取合成账期 A：DEMO、US-01、站点 US、America/Los_Angeles、USD。
# 这些值来自本机环境变量，不按浏览器语言或地区推断。
PLATFORM_DEMO_SHOP_CODE = os.environ.get("PLATFORM_DEMO_SHOP_CODE", "US-01")
PLATFORM_DEMO_SITE = os.environ.get("PLATFORM_DEMO_SITE", "US")
PLATFORM_DEMO_TIMEZONE = os.environ.get("PLATFORM_DEMO_TIMEZONE", "America/Los_Angeles")
PLATFORM_DEMO_CURRENCY = os.environ.get("PLATFORM_DEMO_CURRENCY", "USD")

# 业务工作区的每一项取值都只来自本机显式配置，没有任何默认值。
# Q-231 已定稿：业务工作区各取值只来自本机显式配置，无默认值，缺配置时拒绝创建；
# 取值可由管理员显式提供或由 Compose 环境变量传入，缺任一必需取值时不写入任何业务事实。
BUSINESS_WORKSPACE_ENV_KEYS = {
    "code": "PLATFORM_BUSINESS_WORKSPACE_CODE",
    "display_name": "PLATFORM_BUSINESS_WORKSPACE_NAME",
    "shop_code": "PLATFORM_BUSINESS_SHOP_CODE",
    "site": "PLATFORM_BUSINESS_SITE",
    "timezone": "PLATFORM_BUSINESS_TIMEZONE",
    "currency": "PLATFORM_BUSINESS_CURRENCY",
    "source_label": "PLATFORM_BUSINESS_SOURCE_LABEL",
}


def build_business_workspace_template(environ=None) -> dict | None:
    """按本机显式配置拼出业务工作区模板。

    任何一项都没有默认值：缺配置时返回 None，由调用方拒绝创建，
    不得把未确认的业务事实写进工作区记录。
    """
    source = os.environ if environ is None else environ
    values = {
        key: (source.get(env) or "").strip()
        for key, env in BUSINESS_WORKSPACE_ENV_KEYS.items()
    }
    if not all(values.values()):
        return None
    return values


PLATFORM_WORKSPACE_TEMPLATES = {
    "demo": {
        "code": "DEMO",
        "display_name": "演示工作区",
        "shop_code": PLATFORM_DEMO_SHOP_CODE,
        "site": PLATFORM_DEMO_SITE,
        "timezone": PLATFORM_DEMO_TIMEZONE,
        "currency": PLATFORM_DEMO_CURRENCY,
        "source_label": "演示",
    },
    "business": build_business_workspace_template(),
}

# --- M1 边界开关 ------------------------------------------------------------
# 真实模型调用默认关闭；不配置任何外部令牌或外部身份提供方。
PLATFORM_MODEL_ENABLED = _env_flag("PLATFORM_MODEL_ENABLED", False)
PLATFORM_THIRD_PARTY_LOGIN_ENABLED = _env_flag("PLATFORM_THIRD_PARTY_LOGIN_ENABLED", False)

# --- 日志 -------------------------------------------------------------------
# 只输出到标准输出，不落文件；不记录请求体、口令或口令摘要。
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {
        "plain": {"format": "%(asctime)s %(levelname)s %(name)s %(message)s"},
    },
    "handlers": {
        "console": {
            "class": "logging.StreamHandler",
            "formatter": "plain",
            "stream": "ext://sys.stdout",
        },
    },
    "loggers": {
        # 不关闭 propagate：测试可以捕获日志，同时控制台只输出一次。
        "django": {"handlers": ["console"], "level": "INFO"},
        "platform": {"handlers": ["console"], "level": "INFO"},
    },
}
