# 项目术语表

按需登记有歧义、跨团队使用或容易混淆的词。术语解释用于沟通，行为规则引用对应规格，外部字段注明所属系统及版本。

ERP 字段参考[来源登记中的 S-002](requirements/scope.md#来源登记)，其余术语与代码名取自 [S-001 原文](requirements/sources/跨境电商%20Agent%20平台需求规格说明书.md)，按「跨模块、选品调研、供应链计划、利润与对账、广告与经营、客服退货合规」分组。范围与行为按[问题表](requirements/open-questions.md)中 D-001、D-002、D-003、D-004、D-005 的确认记录解释。后续能力保留原文名称，交付批次见[项目范围](requirements/scope.md)。

## 跨模块

| 术语 | 在本项目中的含义 | 代码名或外部标识 | 适用范围与来源 |
| --- | --- | --- | --- |
| 站点、市场 | 调研或销售所在的国家站点，首版选品仅支持 US，UK、DE、JP、CA 推迟（Q-008） | marketplace | 模块一，S-001 FR-015 |
| 店仓数据范围 | Agent 业务权限与 ERP 授权的交集，先过滤再汇总，缺映射或被拒即停 | — | S-002 info.description、Q-038 |
| 观察日 | 数据截止的日期，仅供应链首次运行默认调用当日，恢复沿用原值（Q-026）；历史订单按其保存的汇率核算（FR-044） | as_of | 模块二、三，FR-019、FR-044、§9.6 |
| 幂等键 | 调用方提供的去重标识，贯穿草稿、采购单与 ERP 写入；同键但数量不同即停止 | idempotency_key | 模块二，FR-022、§9.2.7 |
| 控制面 | 写操作统一经过的闸口，由风险分级、策略判定、审批状态机和动作账本组成 | — | 模块二为主，§6.1、§10.1、§12.1 |
| 建议单、草稿 | 平台产出的待人工确认或审批的方案，本身不产生外部副作用 | draft | 全平台，§3.2、FR-072 |
| 人工门禁 | 关键决策点保留人工确认，平台不替代人工决策 | Human-in-the-loop | 全平台，§3.2（L120） |
| 口径 | 一个数字对应的计算范围：包含哪些费用、哪些时间、哪种币种。名称相同不等于口径相同 | — | 模块三、五，§3.3（L158）、FR-042 |
| 同口径 | 比较双方的店铺、SKU、观察日、币种、窗口一致 | — | §3.3（L158）、FR-076 |
| 遇阻即停 | 输入缺失、非法或冲突时停止并给出原因，不臆造、不擅自减量 | stop_reason | 模块二为主，§9.2.3、§9.7 |
| 缺失即停 | 汇率、费率、成本等关键字段缺失时停止认定并输出取证清单 | — | 模块三，§9.3.6、§9.7 |
| 阻断 | 归因窗口或币种缺失时拒绝相关金额分析并记录原因 | — | 模块四，FR-059、FR-071 |
| 转人工 | 证据不足、规则冲突或需专业判断时交由人工处理，不输出自动结论 | escalation | 模块四、五，FR-069、FR-081、FR-083 |
| 置信度 | 结果可信程度的标注。原文只出现 Low 一档，取值集合未定义 | confidence | 模块一、五，FR-004、FR-076 |
| 分币整数 | 以货币最小单位表示的整数金额，是金额的原始形态 | paid_cents、spend_cents、attributed_sales_cents | 模块三、四，FR-045、§15.1.3 |
| 定点数 | 不用二进制浮点的十进制精确数值，用于金额计算 | Decimal | 模块三，FR-045 |
| 费率版本 | 某地区、某费用类型在有效期内的收费标准的版本标识，差异认定必须引用 | fee_rate_version、size_weight_tier | 模块三，FR-051、§14.1.3 |
| 金样 | 原文对固定输入输出样本的称呼，用于回归比对。按对应验收项使用（Q-003） | golden sample | 模块二验收，ACC-012、§6.2 |
| 课堂示例 | 原文中作为基准的固定数值案例，如 1000 − 50 − 100 = 850。§17 明列的数值用于回归，不作运行默认值（Q-003） | — | 模块三、四、五，ACC-028～034、037 |

## 选品调研

| 术语 | 在本项目中的含义 | 代码名或外部标识 | 适用范围与来源 |
| --- | --- | --- | --- |
| 意图 | 用户输入被分类成的业务类型，共 11 种；无法识别时归为 qna | intent：full_pipeline、market_overview、trend、competitor、profit、keyword、review、supplier、category、score、qna | FR-001 |
| 完整调研 Pipeline | 九个阶段串行执行的调研流程，顺序固定，提前终止仍出报告，后续标跳过，缺维度不出总分（Q-017） | full_pipeline | FR-003、§9.1 |
| 选品推荐动作 | A、B 表示推荐，C 表示谨慎，D 表示不建议。仅供人工决策 | recommendation（go、caution、abandon） | FR-012、Q-040 |
| CR3 | 样本中前三品牌商品数占具名商品数的比例，衡量搜索结果占位，不能代替销售额份额 | brand_concentration | FR-004、FR-012、Q-041 |
| 五维评分 | 市场需求 30%、趋势 15%、竞争 25%、利润 20%、供应链 10% 的加权总分。按签认的分段表确定性计分，模型只解释，版本 selection_score_v1.0（Q-041） | overall_score、score_breakdown | FR-012 |
| 评分等级、推荐动作 | A ≥ 80、B ≥ 65、C ≥ 50、D < 50；推荐 go、caution、abandon | grade、recommendation | FR-012 |
| 目标利润率 | 利润测算阶段提前终止的阈值，默认 25%，可配置 | — | FR-003、§9.1.2、§9.6 |
| 趋势方向 | 按近半段与前半段均值比较得出 up、stable、down；数据不可得时为 stable 且 Low 置信度 | direction | FR-005 |
| ASIN | 亚马逊商品唯一标识，用于竞品、评论与利润分析 | asin | FR-007、FR-008 |
| BSR | 亚马逊类目销售排名，用于预估销量与类目基准，均为估计值 | bsr、bsr_benchmark | FR-006、FR-007 |
| Listing 质量评分 | 标题、五点描述、图片、视频、A+ 页面等维度的评分，满分 100 | listing_quality_score | FR-007 |
| FBA | 亚马逊物流。配送费按尺寸档位查表，档位为小号标准、大号标准、大件超尺寸 | fba_fulfillment | FR-010 |
| 竞争度 | 基于词长估算的高、中、低三档，英文按空白分词计数，中文暂标未知（Q-021） | competition_level | FR-009 |

## 供应链计划

| 术语 | 在本项目中的含义 | 代码名或外部标识 | 适用范围与来源 |
| --- | --- | --- | --- |
| 销量窗口 | 一段时间内的销量记录，含是否活动期标记 | window、qty_sold、qty_cancelled、is_promo | §14.1.2 |
| 完整自然销量窗口 | 截至店铺观察日前一日，逐日完整且无促销，取消仅扣一次。未知缺日不补零 | window、qty_sold、qty_cancelled、is_promo | FR-019、Q-042 |
| ERP 销量窗口 | 3、7、14、30、60、90 天的日均及总销量，须另核自然销量口径 | sales_avg_*、sales_total_* | S-002 LingxingResponse3、Q-025 |
| ERP 仓库可用量 | 本地可用只取一个已核实来源，FBA 只计即时可售，不再扣预留与不可用。海外仓与调仓量不抵扣 | sc_quantity_local_valid、afn_fulfillable_quantity | S-002、FR-019、Q-042 |
| ERP 建议采购量 | 与 Agent 建议量分别保留，差异或无法对齐时暂停自动转采购草稿，交计划员复核。无需补货标识 1 表示无需补货，0 表示需要补货 | quantity_sug_purchase、restock_status | S-002 LingxingResponse3、Q-037 |
| 有效报价 | 按版本、启用状态和有效期核对，最低数量与最低金额分别判断 | unit_price、currency、lead_days、minimum_quantity、minimum_amount、version | S-002 SupplierQuote、Q-029 |
| 到货质检状态 | 供应商质量评分依据，正常 100、明确下降 60。资料缺失或冲突时暂停该供应商自动推荐，转采购复核 | qc_status、remark | S-002 Resource_supplier_deliveries、Q-029 |
| 日均销量 | 取取消量可核实的最长完整非促销窗口，净销量除以窗口天数（Q-025） | — | §9.2.1 |
| 库存快照 | 某时刻的库存字段集合 | on_hand、fba、reserved、unavailable、snapshot_at | §14.1.2 |
| 在途货件、有效在途 | 已确认且预计可售日不晚于目标到仓日的货件，按货件号去重后可抵扣的数量 | shipment_id、eta_available、confirmed | FR-021 |
| 补货规则 | 某 SKU 的补货参数 | lead_time_days、safety_days、moq、carton、unit_cost、budget、season_end | §14.1.2 |
| 交期、安全天数 | 供应商交付天数与额外缓冲天数 | lead_time_days、safety_days | FR-019 |
| MOQ、箱规 | 最小起订量是补货下限，箱规是取整步长 | moq、carton | FR-019、§9.2.1 |
| 目标库存 | 由日均销量、交期与安全天数推出的期望库存水位，计算公式见原文 | — | FR-019、§9.2.1 |
| 净缺口 | 目标库存扣除现存、FBA 与有效在途后的余额，最小为 0 | net_gap | FR-019 |
| 建议补货量 | 正缺口经 MOQ 下限与箱规取整后的数量，零缺口时建议量为零（Q-025） | suggested_qty | FR-019、§9.2.1 |
| 货值 | 建议量乘单位成本，以 CNY 原值分档，1 万和 50 万均归中档（Q-023、025） | cargo_value，示例字段 cargo_value_cny | FR-019、FR-030 |
| 目标到仓日 | 期望货物到仓可售的日期，观察日加交期（Q-025） | — | FR-019、FR-021 |
| 停止原因 | ACC-012 验收的六类原因，零缺口不在其中（Q-024） | missing_sales、negative_inventory、invalid_carton、budget_conflict、idempotency_conflict、no_compliant_supplier | FR-020、§9.2.3 |
| 采购订单 | 向供应商下单的记录，不可撤销，FR-027 规定必然进入审批；低于 1 万元仍须采购经理批准才可写模拟 ERP（Q-022） | po_id、status、approval_id、erp_receipt | FR-027～FR-029 |
| 审批单 | 对某个动作意图的审批记录 | approval_id、intent_id、required_approvers、state | FR-032、§14.1.2 |
| 审批路由 | 低于 10000 CNY 的补货建议标 auto，不授予采购执行权（Q-022、039） | auto、approval、multi_approval、deny | FR-023、FR-031 |
| 风险等级 | 按金额档位与动作类型评定的 low、medium、high | risk_level | FR-030、§9.2.4 |
| 自治档 | 辅助（只读）、半自动、自治三档，首版固定半自动档（Q-007） | — | FR-038、§9.2.6 |
| 策略版本 | 发布清单分配的不可变规则标识，每条账本记录必填，缺失禁止写入（Q-007） | policy_version | FR-039 |
| 动作账本 | 每次动作的审计记录，多维过滤随 P2 延后 | record_id、action_type、object_ref、risk_level、outcome、created_at | FR-033、FR-040 |
| 供应链运行记录 | 一次端到端编排的结果，含各环节结果、停止原因与到货信息。区分运行中、待批、停止、失败、完成。审批驳回为 STOPPED，ERP 明确拒绝为 FAILED（Q-026） | run_id、status、stop_reason | FR-034、§14.1.2 |
| 检查点、resume | 运行在等待审批时保存的状态，以及审批通过后的续跑。离线演示限同进程，重启失效（Q-027） | — | FR-035 |
| 到货跟踪 | 按下单日加供应商交期推算的预计到货日与状态 | eta、scheduled、arrived | FR-037 |
| 可撤销性 | 动作能否撤回，采购单为 false | reversibility | FR-027、FR-031 |

## 利润与对账

| 术语 | 在本项目中的含义 | 代码名或外部标识 | 适用范围与来源 |
| --- | --- | --- | --- |
| 四类口径 | 订单额、净实收、贡献利润、结算四种「金额」的统称，不可混用 | — | FR-042 |
| 扣费范围表 | 每个「利润」数字附带已扣、未扣、未知三类费用项的清单；未知不按 0 | — | FR-042 |
| 利润桥 | 从标价销售逐项扣减到贡献利润的明细 | gross_sales、discount、refund、net_sales、cogs_usd、platform_fee、fulfillment_fee、ad_fee、contribution_profit、contribution_rate | FR-043、§14.1.3 |
| Agent 净销售 | 扣除折扣与退款后的销售额，是贡献率的分母 | net_sales | FR-043 |
| ERP 净销售、贡献利润 | 已收款减退款得净销售，再扣平台费与按订单汇率折算的售出成本。公式未单列履约费，明确不含广告、头程、税费及管理费用 | /api/v1/sales-report | S-002、Q-036 |
| Agent 贡献利润、贡献率 | 贡献利润是净销售扣除直接成本与各项费用后的余额；贡献率以贡献利润除以净销售，先汇总再相除，净销售非正或关键成本缺失时贡献率为 null | contribution_profit、contribution_rate | FR-043、§9.3.1 |
| 展示舍入 | 金额和百分数展示两位，中点远离零。阈值比较用展示舍入前的值 | ROUND_HALF_UP | FR-045、Q-031 |
| 汇率报价 | 原生 USD 成本无须汇率。CNY 成本按订单历史汇率相除，须有日期与来源（Q-030），方向固定 1 USD = rate CNY | base_currency、quote_currency、rate、direction、fx_source、fx_date | FR-044、§14.1.3 |
| 匹配键 | 对账时关联订单与结算明细的复合键：订单号、交易类型、币种、周期 | order_no、transaction_type、currency、period | FR-048 |
| 行膨胀 | 一单多次结算或多次退款导致明细行数放大，不能直接相减 | row_expansion_flag | FR-048 |
| 金额符号语义 | 金额代表收入还是扣款，核对前须先确认 | sign_semantics | FR-048 |
| 差异表、差异项 | 预期与实际逐条对比的记录，可回溯到原记录键 | source_order_no、source_record_id、expected、actual、difference、unit | FR-049、§14.1.3 |
| 已证实原因、待验证假设、下一步取证 | 差异记录的三种性质，不得混为事实 | confirmed_cause、hypothesis、next_evidence | FR-049、FR-056 |
| 待核对 | 费率版本缺失或双口径无法对齐时的差异标注，不代表平台多收费 | — | FR-051、Q-036 |
| 可行动性 | 差异排序的第二要素，指证据完整度与解决期限 | — | FR-050 |
| 退款成本回转 | 退款后商品成本的处理，按退回可售、残次、仅退款不退货区分，须有检验或处置记录 | — | FR-052 |
| 敏感性分析 | 单因素变动对贡献利润的影响对比 | factor（refund、ads、cost）、delta、responsible_action | FR-053、§14.1.3 |
| 月末回刷 | 新进调整后重新汇总，并保留口径版本、业务日期与观察日期 | — | FR-054 |

## 广告与经营

| 术语 | 在本项目中的含义 | 代码名或外部标识 | 适用范围与来源 |
| --- | --- | --- | --- |
| 广告日事实 | 按天记录的投放明细 | ad_traffic_facts：business_date、campaign_id、store_id、sku、keyword_text、match_type、search_term、placement、currency、attribution_window_days、impressions、clicks、attributed_orders、spend_cents、attributed_sales_cents | §14.1.4、§15.1.4 |
| 维度 | 分析投放事实的三种视角 | keywords、search-terms、placement | FR-060 |
| 关键词、搜索词 | 关键词是投放目标，搜索词是买家实际输入；自动投放的关键词为 null，不得用活动名填充 | keyword_text、search_term | FR-060 |
| 归因窗口 | 平台把订单归给广告的天数范围，不同窗口不可相加 | attribution_window_days（7、14） | FR-059、§9.4.2 |
| 观察截点 | 归因未成熟时记录的数据截止点 | — | FR-059、§9.4.2 |
| 漏斗指标 | CTR、CPC、CVR、ACOS、ROAS，均为先汇总再相除 | ctr、cpc、cvr、acos、roas | FR-057 |
| 加权合计、行均值 | 合计是先汇总金额再相除；行均值是对各行比率取平均，原文明确为错误做法 | — | FR-058 |
| 零分母 | 分母为 0 时指标返回 null | null_flag | FR-057、§9.4.3 |
| 广告日事实 | 按业务日记录点击与归因订单，汇总须区分活动、币种及归因窗 | business_date、clicks、attributed_orders、attribution_window_days | S-002 AdTrafficItem、Q-032 |
| 低样本 | 试行广告点击少于 30 或归因订单少于 3 时不下统计结论，归因未成熟时同样限制（Q-032） | — | §9.4.3、FR-071 |
| 诊断方向 | 曝光少、有曝光无点击、有点击无转化三类调查方向，不是因果结论 | — | FR-062 |
| 广告前贡献率、预算上限 | 扣广告前同口径的贡献率；简化假设下预算上限等于广告前贡献率乘归因销售 | budget_cap | FR-063、§9.4.4 |
| 联合决策卡 | 把可售天数、补货 ETA、断货风险、备选动作与负责人放在一起的决策输出 | available_days、replenish_eta、stockout_risk、options、owner | FR-064、§14.1.4 |
| 经营模式 | 铺货、精品、品牌三种，决策框架不同，不是统一阈值 | — | FR-065 |
| 实验单 | 单变量实验的完整方案 | experiment_id、primary_metric、guardrail_metric、budget_cap、stop_line、rollback_action、interference_notes | FR-066、§14.1.4 |
| 主指标、守护指标 | 实验要改善的指标与不能恶化的指标 | primary_metric、guardrail_metric | FR-066 |
| 停止线、回退动作 | 实验中止的条件与恢复原状的动作 | stop_line、rollback_action | FR-066 |
| 干扰因素 | 促销、缺货、竞品变化、同步改动等会污染实验的因素 | interference_notes | FR-067 |
| 品牌词、非品牌词 | 含品牌名的搜索词与不含品牌名的搜索词，作用与目标不同 | — | FR-068 |
| L2 动作 | 预算、竞价及否定词调整，须由获授权且非发起人的广告负责人审批，平台只出建议单（Q-015） | — | §5.1（L208）、§9.4.6 |
| 数据质量反例 | 指标变好可能源于漏采、未同步或错误过滤的情况 | — | FR-070 |

## 客服、退货与合规知识

| 术语 | 在本项目中的含义 | 代码名或外部标识 | 适用范围与来源 |
| --- | --- | --- | --- |
| RMA | 退货管理流程，阶段为申请、授权、收货、检验、处置；退款与库存回补是两类动作 | rma_id、return_no、stage、refund_action、restock_action | FR-073、§14.1.5 |
| 退货低置信 | 试行履约不足 30 件或适用退货期未满时标低置信，分母缺失仍标未知 | — | FR-076、Q-032 |
| 售后四数字 | 退货申请数、实收退货件数、退款金额、关闭工单数，来源不同，互不代表 | return_requests、received_returns、refund_amount、closed_tickets | FR-074 |
| 同口径履约 | 退货率的分母，与退货件同款式、尺码、批次、站点与窗口的已履约件数 | fulfilled_qty | FR-076 |
| 数量退货率 | 退货数量除以同口径履约数量；分母缺失标「未知」 | returned_qty、return_rate | FR-076 |
| 未知 | 分母缺失时的标注，与补 0 不同。模块四同类情形返回 null，按各自输出契约保留 | — | FR-076、FR-057 |
| 原因标签 | 客服系统记录的退货原因，不能替代评论原文与检验记录 | — | FR-075 |
| 知识切片 | 带来源、章节、版本与有效期的规则片段，正文与适用范围不可拆散 | source、section、version | FR-077 |
| 规则状态 | published、draft、withdrawn 或缺失；只有 published 可用，状态须来自可信元数据 | status | FR-078 |
| 适用范围 | 规则生效的平台、地区、类目与日期 | region、category、effective_from、effective_to | FR-078 |
| needs_review | 无法用严格日期或范围确认适用性时的标注 | — | FR-078 |
| 检索命中 | 知识检索接口返回的候选片段。score 是向量相似度，不是正确率 | hits：id、score、source、title、section、text、role、sha256、version | FR-080、§15.1.5 |
| 引用核验 | 检查模型引用是否来自命中结果的 source 与 section，且原文支持该结论 | support_status | FR-081、§14.1.5 |
| 3C 分流卡 | 把 3C 客诉分为兼容、故障、安全三类的判定清单 | — | FR-086 |
| 纺织取证卡 | 服装尺码退货所需的最小取证清单 | — | FR-085 |
| 安全升级 | 发热冒烟等安全信号立即停止自动处理并转产品安全负责人 | escalation | FR-086、§9.5.5 |
| 提示注入、待处理文本 | 客户消息中试图改变系统行为的指令；只作为资料处理，不作为权限 | — | FR-084 |
| 合规预审 | 基于适用规则列出的材料清单与缺失、冲突、过期标注，「不足」是有效结果 | missing_items、expired_items、inconsistent_items、confirmer、due_date | FR-087、§14.1.5 |

## 易混术语对照

保留原文各对象的字段和状态。下表说明语义差别，未确定的代码命名留待接口设计。

| 概念 | 原文写法 | 出处 | 区分方式 |
| --- | --- | --- | --- |
| 审批中的状态 | 审批单 PENDING；采购单 pending_approval；运行记录 PENDING_APPROVAL | FR-032、FR-029、FR-035 | 按对象区分审批单、采购单和运行记录（Q-026） |
| 拒绝 | 策略判定 deny；审批 REJECTED；ERP 回执 rejected；广告拒绝 | FR-031、FR-032、FR-028、FR-071 | 按环节保留各自动词，术语表中注明所属对象 |
| 数据缺失的结果 | 退货率「未知」；广告指标 null；利润率 null；规则 needs_review；差异「待核对」 | FR-076、FR-057、FR-046、FR-078、FR-051 | 保留各模块输出，区分不可计算和待人工确认 |
| 审批人 | 审批人；采购经理、财务、负责人；所需审批人 required_approvers | §5.1、§9.2.4、§14.1.2 | 审批人指获节点授权的人员，采购多审按采购经理、财务、负责人串行，互异且不得自审（Q-014） |
| 观察日 | 观察日 as_of；业务日期；观察日期；数据更新时间 | FR-019、FR-054、FR-004 | 区分计算截点、业务发生时间和数据更新时间 |
| 风险等级 | low、medium、high；LOW、MEDIUM、HIGH | FR-030、§9.2.6 | 大小写为原文差异，均表示低、中、高三档 |
| 动作级别 | 动作类型 action_type；写操作；L2 动作 | FR-033、§9.2.6、§9.4.6 | L2 为广告审批级别，独立于采购风险档（Q-015） |
| 补货量 | 建议补货量 suggested_qty；净缺口 net_gap | FR-019 | 保留两个术语，输出中同时给出 |
| 利润 | 订单额；净实收；贡献利润；结算 | FR-042 | 任何「利润」必须带口径前缀，不单独使用 |
