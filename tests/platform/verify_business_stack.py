"""仅验收全新 m1verify 本机 Compose 业务实例，会注册合成账号并重启应用。

启动前在临时项目中显式配置下方 CONFIG 七项。无需 ERP 授权或演示工作区。
python tests/platform/verify_business_stack.py --project m1verifybusinessagent --port 36554
"""
import argparse
import re
import secrets
import subprocess

from verify_record_stack import call
from verify_running_stack import Client, wait_for_health


WORKSPACE = "VERIFY-BIZ"
SHOP = "VERIFY-US"
SOURCE = "Synthetic-Business"
CONFIG = {
    "PLATFORM_BUSINESS_WORKSPACE_CODE": WORKSPACE,
    "PLATFORM_BUSINESS_WORKSPACE_NAME": "Verification-Business",
    "PLATFORM_BUSINESS_SHOP_CODE": SHOP,
    "PLATFORM_BUSINESS_SITE": "US",
    "PLATFORM_BUSINESS_TIMEZONE": "America/New_York",
    "PLATFORM_BUSINESS_CURRENCY": "USD",
    "PLATFORM_BUSINESS_SOURCE_LABEL": SOURCE,
}


def docker(*args):
    return subprocess.check_output(["docker", *args], text=True, timeout=90).strip()


def identity(data, username, role):
    workspace, shop = data["workspace"], data["shop"]
    assert data["username"] == data["actor"] == username
    assert data["role"] == role and data["roles"] == [role]
    assert data["can_switch"] is False and data["source"] == SOURCE
    assert workspace["kind"] == "business" and workspace["code"] == WORKSPACE
    assert workspace["display_name"] == CONFIG["PLATFORM_BUSINESS_WORKSPACE_NAME"]
    assert shop["code"] == SHOP and shop["site"] == "US"
    assert shop["timezone"] == CONFIG["PLATFORM_BUSINESS_TIMEZONE"] and shop["currency"] == "USD"


def denied(client, path, payload=None):
    _, error = call(client, path, payload, (403,))
    assert set(error) == {"code", "detail"} and error["code"] and error["detail"]


def boundaries(admin, finance):
    for client in (admin, finance):
        denied(client, "demo/identities")
        denied(client, "demo/identity", {"username": "demo-operator"})
        denied(client, "workspaces/DEMO/shops")
        workspaces = call(client, "workspaces")[1]
        assert workspaces["total"] == 1 and workspaces["items"][0]["code"] == WORKSPACE
    denied(finance, "records?shop=US-01")
    denied(finance, f"imports/sample?shop={SHOP}&kind=orders&fmt=csv")
    denied(finance, "sync/jobs")
    for source, shop, warehouse in (("erp", SHOP, "CN"), ("replay", "US-01", "REPLAY")):
        denied(admin, "sync/preview", dict(source=source, shop=shop, warehouse=warehouse,
                                            start="2026-11-10", end="2026-11-10"))
    sync = call(admin, "sync/jobs")[1]
    assert not sync["shops"] and not sync["jobs"]
    identity(call(admin, "session")[1], "biz-owner", "admin")
    identity(call(finance, "session")[1], "biz-finance", "finance")


def verify(project, port):
    if not __debug__ or not re.fullmatch("m1verify[a-z0-9]+", project) or not 1 <= port <= 65535:
        raise ValueError("仅支持启用断言的独立 m1verify 项目与有效端口。")
    container = project + "-app-1"
    if docker("port", container, "8000/tcp") != f"127.0.0.1:{port}":
        raise RuntimeError("本机容器端口与项目不一致。")
    if docker("exec", container, "printenv", *CONFIG).splitlines() != list(CONFIG.values()):
        raise RuntimeError("业务工作区不是指定的合成配置。")
    url = f"http://127.0.0.1:{port}"
    setup = Client(url)
    if not wait_for_health(setup):
        raise RuntimeError("测试应用未就绪。")
    setup.prime()
    status = call(setup, "setup/status")[1]
    if status.get("admin_exists") is not False or status.get("setup_required") is not True:
        raise RuntimeError("仅可在未初始化的独立测试库中运行。")

    credentials = {role: dict(username=name, password="B!" + secrets.token_urlsafe(26))
                   for role, name in (("admin", "biz-owner"), ("finance", "biz-finance"))}

    def login(role):
        client = Client(url)
        client.prime()
        data = call(client, "auth/login", credentials[role])[1]
        identity(data, credentials[role]["username"], role)
        return client

    call(setup, "setup", dict(credentials["admin"], workspace_kind="business"), (201,))
    admin = login("admin")
    call(admin, "accounts", dict(credentials["finance"], workspace_code=WORKSPACE,
                                  role="finance", shop_codes=[SHOP]), (201,))
    finance = login("finance")
    boundaries(admin, finance)
    print("PASS 业务工作区建号授权、演示身份及跨区拒绝、ERP 未授权且无同步任务")
    inputs = dict(order_id="BIZ-100", sku="VERIFY-1", source_id="BIZ-100-1", as_of="2026-11-10",
                  sales="100", discount="0", received="100", refund="0", cost="40",
                  cost_currency="USD", platform_fee="10", fulfillment_fee="5", ad_fee="5")
    request = dict(shop=SHOP, inputs=inputs)
    history = f"records?shop={SHOP}"
    denied(finance, "records", dict(request, shop="US-01"))
    result = call(finance, "records/preview", request)[1]["result"]
    assert result["contribution_profit"] == "40.00"
    assert call(finance, history)[1]["total"] == 0
    saved = call(finance, "records", request, (201,))[1]
    assert saved["workspace"] == WORKSPACE and saved["shop"] == SHOP and saved["source"] == SOURCE
    assert saved["status"] == "已保存" and saved["inputs"] == inputs and saved["result"] == result
    assert saved["event"]["success"] and saved["event"]["actor"] == "biz-finance"
    assert call(finance, "records", request)[1] == saved
    print("PASS 手工预览不落库、贡献利润 40.00 USD、显式保存与同源防重")

    docker("restart", container)
    assert wait_for_health(setup)
    for client in (admin, finance):
        call(client, "session", expected=(401,))
    admin, finance = login("admin"), login("finance")
    boundaries(admin, finance)
    assert call(finance, history)[1]["total"] == 1
    assert call(finance, f"records/{saved['id']}?shop={SHOP}")[1] == saved
    assert call(finance, "records/preview", request)[1]["result"] == result
    print("PASS 重启两会话失效，重登后业务权限、原记录、审计及复算一致")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", required=True)
    parser.add_argument("--port", type=int, required=True)
    args = parser.parse_args()
    verify(args.project, args.port)
