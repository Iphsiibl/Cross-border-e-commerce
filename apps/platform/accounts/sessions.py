"""绑定到本次服务启动的数据库会话。"""

from django.conf import settings
from django.contrib.sessions.backends.db import SessionStore as DatabaseSessionStore


class SessionStore(DatabaseSessionStore):
    def encode(self, session_dict: dict) -> str:
        # 标识随会话数据一并由 Django 签名，不改变客户端 cookie 或项目密钥。
        return super().encode({**session_dict, "_platform_boot": settings.SESSION_BOOT_ID})

    def decode(self, session_data: str) -> dict:
        data = super().decode(session_data)
        # 升级前创建的会话没有标识，也必须重新登录。
        if data.pop("_platform_boot", None) != settings.SESSION_BOOT_ID:
            return {}
        return data
