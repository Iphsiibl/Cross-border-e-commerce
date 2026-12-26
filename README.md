# 2026_12_22_Cross-border-e-commerce

**[V1.6 使用说明书](docs/V1.6使用说明书.md)** · 本机已安装的 Windows 版本双击 `启动前后端.cmd` 打开 [平台](http://127.0.0.1:8002/)，用完后双击 `停止前后端.cmd`。启动和停止都保留数据卷。

本机运行与演练见[平台手册](apps/platform/README.md)。可直接查看 [V1.4 供应链](apps/platform/README.md#v14-供应链)、[V1.5 选品与广告](apps/platform/README.md#v15-选品与广告)和 [V1.6 模拟客服](apps/platform/README.md#v16-模拟客服)。各版本的验证结果见[任务索引](specs/index.yaml)。

## 新项目第一次使用

先读 [AI 协作规则](AGENTS.md)。开发辅助工具使用 Python 3.10+、PyYAML 和 pytest，不限制应用的技术栈。更换环境时从项目根目录运行 `python -m pip install -r scripts/requirements.txt`。

1. **安放需求**　可入库的原文按版本放在 `docs/requirements/sources/`。仅供本地使用的文档可放在 Git 已忽略的 `docs/requirements/private/`。受控文件保留在原系统。只向获准使用的 AI 提供必要材料。
2. **界定范围**　在[范围表](docs/requirements/scope.md)记录来源、用户、首个可验收结果与专属约束。按[换表规则](docs/development/workflow.md#开放问题换表)登记分歧，易混淆的词写入[术语表](docs/glossary.md)。
3. **选择方案**　在[技术方案](docs/architecture/overview.md)确定适用的边界、运行方式和验证命令。简单项目可以只保留相关行。
4. **从一个场景开始**　按[开发流程](docs/development/workflow.md)编写正式规格，更新[任务索引](specs/index.yaml)，检查依赖并生成[追踪与验收矩阵](docs/requirements/traceability-matrix.md)。

## 可以直接交给 AI 的提示词

**第一里程碑 V1.1～V1.3**　直接使用 [M1 总控提示词](docs/development/m1-prompts.md#总控提示词)。同一文档提供分阶段执行、独立工作树派工、复核、版本验收与断点恢复提示词。

将方括号内容替换为项目实际信息。每次只执行当前阶段，需要确认的事项请负责人先作出决定。

**需求梳理**

> 先读 AGENTS.md。根据 [文件路径或经授权的来源] 提取用户、目标、输入输出和限制，逐项附上原文位置。选出首个能独立验收的场景。更新范围表，登记冲突与缺失信息，注明影响和负责人。只追问会改变当前场景的关键问题，暂不写应用代码。

**确认方案与拆分任务**

> 根据 [已确认的范围和决策记录] 以及现有工程约束，推荐满足首个场景的最简技术方案，标明待确认项。将已确认的行为写入规格，定义成功、失败和边界验收条件。按开发流程拆分任务，注明依赖、写入范围和验证方法。运行 sync、check、plan，说明可启动任务、并行冲突和关键路径。

**执行一个任务**

> 按 AGENTS.md 处理 [T-编号]。先用 show 核对验收条件、上游结果和未决问题，检查 Git 及相关代码。先写失败测试，再实现最小改动。运行受影响的测试，逐项给出证据，满足条件后提交评审，不能自行代替验收人签字。

**复核与验收**

> 独立复核 [T-编号] 的变更与原始需求。逐项比对 ACC、实际行为和测试证据，列出不符合项、未执行的检查及风险。失败时保留复现用例并退回修复。只有收到 [验收人确认记录] 且验证通过，才更新 DONE 和证据，再同步矩阵并校验。

## 常用命令

```powershell
python scripts/plan.py plan
python scripts/plan.py plan --example
python scripts/plan.py show T-902 --example
python scripts/plan.py sync
python scripts/plan.py check
python -m pytest -q tests/tooling
```

`plan` 列出正式任务，`show` 提取单个任务上下文。带 `--example` 时读取独立的[图书查询演练](docs/development/example/index.yaml)，其中应用代码和命令仅作示范。处理正式任务时去掉该选项并换成实际编号。

`sync` 根据规格和索引重建矩阵。`check` 只读校验结构和矩阵一致性。[GitHub Actions](.github/workflows/quality.yml)默认运行结构检查和工具测试。应用落地后需接入项目自己的测试和构建命令。
