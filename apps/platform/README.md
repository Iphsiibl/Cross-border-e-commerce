# 博志舸 Bozhige · 本机平台（V1.1 至 V1.6）

Django 模块化单体 + Vue 3 / Element Plus 前端 + PostgreSQL，按 ADR-0006 与 ADR-0007 组织。
前端与后端分开开发，构建后同源部署：前端产物放在 `web/dist`，由 Django 在 `/static/` 提供，
接口在 `/api/`，页面与接口同源，不需要跨域配置。

## 目录

| 路径 | 说明 |
| --- | --- |
| `config/` | Django 项目配置、路由与单页应用入口视图 |
| `accounts/` | 本地身份：首次创建管理员、登录会话、身份解析、第三方登录扩展点 |
| `workspaces/` | 工作区与店铺记录 |
| `workbench/` | 当前店铺的最近复算、待补数据、失败原因与本地通知 |
| `records/` | 单笔复算、版本、操作审计与原有利润桥适配 |
| `imports/` | [合成账期 A、模板与离线文件接口](imports/README.md) |
| `syncjobs/` | 授权同步任务、检查点、后台工作进程与合成回放 |
| `periods/` | 账期快照、结算差异、调查、复核锁定与报表 |
| `domains/` | 店铺岗位、版本冲突校验与操作记录 |
| `sourcing/` | 多仓补货、供应商比选、采购审批和分批收货 |
| `market/`、`campaigns/` | 来源核准、选品评审、广告报表与实验复盘 |
| `care/` | 客服知识、模拟答复、退货、安全复核与合成数据清理 |
| `backup/`、`maintenance/` | 版本化备份、恢复预览和维护操作 |
| `observability/` | 受保护的运维汇总、本地追踪、Jaeger 与回放预算 |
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
- **首次创建本地管理员**：数据库唯一闸门保证并发创建只成功一次；已有本地管理员时一律返回
  409 并说明已存在本地管理员（先判定是否已有管理员，再处理账号重名）；同名重复创建与
  同名并发创建都得到同一个明确结论，且不覆盖原账号标识与口令。
- **本机显式配置**：站点、时区、币种与演示店铺来自环境变量（默认取合成账期 A 的
  `US` / `America/Los_Angeles` / `USD` / `US-01`），不按浏览器语言或地区推断；
  应用不安装 `LocaleMiddleware`。
- **业务工作区取值没有默认值**。按 Q-231，编号、显示名、店铺、站点、时区、币种与来源
  可由管理员首次开通时手动填写，或通过 Compose 传入完整的 `PLATFORM_BUSINESS_*`。
  手动填写的配置独立保存，缺项不会回退到部署参数。选择部署配置时须持续保留该配置。
  演示工作区取值已确认，不受影响。
- **退出后旧会话失效**：退出时服务端会话记录被删除，原会话标识再次访问受保护入口返回 401。
- **服务重启后须重新登录**。容器入口在每次启动时生成会话启动标识，所有 Gunicorn 工作进程共用。
  单独替换工作进程不影响当前会话。重启应用服务后，旧会话及升级前的会话均失效，账号和口令保持不变。
  本机开发服务自行生成启动标识。请勿在配置文件中固定 `PLATFORM_SESSION_BOOT_ID`。
- **第三方登录只预留不启用**：`accounts/providers.py` 提供登记接口，
  `PLATFORM_THIRD_PARTY_LOGIN_ENABLED` 默认关闭，不配置任何外部凭据。
- **M1 不开启真实模型调用**：`PLATFORM_MODEL_ENABLED` 默认关闭。

## 本机开发

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r apps/platform/requirements-dev.txt
.\.venv\Scripts\python.exe apps/platform\manage.py safe_migrate
.\.venv\Scripts\python.exe apps/platform\manage.py runserver 127.0.0.1:8001
```

前端开发服务（只监听回环地址，接口代理到 8001）：

```powershell
Push-Location apps/platform/web
npm install
npm run dev
```

## 本机发布实例

本机并行安装的 V1.6 使用独立项目 `wolin-live`，打开 [本机平台](http://127.0.0.1:8002/)。应用和数据库仅绑定本机回环地址，端口分别为 8002、5434。原项目 `m1-t601` 的容器、数据与账号不共享。下节 8001 端口的标准安装命令不适用于此实例。

在仓库根目录打开 PowerShell。Docker Desktop 重启后，可用以下命令启动已有服务并只读核对运行状态。配置文件由当前 Windows 用户保管，不要将其内容复制到仓库、工单或命令行。

```powershell
$config = Join-Path $env:LOCALAPPDATA 'CrossBorderEcommerce\wolin-live.env'
if (-not (Test-Path -LiteralPath $config)) { throw '缺少原配置，请停止并找回原文件' }
$live = @('compose', '--env-file', $config, '-p', 'wolin-live', '-f', 'deploy/compose/compose.yaml')
docker @live start --wait
.\.venv\Scripts\python.exe tests/platform/verify_release_stack.py --project wolin-live --port 8002
```

首次开通请在受控的个人电脑上操作。若暂不开通且电脑由多人共用，可执行 `docker @live stop`，保留持久卷。请勿使用 `down -v`。启用前保管好配置和备份。升级见[本地备份、恢复和升级](#本地备份恢复和升级)。

1. **先选工作区**。实际录入请选择「业务工作区」和「手动填写」，核对工作区编号、名称、店铺编号、站点、IANA 账期时区、三位大写币种与来源标注。没有真实资料时请保留首次设置页。演示区仅用合成资料，不能把演示身份切换为业务账号。
2. **单独授权**。用新建的管理员登录，进入「账号与授权」创建财务账号并勾选店铺。退出后以财务身份登录，核对当前范围和来源。管理员身份本身不授予店仓、财务或 ERP 权限。
3. **小批核对**。先预览一笔手工复算并对照原始依据，通过后再保存。文件导入从「数据导入」下载模板，填写实际来源和账期，检查字段、币种、单位、原值与重复提示，最后确认导入。按「本地维护」备份，在隔离库演练恢复。未经独立底稿核对，不将回放结果用于实账签认。
4. **外部连接单独验收**。S-002 仅用于模拟 ERP 只读联调。按[联调流程与账号核对脚本](../../docs/development/workflow.md#s-002-模拟-erp-只读联调)核验服务身份、可信授权、店仓和日期。证书、范围或令牌提供者缺失时保留手工与文件流程。运行状态核验不代表外部渠道或真实账期已通过。

开发验证脚本 `tests/platform/verify_business_stack.py` 只允许在专属空白 `m1verify` 实例中运行。七项合成参数见脚本的 `CONFIG`。脚本会建号、保存合成复算并重启，不可在交付实例执行。

## 一键启动（Docker Compose）

首次安装时创建本机配置。已有实例须保留原有密钥、数据库口令及卷，先按下方「本地备份、恢复和升级」在隔离副本验证升级。

```powershell
if (-not (Test-Path -LiteralPath deploy/compose/.env)) {
    Copy-Item -LiteralPath deploy/compose/.env.example -Destination deploy/compose/.env
}
```

在 `deploy/compose/.env` 设置独立的随机应用密钥和数据库口令，启用 `PLATFORM_BACKUP_DIR=/var/lib/platform-backups`。不要将该文件提交到仓库。确认项目名、端口和数据卷属于目标实例，再启动服务。

```powershell
docker compose -p m1-t601 -f deploy/compose/compose.yaml up -d --build
```

- 应用：<http://127.0.0.1:8001>
- 数据库：127.0.0.1:5433（独立库名与独立角色，不连接任何共享业务库）
- 宿主机端口只绑定回环地址：`ports` 写的是 `127.0.0.1:8001:8000` 与 `127.0.0.1:5433:5432`，
  所以外部主机地址连不上这两个端口；容器内 gunicorn 监听 `0.0.0.0:8000`，容器端口映射必须如此。
- 容器名、网络名与卷名都由 Compose 按项目名 `m1-t601` 生成，没有写死名称。

### 首次进入演示工作台

管理员首次打开演示工作台时创建受限身份 `demo-operator`。在演示区切换身份后，审计仍记录实际操作者。
如需单独登录，直接运行开发服务且连接了终端时，初始口令在首次初始化时仅显示一次。
Compose 后台服务没有交互终端，默认禁用该账号的口令登录。首次进入工作台后在本机交互终端运行以下命令启用并领取口令。

```powershell
docker compose -p m1-t601 -f deploy/compose/compose.yaml exec app python manage.py demo_password
```

请勿重定向输出或将口令放入日志。已领取的口令无法再次显示。业务区不提供演示切换。

### 从手工录入到复查

1. 在演示工作台选择 `demo-operator`，或使用有本店授权的财务账号。管理员可配置权限，管理角色本身不授予财务权限。查看者只能查阅已授权记录。
2. 选择 **手工录入**，再选 **载入合成样例 O1** 和 **预览复算**。净销售为 850.00 USD，贡献利润为 300.00 USD，贡献率为 35.29%。已收款 950 USD 对应的 ERP 口径为 530.00 USD。展开两张扣费表可核对履约费和广告费的差别。没有结算输入时保留缺项。
3. 预览不生成记录。保存前填入稳定的来源记录号，样例使用 `O1-001`。点击 **保存记录** 后从 **历史与审计** 核对版本、原始输入、汇率来源与操作人。重复提交相同内容会返回已有记录。
4. 在详情中选择 **修订并复算**，清空汇率来源并预览，确认贡献利润不可用，再保存新版本。补齐来源后再修订，原版保留在历史中。若另一窗口已更新，选择 **读取当前版本** 后再处理。
5. 工作台的两组列表各显示当前店铺最近 10 条符合条件的最新版本。补齐后该笔退出待补列表。重启服务后请重新登录，切换到同一身份与店铺，复查历史和通知已读状态。

记录接口使用同源会话和 CSRF。预览与保存分别向 `/api/records/preview`、`/api/records` 提交含 `shop` 和 `inputs` 的 JSON。修订提交到 `/api/records/<id>/revise`。查询列表与详情必须提供当前 `shop`，列表可用 `order_id`、`as_of`、`status` 过滤。规则版本 `V1.1/FR-091/1` 对应 [FR-091](../../specs/platform/FR-091.yaml) 及其引用的 FR-042～045。

### 关于网络出口

完整的 M1 断网验证见[断网验收](#m1-断网验收)。下面的单容器例子仅核对首次建号与会话，限一次性合成环境。

`platform` 网络是**普通 bridge 网络，不是 `internal`**。原因是实测结论：Docker 不会为
`internal` 网络上的容器建立端口映射（`NetworkSettings.Ports` 为空），发布到 127.0.0.1 的端口
会直接不可用，服务就没法在本机访问了。因此编排网络保留外网出口，**「无外网也能完成全程」
由应用行为保证**，不是由网络隔离保证：

- 应用只在首次创建、登录、退出、读取会话时与本机 PostgreSQL 通信，不发起任何外部请求；
- `tests/platform/test_acc526_offline.py` 在测试中记录 socket 连接目标，断言全过程没有非回环连接；
- 独立断网验证：把同一镜像放到一个 `--internal` 网络里（该网络没有任何外网出口），
  从网络内部驱动完整流程，确认断网状态下首次创建与登录仍能完成：

```powershell
docker network create --internal m1t601-iso-net
docker run -d --name m1t601-iso-db --network m1t601-iso-net `
  -e POSTGRES_DB=iso_db -e POSTGRES_USER=iso_user -e POSTGRES_PASSWORD=iso_synthetic_pw postgres:17-alpine
$deadline = (Get-Date).AddSeconds(60)
do {
  docker exec m1t601-iso-db pg_isready -h 127.0.0.1 -U iso_user -d iso_db
  if ($LASTEXITCODE -eq 0) { break }
  if ((Get-Date) -ge $deadline) { throw '数据库启动超时' }
  Start-Sleep -Seconds 1
} while ($true)
docker run -d --name m1t601-iso-app --network m1t601-iso-net `
  -e PLATFORM_DB_ENGINE=postgresql -e PLATFORM_DB_HOST=m1t601-iso-db -e PLATFORM_DB_PORT=5432 `
  -e PLATFORM_DB_NAME=iso_db -e PLATFORM_DB_USER=iso_user -e PLATFORM_DB_PASSWORD=iso_synthetic_pw `
  -e PLATFORM_SECRET_KEY=iso-synthetic-key -e PLATFORM_ALLOWED_HOSTS=127.0.0.1,localhost,[::1],m1t601-iso-app `
  m1-t601-app
docker run --rm --network m1t601-iso-net `
  -v "${PWD}:/work:ro" m1-t601-app python /work/tests/platform/verify_running_stack.py `
  --base-url http://m1t601-iso-app:8000 --username iso-admin --password Iso-Synthetic-Test-2026
```

清理容器和临时数据库卷后移除网络。

```powershell
docker rm -fv m1t601-iso-app m1t601-iso-db
docker network rm m1t601-iso-net
```

停止并清理：

```powershell
docker compose -p m1-t601 -f deploy/compose/compose.yaml down
```

## 本地备份、恢复和升级

管理员须先在 `deploy/compose/.env` 中显式设置 `PLATFORM_BACKUP_DIR=/var/lib/platform-backups`，
再按上文重建应用容器。这个目录挂载独立命名卷 `backup-data`，与数据库卷和工作树分离。
不指定时手工备份会告警，已有账号的实例遇到待执行迁移会停止。SQLite 开发时使用仓库外已存在、
仅本机管理员可访问的绝对目录，另设独立的 `PLATFORM_SECRET_KEY`。妥善保管密钥，勿随意更换。
备份含明文业务信息，勿提交或公开。不要用 `docker compose down -v` 删除业务实例的持久卷。

1. 用管理员登录，打开「本地维护」，核对位置和版本，创建备份并查看时间、编号、条目数和耗时。
2. 校验目标文件，预览全实例的记录版本、授权和事件数量。停止其他操作后明确确认恢复。
   期间其他请求可能收到 503，稍后重试。失败时保留文件和原库，查看维护事件，排除目录权限或磁盘故障后再试。
3. 恢复后用当前口令重新登录，复核店仓权限、记录笔数、金额和历史。要回到切换前状态，
   对自动生成的恢复前副本重复校验、预览和确认。仅支持同实例、身份相符、版本匹配的恢复。
4. 升级前保留当前应用版本和原库，先在隔离副本演练。容器入口使用 `safe_migrate`，
   已有账号且有迁移时先生成备份。失败时停止升级并保留现场，回到匹配的应用和原库，复核后再开放。
   首次引入维护表时，建表前失败从容器启动错误查看原因。重大批处理须接入 `maintenance.services.before_batch`。

本版支持手工和重大操作前备份，无定时任务和自动清理。建议按日 7 天、按周 4 周、按月 12 个月安排保留，
具体以本机管理员的保留策略为准。详见 [ADR-0008](../../docs/architecture/decisions/0008-local-backup.md)。

## 账期导入与更正

在演示工作区给财务账号授权店铺 US-01，登录该账号后在工作台选择「数据导入」。
可先手录 O1，再按[合成账期 A 文件说明](imports/README.md)选择 2026-11，依次处理订单、
费用、汇率、预期与实际结算。样例只用于 DEMO / US-01。查看者可查授权范围内的历史。
管理员角色本身不授予财务能力。内置演示身份只用于单笔复算与保存。

1. 选择来源、对象、文件和工作表。对应列名，确认主单位或分币。CSV、JSON、XLSX 均可。
   单次上传含 Base64 编码及映射的 JSON 请求受 Django 的 2.5 MiB 限制，超限时拆分文件。
2. 预览原值、标准值、行号和错误。遇到结构错误时下载清单并修正。将手录 O1 与同一订单行
   核对后再确认。换文件、改映射或当前版本变化后重新预览。
3. 按来源、订单和版本回查批次。相同明细再次上传不增加记录。要更正 S3，保留相同来源和
   来源记录号，将金额从 90 改为 100，方向仍为扣。预览后填写更正原因并确认。
   分别按原版和新版筛选导出，历史 90 仍须可查。

首次安装批次模块前先核对备份目录和应用密钥。恢复 V1.1 副本会回到没有导入批次的状态。
要找回回切前已导入的数据，请预览并恢复系统自动生成的恢复前副本。

## 运维和追踪

管理员从工作台打开「运维」，查看资源、数据库状态、复算步骤以及关联日志。可在演示身份下清空
O1 的汇率来源后保存待补记录，再切回管理员查找该笔失败。核对 `calculate` 步骤和 `missing_rate`，
需要深入查看时从该笔链路进入 Jaeger。财务、查看者和匿名直链均无权访问。

应用通过内部网络将按白名单生成的 OTLP/HTTP JSON 发给 OpenTelemetry Collector，
再送往 Jaeger。两者均不发布宿主机端口。仅应用可连接追踪内网和业务网络。
Jaeger 保留内存中的近期链路，容器重建后可能无法打开旧详情。脱敏步骤和关联日志在独立
`trace-data` 卷中，业务审计由 PostgreSQL 单独提交。运维数据不随业务恢复一起回滚。

默认启用。设置 `PLATFORM_TRACE_ENABLED=0` 后重建应用可关闭上报，本地日志仍可查。
故障时检查工作台的运维通知和降级提示。采集容器异常退出最多自动重启 3 次，单次转发失败
不重复投递。达到上限后，修正本地配置，再按所用项目名执行
`docker compose -p m1-t601 -f deploy/compose/compose.yaml up -d collector jaeger`。
随后再发起一次演示预览，核对新链路及降级提示是否消失。恢复监控不要求重启业务服务。

## 验证命令

```powershell
.\.venv\Scripts\python.exe -m pytest -q tests/platform
.\.venv\Scripts\python.exe -m pytest -q
```

对**已启动的实例**做真实服务验收（脚本只依赖标准库，按真实前端方式带 CSRF cookie 与请求头）：

```powershell
.\.venv\Scripts\python.exe tests/platform/verify_running_stack.py `
  --base-url http://127.0.0.1:8001 --username <账号标识> --password <口令> `
  --restart-command "docker compose -p m1-t601 -f deploy/compose/compose.yaml restart app"
```

脚本等待健康检查通过，再访问首页确认 CSRF cookie。首次运行仅使用独立空库和合成口令。

- 未配齐业务配置时，先验证业务创建被拒，再按演示契约核对 DEMO、US-01、US、USD 和演示来源。
  同名并发候选使用传入口令及其追加 `-Alternate` 的版本，重跑需使用实际胜方口令。
- 验证业务工作区时，在启动 Compose 和运行脚本的同一终端显式设置全部七个
  `PLATFORM_BUSINESS_*` 环境变量（见 compose.yaml）。脚本不读取 .env 文件。
  创建的账号标识会追加 `-biz`，创建、登录和各语言会话均按这七项配置核对。
  验证业务场景后另用空库验证演示场景。
- 已有管理员时追加 `--skip-setup`，传入完整账号标识和实际口令，业务账号仍需提供七项配置。
  该模式只查询创建状态，不发起创建请求。空库返回退出码 2，不尝试登录。

演示空库验证覆盖并发创建（同名与异名）、同名重复创建、并发登录、
错口令、未登录直达、请求语言无关性、退出后旧会话失效与重启后表现。
指定 `--restart-command` 后，脚本按 Q-228 验证重启前仍活动的会话和已退出的会话均被拒绝，并核对原口令可重新登录。

## 前端构建

```powershell
Push-Location apps/platform/web
npm ci
npm run build
```

构建会输出 Vite 的体积提示：

```
(!) Some chunks are larger than 500 kB after minification.
```

V1.3 的入口 JS 约 1030 kB，gzip 后约 332 kB。账期、导入、同步和运维页面已有独立分包。
本机服务提供全部静态资源，断网测试会检查外部引用。入口仍超过 Vite 的提示阈值，
后续可评估按需加载 Element Plus 组件对首次加载时间的影响。

## V1.2 订单同步

Compose 在应用健康检查通过后启动独立的 `worker`。在演示区用初始管理员打开「同步任务」，选择 US-01 / REPLAY 和含 2026-11-10 的日期范围，先预览再提交。默认手动，可指定一次到期时间。任务中心可查看失败位置、检查点、已处理数、覆盖类别和追踪号，并按状态暂停、取消、续跑或重试。完成通知只在站内显示。

每个回放场景提供 200 个不同的合成订单。每页 50 条，重复记录按同一任务内的订单号摘要去重。预览只统计第一页。回放既不生成 ERP 映射，也不把覆盖记录计入财务批次。业务区只列出账号和 ERP 同时授权的组合。默认没有本机授权令牌提供者，无法取数时停止。不得把凭据放入 Compose、命令行、表单或数据库。抽样及单店完整账期须另行验证。

在 PostgreSQL 上，`python manage.py sync_worker --once` 每次最多处理一页。队列共用一份领取租约，正常请求间隔至少一秒。任务提交后撤权或批次变化须重新核对。备份会保留任务、事件和检查点，恢复期间阻止新页进入。详见 [ADR-0009](../../docs/architecture/decisions/0009-task-execution.md)。

## V1.2 质量检查与费用复核

导入预检会结合当前授权账期核对文件。财务和查看者可以在「质量中心」按店铺和账期查询缺项、重复、异常、日期不适用及关联失败。检查按原交易日期和账期依据判断，跨月结算保留原始月份。合成账期 A 的 P3 和 S3 缺少费率版本，须保留待核提示。财务可安排一次检查，独立进程在任务到期后重新核对账号、授权和批次版本。

财务可以按店铺和字段登记权威来源。每次保存追加版本。若手录 O1 已关联且费用表尚未导入，先将原费用金额及其凭证录入费用表。另一来源出现不同金额时，在预检中选择「送交复核」。只有同一明细、同币种且有原始依据的行可送审，普通确认不能绕过复核。核对两方来源和金额，填写凭证及结论，再选择保留原值或采纳候选值。采纳追加更正版本，历史数据保持原样。规则变动后重新预检和送审。

## V1.3 账期工作台

财务在已选店铺进入「账期工作台」，选择账期后刷新范围。币种和时区沿用店铺配置，其他原币独立列示。选一个批次版本和带时区的观察截点，截点不得晚于当前时间，也不能早于本次输入的落库时间。运行快照时先固定范围并分配快照号，再读取该版本有效明细。计算失败一起回滚。同店、同账期、同截点及版本重复运行返回原快照，查看者只能浏览授权快照。

在「订单利润」点击 SKU 可查看订单行、历史汇率和扣费表。合计按未舍入的金额计算，缺项只列可算部分。没有已收款时不推算净实收或 ERP 口径。结算按复合键及共同明细号逐行比较，未匹配和缺证据项留待核对。切换「原文件行」核对批次、来源及行号。合成账期 A 先运行初版，再更正 S3 并刷新范围运行新版，旧结果可从历史快照回查。

### 锁期、差异与更正

1. 在「复核与锁定」认领 P3/S3 差异并保存凭证。回到「退款与分摊」分别核查订单归属月和退款发生月。同一笔实际退款在两种视图各出现一次，两个视图不能相加。缺归属时保留未知月份。
2. 对缺少订单行依据的费用，财务可在锁定前填入有凭证支持的分摊金额、依据及调整理由。按原币记录最新分摊额，剩余部分留在未分配。历史调整可回查。金额不会回写原订单利润，系统也不会自行决定实账权重、尾差或成本回转。
3. 核对后确认锁定 T1。更正导入 S3，填明扣款从 90 更正到 100 的凭证。刷新范围生成 T2，确认前版快照号和结算差异归零，再锁定 T2。
4. 重新打开 T1，以 T2 快照号和人工核对意见提交复核。核实凭证后填写关闭意见。更正须来自同店同账期的原明细更正链，关闭后仍显示原差额。遇到操作冲突请刷新进度再核对。

财务可在「历史与导出」下载单张 UTF-8 CSV 或五表 Excel。表中区分未锁定和已锁定，附快照、复核版本与原始引用。超长复核记录在 Excel 中按列延续。查看者仅可浏览。合成实例的重启、导出和恢复验证见 [verify_review_stack.py](../../tests/platform/verify_review_stack.py)，仅限全新独立的 `m1verify` 测试环境。

### 调查取证与运维

财务在「复核与锁定」选择差异，点击「调查取证」。规则模式只查询当前快照中关联的订单、历史汇率及结算行。按原文件行核实金额，依据不足时按取证清单补证。推测与事实分开显示。调查不会认定扣款原因、修改复核状态或向外写入。

管理员在「运维首页」查看最近 50 条可见复算追踪的成功率、各步骤合计耗时及当前范围的同步任务。同步任务按已结束执行页累计耗时，排除排队和暂停时间。「失败」与「未完成」状态均计入失败数。一次复算或单个同步页达到 60 秒会触发观测告警。资源读取失败会显示提示。

本机默认停用模型。离线测试仅注入受控回放，按工作区在追踪卷中累计次数。回放前跨进程预留额度，失败和超时仍计次。禁用、无额度或预算记录不可用时继续规则调查。界面中的回放计数不代表真实模型费用。

### 可选的 DeepSeek 管理员测试

仅在需要实调的本机启用。仓库根目录的 `.env` 需包含 `DEEPSEEK_API_KEY`、`DEEPSEEK_API_BASE=https://api.deepseek.com` 和 `LLM_MODEL=deepseek-flash`。不要提交该文件、打印完整 Compose 配置或把密钥写入前端。请使用没有同名环境变量覆盖的 PowerShell。在本机 `wolin-live` 安装中，从根目录加载或轮换密钥会重建应用容器，请先确认没有正在进行的业务操作。

```powershell
$config = Join-Path $env:LOCALAPPDATA 'CrossBorderEcommerce\wolin-live.env'
$opts = @('compose','--env-file','.env','--env-file',$config,'-p','wolin-live',
          '-f','deploy/compose/compose.yaml','-f','deploy/compose/deepseek.yaml')
docker @opts up -d --no-deps --force-recreate --build --wait app
docker @opts exec -T app python -m observability.deepseek
```

只有应用容器从 `/run/secrets/deepseek_api_key` 读取密钥。最后一行只查本机状态。日常使用根目录启停脚本即可。若使用基础 Compose 文件单独重建应用，密钥挂载将失效。

管理员按[模型连接](../../docs/V1.6使用说明书.md#模型连接)手动测试。受会话和 CSRF 保护的 `/api/operations/model` 用 GET 读状态，POST 须带当前版本，测试还须逐次确认。开关和测试记录保存在追踪卷中，包含工作区、操作者编号、时间、操作、结果和用量，不保存业务内容、密钥或模型原文。部署验证与工作区手动测试分开记录。更换密钥后历史通过记录仍会保留。费用按 [DeepSeek 的计价表](https://api-docs.deepseek.com/zh-cn/quick_start/pricing/)估算，单价变更时需复核。

### M1 断网验收

在仓库根目录运行 `python tests/platform/verify_offline_stack.py`。需有本机 Docker Compose、镜像和构建依赖，首次准备镜像和依赖可能需要联网。脚本不读取项目环境文件，运行时使用随机项目名、空白卷和临时合成账号。应用及后台进程启动前，两张运行网络均设为内部网络，禁止拉取镜像。验收客户端在应用容器内访问回环地址。脚本检查实际网络和端口，依次核对手录、导入、质量检查、合成同步、调查、锁期、更正、复核与运维。重启后逐格对照两版 CSV 和 Excel，回切备份，复查权限与重跑结果。结束时只回收本次验收项目和数据卷。

合成回放无法验证外部 ERP 账期覆盖或真实财务底稿。实账分摊权重、尾差与跨期成本回转仍受 [Q-224](../../docs/requirements/open-questions-v1.3.md) 限制。

## V1.4 供应链

管理员在工作台创建独立账号，绑定同一店铺，再用「业务授权」分配岗位。平台角色不自动授予采购权。变更账号授权后须复核岗位，清空岗位即可撤销。演练用 DEMO 的 US-01 和明确勾选的 CN、OVERSEAS、FBA 三仓。业务区还须同时具有本地和 ERP 对应的店仓授权。

1. 分别使用兼任计划员和采购员的账号、采购经理账号登录。高额采购按提示另设财务审批和负责人。演示身份切换会记录实际操作者，同一人不能代批自己的单。
2. 计划员进入「供应链」加载 100 件演练，或手工录入、导入 JSON。复算并查看各仓、销售窗口和在途抵扣。季节和促销为显式乘数。按报价证据填写四项分数及权重，选择合格供应商后复核计划。
3. 用唯一键创建草稿并提交。审批完成后在原单执行，回执未明只查证。货件逐批登记发运、收货、质检和入库，核对齐全后人工关闭演练单。业务区仅保存本地采购台账。真实入库与异常完结仍受 [Q-225](../../docs/requirements/open-questions-v1.4.md) 限制。

独立新建空白 Compose 实例，项目名须以 `m1verify` 开头，配置备份卷并绑定本机回环端口。用 `python tests/platform/verify_supply_stack.py --project 项目名 --port 应用端口` 验证五路并发与恢复。脚本创建合成账号、重启该实例并回切备份。只用于一次性测试库。

## V1.5 选品与广告

管理员在「业务授权」为同店不同账号分配运营和广告负责人。仅需独立调研或广告分析时无需授仓库权限。

- **选品评审**　美国站、美元。先登记许可及依据，核对用途、字段、期限和频率，再处理文件、手录或离线响应。系统不打开输入链接。拒绝、限流和解析失败保留批次及最近有效日期，管理员可见累计告警。来源评级缺依据、同口径价格冲突时先补证或从「质量中心」复核，再重新调研。历史报告保留原结论。
- **九阶段演练**　五件具名商品无法满足竞争样本门槛。用完整样例对比评分和风险，人工记录决定、上市及复盘。测算价和实绩分开，采纳不生成采购单。
- **广告经营**　按活动、币种和归因窗口分组。总销售只填写同范围、可加且互不重叠的行级数据，不要把全店合计复制到每一行。不明时留空。联查限同一 SKU，利润需完整自然月和同币种，库存取报表最后一日的 FBA 可售量。撤销仓权后无法再读取库存值。
- **实验复盘**　运营登记单变量建议，由另一位广告负责人审批。人工登记实际动作并导入完整观察期报表，无投放日须给出明确零记录。对照停止条件和干扰项决定是否人工回退。平台不写入广告账户。

运行 `python tests/platform/verify_offline_stack.py --operations` 会在 M1 断网验收中加入选品、来源故障、库存联查与广告实验。也可以对专属空白合成库运行 `python tests/platform/verify_market_stack.py --project 项目名 --port 应用端口`。

## V1.6 模拟客服

仅在 DEMO 的 US-01 使用合成内容。[Q-226](../../docs/requirements/open-questions-v1.6.md) 仍待确认，请勿输入真实个人信息。演练使用内置订单和中、英、西语退货问答回放。没有接入真实渠道、模型或外部通知，不会执行退款或停售。

1. 管理员在「业务授权」授予同店账号客服、知识维护和安全负责人岗位。客服可兼任知识维护。需要抽查时，另建平台管理员账号，由其他管理员授予客服管理员岗位。
2. 知识维护人在「模拟客服」的「知识库」载入退货政策样例，保存草稿，核对依据后发布。客服在「模拟客户」提交 O2 外语咨询，核对工单的回复途径和回执。重复同一来信不会再次发送。演练降级时请更换事件编号。回执未知时仅查证，无法确认就转人工。
3. 在「退货与质量」依次登记两件申请和一件实收。未提供退款凭证时退款金额未知。返回「模拟客户」提交发热冒烟样例，由安全负责人在安全队列接收并复核。客服提交复核后才能按条件关闭工单。
4. 客服管理员可紧急停用、按理由抽查对话，或为对话、附件和客服副本分别设置留存天数。默认未配置，零天表示可立即清理。需手工确认清理，受控留存的工单会跳过。受控留存仅适用于在线演练库。系统维护备份始终剔除私有对话、附件、工单备注、退货证据正文和客服副本，回切后不能恢复这些内容。系统保留防重标识与回执，待发送或待重试的消息转人工。

运行 `python tests/platform/verify_offline_stack.py --service` 做断网联验。单独验证客服时，使用专属空白合成库运行 `python tests/platform/verify_care_stack.py --project 项目名 --port 应用端口`。脚本将重启并回切该实例。
