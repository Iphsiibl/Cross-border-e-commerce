# 成熟开源项目评估与取舍

[路线图](README.md) · 2026-12-25 调研 · 架构评审输入

**已确认的平台**　按 [ADR-0006](../../architecture/decisions/0006-platform.md) 使用 Django、Vue 3、Element Plus 与 PostgreSQL。按 [ADR-0007](../../architecture/decisions/0007-orchestration.md) 保留函数编排和可切换的云端模型接口。小规模 CSV 和 JSON 先用标准库。其余组件按具体验收问题评估。

## 如何看这份比较

- 下表项目名链接指向上游项目、许可文件或发行元数据。核对官方 GitHub 仓库许可证标识、归档标记和推送时间，混合许可项目另查许可正文。日期为 2026 年的仓库推送月日，均未标归档。openpyxl 用 PyPI 发行日期，不能据此推定停止维护。推送活动不代表稳定发行或安全支持承诺。
- Windows、中文、资源和迁移列为集成评估，尚未安装实测。轻指进程内或本地静态资源，中指额外服务或较大批处理开销，重指多服务或模型资源。所有方案以依赖与必要资源预先备齐后可断网演练为准。中文数据往返和中文界面翻译分别验收。
- 许可证列用于筛选。锁版本时核对对应标签的许可、第三方依赖和分发材料。BSD、MIT、Apache 和 PostgreSQL 类组件按各自文本保留声明，涉及 GPL、LGPL、AGPL、企业版、模型权重或再分发时单独审查。需要额外商用授权的功能本期不采用。

## M1 通用能力

| 项目与活动 | 许可 | Windows 本机、离线与中文 | 接入、替换方式与建议 |
| --- | --- | --- | --- |
| [Django](https://github.com/django/django) 12-22 | BSD-3-Clause | 轻，Python 本机服务，可本地化管理页 | **已选** 登录、权限、迁移和内部管理。店仓授权仍由业务服务执行。导出角色映射，避免规则绑定页面 |
| [django-import-export](https://github.com/django-import-export/django-import-export) 12-23 | BSD-2-Clause | 轻，依赖 Django，需验证中文表头与错误提示 | **备选** 管理员预览。只复用格式与映射，不允许直接覆盖正式订单。无法接入版本控制则保留独立导入页 |
| [openpyxl](https://pypi.org/project/openpyxl/) 2024-06-28 发布 3.1.5 | MIT | 轻，Python 读写 XLSX，无需安装 Excel，测试中文、前导零和大表内存 | **优先验证** 静态单元格转标准行。文本金额保证精度，拒绝公式作为计算输入。可换 CSV |
| [SQLite](https://sqlite.org/copyright.html) 与 [FTS5](https://sqlite.org/fts5.html) 12-25 | 核心公有领域，核验实际扩展 | 轻，本机文件，中文可存取。需检查构建是否带 FTS5 及中文分词效果 | **不采用** 避免两套主库的事务和恢复语义不一致 |
| [PostgreSQL](https://github.com/postgres/postgres/blob/master/COPYRIGHT) 12-25 | PostgreSQL License | 中，需装数据库服务，测试 UTF-8 排序、备份与恢复 | **已选** 验证并发写入、版本冲突和一致性恢复。迁移核对行数、金额、外键和审计链 |
| [DuckDB](https://github.com/duckdb/duckdb) 12-24 | MIT | 轻，嵌入式，验证中文路径、十进制与离线扩展需求 | **备选** 大批量只读汇总，输入冻结文件，输出标准表。不能取代交易账本 |
| [pandas](https://github.com/pandas-dev/pandas) 12-25 | BSD-3-Clause | 中，Python 批处理，关注内存和中文编码 | **暂缓** 表格清洗可用，先防编号丢零和金额类型推断。可换逐行读取，财务逻辑不放入数据框 |
| [Apache ECharts](https://github.com/apache/echarts) 12-15 | Apache-2.0 | 轻，静态资源随应用本地提供，验证中文字体 | **备选** 复用汇总表数据绘图。无脚本仍能查表和导出 |
| [Metabase](https://github.com/metabase/metabase/blob/master/LICENSE.txt) 12-25 | 社区部分 AGPL，另有商业许可 | 中，独立运行环境和元数据，需验中文界面及离线启动 | **暂缓** 独立 BI 增加权限同步和看板迁移。优先使用应用内报表 |

## M2 及可选能力

| 项目与活动 | 许可 | Windows 本机、离线与中文 | 接入、替换方式与建议 |
| --- | --- | --- | --- |
| [ERPNext](https://github.com/frappe/erpnext) 12-25 | GPL-3.0 | 重，按 Linux 隔离环境评估，验证中文单据与后台任务 | **备选** 采购收货流程对照。先用导入导出验证采购行与回执映射，不要求用户安装整套 ERP |
| [Odoo Community](https://github.com/odoo/odoo/blob/20.0/LICENSE) 12-25 | LGPL-3.0，附加模块另查 | 重，应用与数据库，需验证中文模块覆盖 | **备选** 仅评估社区库存采购。通过标准文件交换，若依赖付费模块则排除 |
| [Ollama](https://github.com/ollama/ollama) 12-25 | MIT，权重独立 | 重，本地服务和模型文件，中文取决于模型 | **备选** 只解释脱敏结果，禁用远程调用。无模型回退模板，保存原始结构化结果 |
| [llama.cpp](https://github.com/ggml-org/llama.cpp) 12-25 | MIT，权重独立 | 重，本机二进制和模型，中文、内存与速度需实测 | **备选** 与 Ollama 二选一做小样，统一输入输出，模型不参与金额计算 |
| [pgvector](https://github.com/pgvector/pgvector/blob/master/LICENSE) 12-23 | PostgreSQL License | 中，需 PostgreSQL 和扩展，中文召回依赖嵌入模型 | **暂缓** 语料增长后对照现有扫描。保留原文、模型版本和切片号以便重建 |
| [Chatwoot](https://github.com/chatwoot/chatwoot/blob/develop/LICENSE) 12-25 | 核心 MIT，企业目录另行许可 | 重，按容器环境评估，验证中文工单与断网队列 | **暂缓** 多渠道需求成立后核对。先测试工单、附件和历史导出，评估环境仅模拟发送 |
| [Zammad](https://github.com/zammad/zammad) 12-23 | AGPL-3.0 | 重，按独立服务评估，验证中文检索和翻译完整度 | **暂缓** 需验证角色映射、工单事件和附件迁移。当前采用本地工单 |

## 采集与容错

[第 31 轮选品方案](V1.5-operations.md#选品采集方案)已确认。首批采用 HTTPX 请求、Beautiful Soup 解析静态页面、Pydantic 校验字段。遇到多站批量分页、去重和恢复需求时引入 Scrapy。只有获准且必须动态渲染的页面才使用 Playwright。沿用 OpenTelemetry 记录各来源请求、解析、校验的耗时和失败位置。其余辅助组件仍为候选。

只在出现对应问题时引入。许可证按发行元数据初筛，组件许可与[数据来源授权](V1.5-operations.md#美国站选品数据源候选)分别核对。

| 版本和问题 | 开源候选与许可 | 最小验证与退路 |
| --- | --- | --- |
| V1.2 接口字段改名、编号丢零 | [Pydantic](https://pypi.org/project/pydantic/) MIT | 严格校验外部对象，保留原值和字段错误。简单输入沿用现有校验 |
| V1.2 请求超时、限流 | [HTTPX](https://pypi.org/project/httpx/) BSD-3-Clause、[Tenacity](https://pypi.org/project/tenacity/) Apache-2.0 | 仅可安全重试的请求有限退避，队列与客户端共享次数上限。403 即停，离线改文件 |
| V1.2 大批次缺列或异常分布 | [Pandera](https://pypi.org/project/pandera/) MIT | 已使用数据框时检验列和跨行约束。否则逐行检查并对账，异常批次隔离 |
| V1.2～1.3 多地区数字格式 | [Babel](https://pypi.org/project/babel/) BSD-3-Clause | 回放 1,234.56 和 1.234,56，地区未知要求确认。定点运算及历史汇率仍归业务规则 |
| V1.1 起发现遗漏边界 | [Hypothesis](https://pypi.org/project/hypothesis/) MPL-2.0 | 仅测试环境生成跨期、重复和金额边界，验证去重和金额守恒。最小失败样例固化为回归测试 |
| V1.5 少量授权页面 | HTTPX 与 [Beautiful Soup](https://pypi.org/project/beautifulsoup4/) MIT（解析器） | 优先结构化文件，静态页回放价格缺失和变体错配。解析失效停用该来源，转人工导入 |
| V1.5 多站分页、去重与恢复 | [Scrapy](https://pypi.org/project/scrapy/) BSD-3-Clause | 用重复页和中断续跑验证去重、限速与采集范围。少量来源保留简单函数 |
| V1.5 必须渲染的授权页面 | [Playwright](https://pypi.org/project/playwright/) Apache-2.0 | 浏览器依赖另验。验证超时和页面改版，不绕过验证码或访问限制。可用文件时跳过 |
| 跨阶段暂停与恢复 | [LangGraph](https://pypi.org/project/langgraph/) MIT | 暂缓。按 ADR-0007 的复审条件比较同一任务的恢复结果 |

## 采用前的最小验证

1. 记录候选版本、上游许可链接、维护及安全更新情况、中文缺口、安装步骤和离线依赖。无许可依据、需额外账号、默认上传业务数据且无法关闭的候选直接排除。
2. 用同一台 Windows 设备验证离线冷启动、中文路径、金额与编号往返、越权拒绝、并发重复提交、备份恢复和导出再导入。记录样本规模、耗时和资源峰值，不预设生产容量。
3. 按场景与现有实现对照。M1 复算[账期 A](V1.3-finance.md)，M2 分别回放采购、广告和工单用例。无法保留证据或金额精度的组件不得接管业务写入。
4. 选定后在 ADR 记录采用理由、升级维护责任、撤出方式和回滚测试，再更新依赖。本次文档评审未安装或锁定新增依赖。
