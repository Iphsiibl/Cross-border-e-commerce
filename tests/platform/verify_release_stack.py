"""只读核验本机发布实例。用法 python tests/platform/verify_release_stack.py --project 名称 [--port 8001]。

按 Compose 标签检查正在使用的容器，不加载 Compose 配置或环境文件。只打印固定检查项，
不打印命令输出、错误原文、网络地址、挂载源路径、账号信息或业务数据。
"""
import argparse
from http.client import HTTPConnection, HTTPException
import json
import re
import subprocess
import sys


NETWORKS = {"app": {"platform", "monitoring"}, "db": {"platform"}, "worker": {"platform"},
            "collector": {"monitoring"}, "jaeger": {"monitoring"}}
PORTS = {"app": "8000/tcp", "db": "5432/tcp"}
VOLUMES = {"app": {"backup-data": "/var/lib/platform-backups", "trace-data": "/var/lib/platform-traces"},
           "db": {"db-data": "/var/lib/postgresql/data"}}
# 只取必要元数据。模板在 Docker CLI 内比较命令，不把环境、进程参数或健康日志传回脚本。
CONTAINER = (
    '{"service":{{json (index .Config.Labels "com.docker.compose.service")}},'
    '"status":{{json .State.Status}},"health":{{with index .State "Health"}}{{json .Status}}{{else}}""{{end}},'
    '"worker":{{eq (json .Config.Cmd) `["python","manage.py","sync_worker"]`}},'
    '"ports":{{json .NetworkSettings.Ports}},'
    '"networks":[null{{range $k,$v := .NetworkSettings.Networks}},{{json $k}}{{end}}],'
    '"mounts":[null{{range .Mounts}}{{if eq .Type "volume"}},'
    '[{{json .Type}},{{json .Name}},{{json .Destination}},{{json .RW}}]{{end}}{{end}}]}'
)
MONITOR = '{"internal":{{json .Internal}},"members":[null{{range $k,$v := .Containers}},{{json $k}}{{end}}]}'

# 用容器自己的 Django 配置检查版本、迁移图与实际连接。禁止创建迁移记录或执行迁移。
RUNTIME = """
import os, json, socket, http.client
os.environ['DJANGO_SETTINGS_MODULE'] = 'config.settings'
import django
django.setup()
from django.conf import settings
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from backup.archive import versions
v = versions()
if connection.vendor != 'postgresql':
    raise SystemExit(1)
executor = MigrationExecutor(connection)
executor.loader.check_consistent_history(connection)
ok = not executor.migration_plan(executor.loader.graph.leaf_nodes())
collector = jaeger = False
try:
    with socket.create_connection(('collector', 4318), timeout=3):
        collector = True
except OSError:
    pass
try:
    client = http.client.HTTPConnection('jaeger', 16686, timeout=3)
    client.request('GET', '/operations/jaeger/api/v3/services')
    jaeger = client.getresponse().status == 200
    client.close()
except (OSError, http.client.HTTPException):
    pass
directory = settings.PLATFORM_BACKUP_DIR
backup = directory == '/var/lib/platform-backups' and os.path.isdir(directory) and os.access(directory, os.W_OK)
print(json.dumps(dict(app=v['app'], spec=v['spec'], migrations=ok, backup=backup, collector=collector, jaeger=jaeger)))
"""


class Failed(Exception):
    """仅接收固定诊断提示。"""


class Arguments(argparse.ArgumentParser):
    def error(self, message):
        raise Failed("请提供 --project 项目名和可选的 --port 应用端口。")


def require(condition, message):
    if not condition:
        raise Failed(message)


def _docker(*args):
    result = subprocess.run(["docker", *args], capture_output=True, text=True, encoding="utf-8", timeout=25)
    require(result.returncode == 0, "Docker 只读查询失败，请核对服务、访问权限和数据库连接。")
    return result.stdout.strip()


def _health(port):
    client = HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        client.request("GET", "/api/health")
        response = client.getresponse()
        data = response.read(1025)
        return (response.status == 200 and len(data) <= 1024
                and json.loads(data) == {"status": "ok", "service": "platform"})
    except (OSError, HTTPException, ValueError):
        return False
    finally:
        client.close()


def _check_container(project, name, item):
    require(item["status"] == "running", f"{name} 未运行。")
    require(item["health"] == "healthy" or (name not in PORTS and item["health"] == ""),
            f"{name} 健康检查缺失或未通过。")
    if name == "worker":
        require(item["worker"] is True, "worker 未运行指定的后台任务命令。")
    networks = {project + "_" + n for n in NETWORKS[name]}
    require(set(filter(None, item["networks"])) == networks, f"{name} 网络范围不符合部署要求。")
    for volume, target in VOLUMES.get(name, {}).items():
        expected = ["volume", project + "_" + volume, target, True]
        require(expected in item["mounts"], f"{name} 缺少可写持久卷 {volume}。")
    # EXPOSE 没有宿主机绑定时 Docker 返回 null，不能误判为对外发布。
    published = {key: values for key, values in item["ports"].items() if values}
    require(set(published) == ({PORTS[name]} if name in PORTS else set()), f"{name} 端口映射缺失或多余。")
    if name in PORTS:
        bindings = published[PORTS[name]]
        require(len(bindings) == 1 and bindings[0]["HostIp"] == "127.0.0.1", f"{name} 端口未限制在本机回环。")
        port = int(bindings[0]["HostPort"])
        require(0 < port <= 65535, f"{name} 宿主端口无效。")
        return port


def verify(project, port=None):
    require(re.fullmatch("[a-z0-9][a-z0-9_-]*", project), "Compose 项目名无效。")
    ids = _docker("ps", "--all", "--no-trunc", "--filter", "label=com.docker.compose.project=" + project,
                  "--format", "{{.ID}}").splitlines()
    require(len(ids) == len(NETWORKS) and all(re.fullmatch("[0-9a-f]{64}", i) for i in ids),
            "指定项目必须恰有 app、db、worker、collector、jaeger 五个容器。")
    services, ports = {}, {}
    for cid in ids:
        item = json.loads(_docker("container", "inspect", "--format", CONTAINER, cid))
        name = item["service"]
        require(name in NETWORKS and name not in services, "项目服务重复或不在部署清单。")
        services[name] = cid
        ports[name] = _check_container(project, name, item)

    monitor = json.loads(_docker("network", "inspect", "--format", MONITOR, project + "_monitoring"))
    expected = {services[n] for n in ("app", "collector", "jaeger")}
    require(monitor["internal"] is True and set(filter(None, monitor["members"])) == expected,
            "监控网络未隔离或存在未授权成员。")
    require(port is None or port == ports["app"], "应用端口与指定值不符。")
    require(_health(ports["app"]), "应用健康接口未返回预期结果。")
    runtime = json.loads(_docker("exec", "-e", "PGOPTIONS=-c default_transaction_read_only=on",
                                 services["app"], "python", "-B", "-c", RUNTIME))
    require(runtime["app"] == "V1.6/T-931" and runtime["spec"] == "FR-100/1", "应用或规格版本不匹配。")
    for name, label in (("migrations", "数据库迁移"), ("backup", "备份目录"),
                        ("jaeger", "Jaeger 查询接口"), ("collector", "Collector 接收端口")):
        require(runtime[name] is True, label + "核验未通过。")


def main(argv=None):
    parser = Arguments(description="只读核验本机发布实例。", allow_abbrev=False)
    parser.add_argument("--project", required=True)
    parser.add_argument("--port", type=int)
    try:
        args = parser.parse_args(argv)
        verify(args.project, args.port)
    except SystemExit as exc:
        return exc.code
    except Failed as exc:
        print("FAIL", exc, file=sys.stderr)
        return 1
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, IndexError, TypeError, AttributeError):
        print("FAIL 运行状态查询失败、超时或返回结构不完整。", file=sys.stderr)
        return 1
    print("PASS 五服务运行、回环端口、监控隔离与探活、持久卷、健康接口、V1.6/T-931 和数据库迁移")
    return 0


if __name__ == "__main__":
    sys.exit(main())
