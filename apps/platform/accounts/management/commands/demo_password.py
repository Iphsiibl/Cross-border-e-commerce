"""后台服务没有终端时，由本机管理员在交互控制台领取初始口令。"""
from django.contrib.auth.models import User
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from accounts import demo
from accounts.models import DEMO_ROLE, DEMO_USERNAME


class Command(BaseCommand):
    help = "在本机交互终端一次性启用并显示演示账号初始口令"

    @transaction.atomic
    def handle(self, **options):
        if not demo.has_console():
            raise CommandError("请使用本机交互终端。")
        user = User.objects.select_for_update().filter(
            username=DEMO_USERNAME, is_active=True, platform_profile__role=DEMO_ROLE,
            platform_profile__is_active=True, platform_profile__workspace__kind="demo",
        ).first()
        if not user:
            raise CommandError("请先由管理员进入演示工作台，确认演示账号有效。")
        if not demo.issue_password(user):
            self.stdout.write("已交付过初始口令，不能重复领取。")
