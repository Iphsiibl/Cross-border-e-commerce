"""针对已启动实例的真实服务验收脚本。

只依赖标准库，可对任意本机实例运行：

    python tests/platform/verify_running_stack.py --base-url http://127.0.0.1:8011 \
        --username e2e-admin --password <口令>

默认用于一次性验证环境的合成账号。脚本本身不保存任何口令，也不读取环境文件。
写操作按真实前端的方式带上 CSRF cookie 与 X-CSRFToken 头。
"""

from __future__ import annotations

import argparse
import http.cookiejar
import json
import os
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request

BUSINESS_VALUES = ("DEMO", "US-01", "USD", "America/Los_Angeles", "演示")
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}


class Result:
    def __init__(self) -> None:
        self.checks: list[tuple[str, bool, str]] = []

    def check(self, name: str, ok: bool, detail: str = "") -> None:
        self.checks.append((name, ok, detail))
        print(f"[{'PASS' if ok else 'FAIL'}] {name}" + (f" — {detail}" if detail else ""))

    @property
    def failed(self) -> int:
        return sum(1 for _, ok, _ in self.checks if not ok)


class Client:
    """同源客户端：维护 cookie，写操作带上 CSRF cookie 与请求头。"""

    def __init__(self, base_url: str) -> None:
        self.base_url = base_url.rstrip("/")
        self.jar = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(self.jar)
        )

    def cookie(self, name: str) -> str:
        for cookie in self.jar:
            if cookie.name == name:
                return cookie.value
        return ""

    def call(
        self,
        path: str,
        *,
        method: str = "GET",
        payload: dict | None = None,
        headers: dict | None = None,
    ) -> tuple[int, str, dict]:
        data = json.dumps(payload).encode("utf-8") if payload is not None else None
        req = urllib.request.Request(self.base_url + path, data=data, method=method)
        if payload is not None:
            req.add_header("Content-Type", "application/json")
        if method.upper() not in SAFE_METHODS:
            req.add_header("X-CSRFToken", self.cookie("platform_csrftoken"))
        for key, value in (headers or {}).items():
            req.add_header(key, value)
        try:
            with self.opener.open(req, timeout=30) as response:
                return response.status, response.read().decode("utf-8"), dict(response.headers)
        except urllib.error.HTTPError as exc:
            return exc.code, exc.read().decode("utf-8"), dict(exc.headers)

    def prime(self) -> None:
        """访问一次前端入口，取得 CSRF cookie。"""
        status, _, _ = self.call("/")
        if status != 200 or not self.cookie("platform_csrftoken"):
            raise RuntimeError("前端入口未就绪或缺少 CSRF cookie。")


def wait_for_health(client, attempts: int = 30, delay: float = 1.0) -> bool:
    """等实例就绪再断言。冷启动时未就绪不能当成通过或失败。"""
    for _ in range(max(1, attempts)):
        try:
            status, _, _ = client.call("/api/health")
        except OSError:
            status = 599
        if status == 200:
            return True
        if delay:
            time.sleep(delay)
    return False


def read_identity(body: str) -> dict:
    try:
        payload = json.loads(body)
    except json.JSONDecodeError:
        return {}
    if not isinstance(payload, dict) or not all(
        isinstance(payload.get(key), dict) for key in ("workspace", "shop")
    ):
        return {}
    return payload


def identity_signature(payload: dict) -> tuple:
    """取会话身份的可比部分：账号、角色、工作区、店铺与来源。"""
    workspace = payload.get("workspace") or {}
    shop = payload.get("shop") or {}
    return (
        payload.get("username"),
        payload.get("role"),
        workspace.get("code"),
        shop.get("code"),
        payload.get("source"),
    )


def matches_workspace(identity: dict, business: bool) -> bool:
    workspace = identity.get("workspace") or {}
    shop = identity.get("shop") or {}
    if not business:
        return (
            workspace.get("kind") == "demo"
            and workspace.get("kind_label") == "演示"
            and workspace.get("code") == "DEMO"
            and shop.get("code") == "US-01"
            and shop.get("site") == "US"
            and shop.get("timezone") == "America/Los_Angeles"
            and shop.get("currency") == "USD"
            and identity.get("source") == "演示"
        )
    actual = {
        "WORKSPACE_CODE": workspace.get("code"),
        "WORKSPACE_NAME": workspace.get("display_name"),
        "SHOP_CODE": shop.get("code"),
        "SITE": shop.get("site"),
        "TIMEZONE": shop.get("timezone"),
        "CURRENCY": shop.get("currency"),
        "SOURCE_LABEL": identity.get("source"),
    }
    return (
        workspace.get("kind") == "business"
        and workspace.get("kind_label") == "业务"
        and all(value and value == os.getenv("PLATFORM_BUSINESS_" + key, "").strip()
                for key, value in actual.items())
    )


def matches_identity(identity: dict, username: str, business: bool) -> bool:
    return (
        identity.get("username") == username
        and identity.get("role") == "admin"
        and identity.get("role_label") == "管理员"
        and matches_workspace(identity, business)
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="本机平台真实服务验收")
    parser.add_argument("--base-url", default="http://127.0.0.1:8011")
    parser.add_argument("--username", default="e2e-admin")
    parser.add_argument("--password", required=True)
    parser.add_argument("--skip-setup", action="store_true", help="仅验证已有账号，不发起任何创建请求")
    parser.add_argument("--health-attempts", type=int, default=30, help="等待实例就绪的最大次数")
    parser.add_argument("--restart-command", default="", help="可选：重启服务的命令，用于验证重启后的会话与账号")
    args = parser.parse_args(argv)

    result = Result()
    client = Client(args.base_url)
    username = args.username

    # 冷启动时先等实例就绪，避免把未就绪误判成通过或失败。
    if not wait_for_health(client, attempts=args.health_attempts, delay=1.0):
        print(f"实例在预期时间内没有就绪：{args.base_url}")
        print("未执行任何断言；请先确认服务已启动再复跑。")
        return 2
    print(f"实例已就绪：{args.base_url}")
    try:
        client.prime()
    except (OSError, RuntimeError):
        print("前端入口不可用或缺少 CSRF cookie，停止验证。")
        return 2

    status, body, _ = client.call("/api/setup/status")
    result.check("查询首次创建入口状态", status == 200, body.strip())

    if status != 200:
        return 1
    business_ready = False
    if args.skip_setup:
        if json.loads(body).get("admin_exists") is not True:
            print("跳过创建需要已有管理员，未执行登录验证。")
            return 2
    else:
        # 业务工作区取值未确认（Q-231）：缺配置时创建被拒，不写入默认业务事实。
        # 这项必须在本机还没有管理员时验证，因此放在并发创建之前。
        business = client.call(
            "/api/setup",
            method="POST",
            payload={
                "username": f"{args.username}-biz",
                "password": args.password,
                "workspace_kind": "business",
            },
        )
        business_body = json.loads(business[1]) if business[1].startswith("{") else {}
        business_ready = business[0] == 201
        if business_ready:
            result.check(
                "业务工作区按本机显式配置创建",
                matches_identity(business_body, f"{username}-biz", True),
                json.dumps(business_body.get("workspace", {}), ensure_ascii=False)[:120],
            )
            username = f"{args.username}-biz"
        else:
            result.check(
                "业务工作区缺配置时创建被拒且不写入默认业务事实",
                business[0] == 400 and business_body.get("code") == "workspace_not_configured",
                f"状态码 {business[0]} {business_body.get('code')}",
            )

    if not args.skip_setup and not business_ready:
        # ACC-521：两个创建请求同时到达。
        barrier = threading.Barrier(2)
        outcomes: list[tuple[int, str, str]] = []
        lock = threading.Lock()
        candidates = [args.password, args.password + "-Alternate"]

        def worker(password: str) -> None:
            local = Client(args.base_url)
            local.prime()
            barrier.wait(timeout=20)
            code, body, _ = local.call(
                "/api/setup",
                method="POST",
                payload={"username": username, "password": password, "workspace_kind": "demo"},
            )
            with lock:
                outcomes.append((code, body, password))

        threads = [
            threading.Thread(target=worker, args=(candidates[0],)),
            threading.Thread(target=worker, args=(candidates[1],)),
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=60)
        codes = sorted(code for code, _, _ in outcomes)
        valid = codes == [201, 409] and any(
            code == 409 and json.loads(body).get("code") == "admin_exists"
            for code, body, _ in outcomes
        ) and any(
            code == 201 and matches_identity(read_identity(body), username, False)
            for code, body, _ in outcomes
        )
        result.check(
            "ACC-521 同名并发创建只成功一次",
            valid,
            f"状态码 {codes}",
        )
        if not valid:
            return 1

        for status, _, password in outcomes:
            probe = Client(args.base_url)
            probe.prime()
            code, body, _ = probe.call(
                "/api/auth/login",
                method="POST",
                payload={"username": username, "password": password},
            )
            if status == 201:
                args.password = password
                result.check("ACC-521 胜方口令登录成功",
                             code == 200 and matches_identity(read_identity(body), username, False),
                             f"状态码 {code}")
            else:
                rejected_password = password
                result.check("ACC-521 败方口令被拒且无会话",
                             code == 401 and not probe.cookie("platform_sessionid"),
                             f"状态码 {code}")

        # ACC-521：同名重复创建必须明确说明已有本地管理员，且不覆盖原账号。
        same = client.call(
            "/api/setup",
            method="POST",
            payload={
                "username": username,
                "password": rejected_password,
                "workspace_kind": "demo",
            },
        )
        same_body = json.loads(same[1]) if same[1].startswith("{") else {}
        result.check(
            "ACC-521 同名重复创建被拒且说明已有管理员",
            same[0] == 409 and same_body.get("code") == "admin_exists",
            f"状态码 {same[0]} {same_body.get('code')} {same_body.get('detail', '')[:60]}",
        )
        relogin = client.call(
            "/api/auth/login",
            method="POST",
            payload={"username": username, "password": args.password},
        )
        result.check(
            "ACC-521 同名重复创建后原账号口令不变",
            relogin[0] == 200 and matches_identity(read_identity(relogin[1]), username, False),
            f"状态码 {relogin[0]}",
        )

        # ACC-521：已有管理员后，异名并发创建同样被拒，不会建出第二个账号。
        other_codes: list[int] = []
        other_barrier = threading.Barrier(2)
        other_lock = threading.Lock()

        def other_worker(name: str) -> None:
            local = Client(args.base_url)
            local.prime()
            other_barrier.wait(timeout=20)
            try:
                code, _, _ = local.call(
                    "/api/setup",
                    method="POST",
                    payload={
                        "username": name,
                        "password": args.password,
                        "workspace_kind": "demo",
                    },
                )
            except urllib.error.HTTPError as exc:
                code = exc.code
            with other_lock:
                other_codes.append(code)

        other_threads = [
            threading.Thread(target=other_worker, args=(f"{args.username}-a",)),
            threading.Thread(target=other_worker, args=(f"{args.username}-b",)),
        ]
        for thread in other_threads:
            thread.start()
        for thread in other_threads:
            thread.join(timeout=60)
        result.check(
            "ACC-521 已有管理员后异名并发创建都被拒",
            sorted(other_codes) == [409, 409],
            f"状态码 {sorted(other_codes)}",
        )
        for name in (f"{args.username}-a", f"{args.username}-b"):
            code, _, _ = client.call(
                "/api/auth/login",
                method="POST",
                payload={"username": name, "password": args.password},
            )
            result.check(
                f"ACC-521 异名候选账号 {name} 未被创建",
                code == 401,
                f"登录状态码 {code}",
            )

    if not args.skip_setup:
        # ACC-521：已有管理员后，异名创建同样被拒，不会建出第二个账号。
        other = client.call(
            "/api/setup",
            method="POST",
            payload={
                "username": f"{args.username}-other",
                "password": args.password,
                "workspace_kind": "demo",
            },
        )
        other_body = json.loads(other[1]) if other[1].startswith("{") else {}
        result.check(
            "ACC-521 已有管理员后异名创建也被拒",
            other[0] == 409 and other_body.get("code") == "admin_exists",
            f"状态码 {other[0]} {other_body.get('code')}",
        )

    # 并发登录：两个登录请求都成功且得到同一身份；不产生第二个账号。
    # 不对「同一时刻只有一个活动会话」设规则。
    login_barrier = threading.Barrier(2)
    login_results: list[tuple[int, str]] = []
    login_lock = threading.Lock()

    def login_worker() -> None:
        local = Client(args.base_url)
        local.prime()
        login_barrier.wait(timeout=20)
        try:
            code, body, _ = local.call(
                "/api/auth/login",
                method="POST",
                payload={"username": username, "password": args.password},
            )
        except urllib.error.HTTPError as exc:
            code, body = exc.code, exc.read().decode("utf-8")
        with login_lock:
            login_results.append((code, body))

    login_threads = [threading.Thread(target=login_worker) for _ in range(2)]
    for thread in login_threads:
        thread.start()
    for thread in login_threads:
        thread.join(timeout=60)
    result.check(
        "并发登录两个请求都成功",
        sorted(code for code, _ in login_results) == [200, 200],
        f"状态码 {sorted(code for code, _ in login_results)}",
    )
    signatures = {
        identity_signature(read_identity(body))
        for code, body in login_results
        if code == 200 and body.startswith("{")
    }
    result.check(
        "并发登录得到同一身份",
        len(signatures) == 1,
        str(signatures),
    )
    if not args.skip_setup:
        after_login = client.call(
            "/api/setup",
            method="POST",
            payload={
                "username": f"{args.username}-after-login",
                "password": args.password,
                "workspace_kind": "demo",
            },
        )
        result.check(
            "并发登录后仍只有一个管理员",
            after_login[0] == 409,
            f"状态码 {after_login[0]}",
        )

    # ACC-522：错口令被拒且不建立会话。
    wrong = client.call(
        "/api/auth/login",
        method="POST",
        payload={"username": username, "password": "Wrong-Password-2026"},
    )
    result.check("ACC-522 错口令登录被拒", wrong[0] == 401, f"状态码 {wrong[0]}")
    result.check(
        "ACC-522 错口令响应不含业务取值",
        not any(value in wrong[1] for value in BUSINESS_VALUES),
        wrong[1].strip()[:120],
    )

    # ACC-522：未登录访问受保护入口被拒。
    anon = Client(args.base_url)
    status, body, _ = anon.call("/api/session")
    result.check("ACC-522 未登录访问受保护入口被拒", status == 401, f"状态码 {status}")
    result.check(
        "ACC-522 拒绝响应不返回工作区、店铺或汇总",
        not any(value in body for value in BUSINESS_VALUES),
        body.strip()[:120],
    )

    # ACC-520：登录并读取身份。
    login = client.call(
        "/api/auth/login",
        method="POST",
        payload={"username": username, "password": args.password},
    )
    result.check("ACC-520 登录成功", login[0] == 200, login[1].strip()[:160])
    if login[0] != 200:
        print(f"登录响应：{login[1][:400]}")
        print("-" * 60)
        print(f"通过 {len(result.checks) - result.failed} 项，失败 {result.failed} 项")
        return 1
    identity = read_identity(login[1])
    if args.skip_setup:
        business_ready = identity.get("workspace", {}).get("kind") == "business"
    result.check(
        "ACC-520 登录返回身份、工作区、店铺与来源",
        matches_identity(identity, username, business_ready)
        and all(code == 200 and read_identity(body) == identity for code, body in login_results),
        json.dumps(identity, ensure_ascii=False)[:200],
    )

    session_cookie = client.cookie("platform_sessionid")
    result.check("登录后拿到服务端会话 cookie", bool(session_cookie))

    # ACC-525：请求语言不改变站点、币种与店铺。
    payloads = []
    for language in ("zh-CN", "en-US", "de-DE"):
        code, body, _ = client.call("/api/session", headers={"Accept-Language": language})
        payloads.append((language, code, body))
    result.check(
        "ACC-525 不同请求语言返回相同站点、币种与店铺",
        len({body for _, _, body in payloads}) == 1
        and all(code == 200 for _, code, _ in payloads),
        " / ".join(f"{lang}:{code}" for lang, code, _ in payloads),
    )
    if payloads:
        result.check(
            "ACC-525 会话符合业务显式配置" if business_ready else "ACC-525 站点 US、币种 USD、店铺 US-01",
            all(code == 200 and read_identity(body) == identity
                and matches_workspace(identity, business_ready)
                for _, code, body in payloads),
        )

    # ACC-523：退出后旧会话标识被拒，账号仍可用原口令登录。
    logout = client.call("/api/auth/logout", method="POST")
    result.check("ACC-523 退出成功", logout[0] == 200, logout[1].strip())
    stale = Client(args.base_url)
    status, body, _ = stale.call(
        "/api/session",
        headers={"Cookie": f"platform_sessionid={session_cookie}"},
    )
    result.check(
        "ACC-523 旧会话标识再次访问受保护入口被拒",
        status == 401,
        f"状态码 {status} {body.strip()[:80]}",
    )
    again = client.call(
        "/api/auth/login",
        method="POST",
        payload={"username": username, "password": args.password},
    )
    result.check("ACC-523 原口令重新登录且身份不变",
                 again[0] == 200 and read_identity(again[1]) == identity, f"状态码 {again[0]}")

    if args.restart_command:
        # ACC-524：重启服务后原账号仍可登录，已退出及活动会话均被拒。
        active_cookie = client.cookie("platform_sessionid")
        completed = subprocess.run(
            args.restart_command,
            shell=True,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        result.check(
            "ACC-524 执行重启命令",
            completed.returncode == 0,
            (completed.stderr or completed.stdout).strip()[-160:],
        )
        for _ in range(30):
            try:
                probe = client.call("/api/health")
                if probe[0] == 200:
                    break
            except OSError:
                pass
            time.sleep(1)
        stale_after = Client(args.base_url)
        status, body, _ = stale_after.call(
            "/api/session",
            headers={"Cookie": f"platform_sessionid={session_cookie}"},
        )
        result.check(
            "ACC-524 重启后已退出会话的标识仍被拒",
            status == 401,
            f"状态码 {status} {body.strip()[:80]}",
        )
        still = Client(args.base_url)
        status, body, _ = still.call(
            "/api/session",
            headers={"Cookie": f"platform_sessionid={active_cookie}"},
        )
        try:
            rejection = json.loads(body)
        except json.JSONDecodeError:
            rejection = None
        result.check(
            "ACC-524 重启前仍活动的会话被拒并要求重新登录",
            bool(active_cookie) and status == 401 and isinstance(rejection, dict)
            and rejection.get("code") == "authentication_required"
            and isinstance(rejection.get("detail"), str) and "请先登录" in rejection["detail"],
            f"状态码 {status}",
        )
        after = client.call(
            "/api/auth/login",
            method="POST",
            payload={"username": username, "password": args.password},
        )
        result.check(
            "ACC-524 重启后原账号用原口令登录成功",
            after[0] == 200 and bool(identity) and read_identity(after[1]) == identity,
            f"状态码 {after[0]} {after[1].strip()[:120]}",
        )

    print("-" * 60)
    print(f"通过 {len(result.checks) - result.failed} 项，失败 {result.failed} 项")
    return 1 if result.failed else 0


if __name__ == "__main__":
    sys.exit(main())
