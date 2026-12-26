"""启停本机已安装的 wolin-live。仅使用标准库，不创建容器、配置或卷。"""
from __future__ import annotations

import argparse
from contextlib import contextmanager
from http.client import HTTPConnection, HTTPException
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import webbrowser

COMPOSE = Path(__file__).resolve().with_name("compose.yaml")
URL = "http://127.0.0.1:8002/"
SERVICES = {"app", "db", "worker", "collector", "jaeger"}
STOPPED = {"exited", "created"}


class ControlError(Exception):
    pass


@contextmanager
def exclusive(config):
    # 系统在进程退出时释放锁，即使控制台被提前关闭也不会留下失效锁。
    with config.with_suffix(".lock").open("a+b") as lock:
        lock.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise ControlError("另一个窗口正在启停平台，请等它完成。") from exc
        yield


def docker(*args, timeout=30):
    # 固定 Docker Desktop 本地上下文，禁止误操作当前选中的远程环境。
    command = ["docker", "--context", "desktop-linux", *args]
    result = subprocess.run(command, capture_output=True, timeout=timeout, check=True)
    return result.stdout.decode("utf-8", errors="replace").strip()


def read_local(path):
    conn = HTTPConnection("127.0.0.1", 8002, timeout=8)
    try:
        conn.request("GET", path)
        reply = conn.getresponse()
        if reply.status == 200:
            return reply.read(8192)
    except (OSError, HTTPException):
        pass
    finally:
        conn.close()
    return b""


def check_ready():
    try:
        health = json.loads(read_local("/api/health"))
    except ValueError:
        health = None
    if health != {"status": "ok", "service": "platform"}:
        raise ControlError("后端健康检查未通过，请检查 Docker Desktop 中的 app 和 db。")
    html = read_local("/") or b""
    script = re.search(rb'src="(/static/assets/index-[\w-]+\.js)"', html)
    if b'id="app"' not in html or not script or not read_local(script[1].decode("ascii")):
        raise ControlError("前端页面或脚本不可用，请检查当前版本的应用镜像。")


def open_page(url):
    if not webbrowser.open(url):
        print("没有找到默认浏览器，请手动打开上面的网址。")


def control(action, config, *, browser=True):
    if action not in ("start", "stop"):
        raise ControlError("仅支持 start 和 stop。")
    if not config.is_file() or not COMPOSE.is_file():
        raise ControlError("缺少原有 wolin-live.env 或 compose.yaml，请核对安装目录和 Windows 用户。")
    prefix = ("compose", "--env-file", str(config), "-p", "wolin-live", "-f", str(COMPOSE))

    def states():
        rows = docker(*prefix, "ps", "--all", "--format", "{{.Service}} {{.State}}").splitlines()
        entries = [row.split() for row in rows]
        if (len(entries) != len(SERVICES) or any(len(r) != 2 for r in entries)
                or {r[0] for r in entries} != SERVICES):
            raise ControlError("未找到完整的 wolin-live 五服务实例，请核对安装情况。")
        return set(dict(entries).values())

    with exclusive(config):
        try:
            docker("info", "--format", "{{.ServerVersion}}", timeout=10)
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired):
            if action == "stop":
                raise ControlError("Docker 未响应，无法确认停止状态。请检查 Docker Desktop。") from None
            print("正在启动 Docker Desktop，请稍候…", flush=True)
            docker("desktop", "start", "--timeout", "120", timeout=135)

        current = states()
        if action == "stop":
            if not current <= STOPPED:
                print("正在停止前后端和配套服务，请保持窗口打开…", flush=True)
                docker(*prefix, "stop", timeout=120)
            if not states() <= STOPPED:
                raise ControlError("仍有服务未停止，请查看 Docker Desktop 中的 wolin-live。")
            print("平台已停止。账号、数据库和备份卷均保留。")
            return

        print("正在启动平台并检查前后端…", flush=True)
        docker(*prefix, "start", "--wait", "--wait-timeout", "120", timeout=140)
        if states() != {"running"} or docker(*prefix, "port", "app", "8000") != "127.0.0.1:8002":
            raise ControlError("服务状态异常或端口不匹配，请检查 wolin-live 和本机 8002 端口。")
        check_ready()
        print("平台已就绪  " + URL, flush=True)
        if browser:
            open_page(URL)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["start", "stop"])
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()
    try:
        config = Path(os.environ["LOCALAPPDATA"]) / "CrossBorderEcommerce" / "wolin-live.env"
        control(args.action, config, browser=not args.no_browser)
    except ControlError as exc:
        print(str(exc))
    except subprocess.TimeoutExpired:
        print("等待服务超时，请检查 Docker Desktop 的运行状态后重试。")
    except subprocess.CalledProcessError:
        print("Docker 操作未完成，请检查 Docker Desktop、端口占用和 wolin-live 容器状态。")
    except (OSError, KeyError):
        print("请使用安装平台的 Windows 用户，检查 Docker Desktop 和本地配置的访问权限。")
    else:
        return 0
    return 1


if __name__ == "__main__":
    sys.exit(main())
