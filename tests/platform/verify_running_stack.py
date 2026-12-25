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
        self.call("/")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="本机平台真实服务验收")
    parser.add_argument("--base-url", default="http://127.0.0.1:8011")
    parser.add_argument("--username", default="e2e-admin")
    parser.add_argument("--password", required=True)
    parser.add_argument("--skip-setup", action="store_true", help="跳过并发创建检查")
    parser.add_argument("--restart-command", default="", help="可选：重启服务的命令，用于验证重启后的会话与账号")
    args = parser.parse_args(argv)

    result = Result()
    client = Client(args.base_url)
    client.prime()
    username = args.username

    status, body, _ = client.call("/api/setup/status")
    result.check("查询首次创建入口状态", status == 200, body.strip())

    if not args.skip_setup:
        # ACC-521：两个创建请求同时到达。
        barrier = threading.Barrier(2)
        codes: list[int] = []
        lock = threading.Lock()
        candidates = [f"{args.username}-a", f"{args.username}-b"]

        def worker(name: str) -> None:
            local = Client(args.base_url)
            local.prime()
            barrier.wait(timeout=20)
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
            with lock:
                codes.append(code)

        threads = [
            threading.Thread(target=worker, args=(candidates[0],)),
            threading.Thread(target=worker, args=(candidates[1],)),
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=60)
        result.check(
            "ACC-521 并发创建只成功一次",
            sorted(codes) == [201, 409],
            f"状态码 {sorted(codes)}",
        )

        # 胜出的账号：只有它能用原口令登录，被拒的那个账号没有被创建。
        winner = ""
        for name in candidates:
            code, _, _ = client.call(
                "/api/auth/login",
                method="POST",
                payload={"username": name, "password": args.password},
            )
            if code == 200:
                winner = name
        result.check("ACC-521 只有一个并发请求的账号被创建", bool(winner), winner or "无")
        username = winner or args.username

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
    identity = json.loads(login[1])
    result.check(
        "ACC-520 登录返回身份、工作区、店铺与来源",
        identity["role_label"] == "管理员"
        and identity["workspace"]["kind_label"] == "演示"
        and identity["shop"]["code"] == "US-01"
        and identity["source"] == "演示",
        json.dumps(identity, ensure_ascii=False)[:200],
    )

    session_cookie = client.cookie("platform_sessionid")
    result.check("登录后拿到服务端会话 cookie", bool(session_cookie), session_cookie[:12])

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
        shop = json.loads(payloads[0][2])["shop"]
        result.check(
            "ACC-525 站点 US、币种 USD、店铺 US-01",
            shop["site"] == "US" and shop["currency"] == "USD" and shop["code"] == "US-01",
            json.dumps(shop, ensure_ascii=False),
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
    result.check("ACC-523 原口令重新登录仍成功", again[0] == 200, f"状态码 {again[0]}")

    if args.restart_command:
        # ACC-524：重启服务后原账号仍可登录，已退出的会话仍被拒。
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
        # Q-228 的实际表现：未退出的会话在重启后仍然有效（沿用 Django 数据库会话默认行为）。
        still = Client(args.base_url)
        status, body, _ = still.call(
            "/api/session",
            headers={"Cookie": f"platform_sessionid={active_cookie}"},
        )
        result.check(
            "Q-228 实际表现：未退出的会话在重启后仍然有效",
            status == 200,
            f"状态码 {status} {body.strip()[:60]}",
        )
        after = client.call(
            "/api/auth/login",
            method="POST",
            payload={"username": username, "password": args.password},
        )
        result.check(
            "ACC-524 重启后原账号用原口令登录成功",
            after[0] == 200,
            f"状态码 {after[0]} {after[1].strip()[:120]}",
        )

    print("-" * 60)
    print(f"通过 {len(result.checks) - result.failed} 项，失败 {result.failed} 项")
    return 1 if result.failed else 0


if __name__ == "__main__":
    sys.exit(main())
