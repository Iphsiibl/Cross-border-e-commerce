# 本机平台（M1 · V1.1 首个可验收场景）

Django 模块化单体 + Vue 3 / Element Plus 前端 + PostgreSQL，按 ADR-0006 与 ADR-0007 组织。
前端与后端分开开发，构建后同源部署：前端产物放在 `web/dist`，由 Django 在 `/static/` 提供，
接口在 `/api/`，页面与接口同源，不需要跨域配置。

## 目录

| 路径 | 说明 |
| --- | --- |
| `config/` | Django 项目配置、路由与单页应用入口视图 |
| `accounts/` | 本地身份：首次创建管理员、登录会话、身份解析、第三方登录扩展点 |
| `workspaces/` | 工作区与店铺记录 |
| `web/` | Vue 3 + Element Plus 前端（Vite 工程） |
| `requirements*.txt` | Python 依赖清单与锁定版本 |
| `entrypoint.py` | 容器启动入口：先迁移数据库，再交给 gunicorn |

## 已确认口径的落点

- **服务只监听回环地址**：应用只接受 `127.0.0.1`、`localhost`、`[::1]`（`PLATFORM_ALLOWED_HOSTS`）；
  宿主机端口由 Docker Compose 绑定到 `127.0.0.1:8001`。
- **身份只来自服务端会话**：`/api/session` 的角色、工作区、店铺与来源全部从服务端记录解析；
  请求参数里带 `role`、`workspace`、`shop` 一律不生效。
- **口令交给成熟认证组件**：Django 默认哈希器存储不可逆摘要，使用 Django 自带的默认口令校验器，
  本项目不另写强度规则。明文口令不落库、不写日志、不出现在响应。
- **首次创建本地管理员**：数据库唯一闸门保证并发创建只成功一次；已有管理员后再次创建返回 409。
- **本机显式配置**：站点、时区、币种与演示店铺来自环境变量（默认取合成账期 A 的
  `US` / `America/Los_Angeles` / `USD` / `US-01`），不按浏览器语言或地区推断；
  应用不安装 `LocaleMiddleware`。
- **退出后旧会话失效**：退出时服务端会话记录被删除，原会话标识再次访问受保护入口返回 401。
- **第三方登录只预留不启用**：`accounts/providers.py` 提供登记接口，
  `PLATFORM_THIRD_PARTY_LOGIN_ENABLED` 默认关闭，不配置任何外部凭据。
- **M1 不开启真实模型调用**：`PLATFORM_MODEL_ENABLED` 默认关闭。

## 本机开发

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r apps/platform/requirements-dev.txt
.\.venv\Scripts\python.exe apps/platform\manage.py migrate
.\.venv\Scripts\python.exe apps/platform\manage.py runserver 127.0.0.1:8001
```

前端开发服务（只监听回环地址，接口代理到 8001）：

```powershell
Push-Location apps/platform/web
npm install
npm run dev
```

## 一键启动（Docker Compose）

先复制环境变量样例并按本机情况修改（`.env` 不入库）：

```powershell
Copy-Item deploy/compose/.env.example deploy/compose/.env
docker compose -p m1-t601 -f deploy/compose/compose.yaml up -d --build
```

- 应用：<http://127.0.0.1:8001>
- 数据库：127.0.0.1:5433（独立库名与独立角色，不连接任何共享业务库）
- `platform` 网络标记为 `internal`，容器运行时没有任何外网出口。
- 容器名、网络名与卷名都由 Compose 按项目名 `m1-t601` 生成，没有写死名称。

停止并清理：

```powershell
docker compose -p m1-t601 -f deploy/compose/compose.yaml down
```

## 验证命令

```powershell
.\.venv\Scripts\python.exe -m pytest -q tests/platform
.\.venv\Scripts\python.exe -m pytest -q
```
