# 合成账期 A 与静态文件接口

从仓库根目录在已安装平台依赖的 Python 环境中生成演示资料。输出目录必须尚未创建。

```powershell
python -m apps.platform.imports.samples .local/sample-a
```

五个对象分别生成 CSV 空白模板和 CSV、JSON、XLSX 样例，共 20 个文件。仅用于 DEMO / US-01 的 2026-11 合成账期 A，站点 US，时区 America/Los_Angeles。文件名与表内店铺号均不能作为授权依据。按[输入约定](../../../docs/requirements/roadmap/V1.2-data.md#输入约定)由后续入口独立确认身份、来源、范围、观察时间、币种和单位。

| 对象与工作表名 | 内容 |
| --- | --- |
| `orders` | O1、O2 两个订单行。行号 001 是演示用标识。O2 未提供已收款 |
| `fees` | 每个订单行单列商品成本、平台费、履约费、广告费 |
| `rates` | FX1，USD/CNY 取 7，即 1 USD 兑换 7 CNY |
| `expected` | 四条带符号的订单预期 |
| `actual` | 四条独立的结算输入，金额为大小，收扣另列。初始 S3 扣 90 |

```python
from apps.platform.imports.files import read_rows
from apps.platform.imports.samples import FIELDS, sample_file, template_csv

template = template_csv("orders")
rows = read_rows(sample_file("orders", "xlsx"), "xlsx", sheet="orders")
assert rows[0].line == 2 and rows[0].values["received"] == "950"
```

- `FIELDS[kind]` 按模板顺序提供字段和说明。模板首行为字段，第二行以 `#字段说明：稳定的来源记录号` 开头，逐列显示说明，仅表头和整行说明均与同一模板逐项相同时才跳过说明行。可删掉整行说明后填报。CSV 使用 UTF-8，兼容 BOM。
- `read_rows(data, fmt, *, sheet=None)` 只接收文件字节，格式取 `csv`、`json`、`xlsx`。返回行元组，结构错误抛出 `FileError`。CSV 取记录起始物理行号，XLSX 保留所选工作表行号，JSON 数组从 1 开始计数。空白物理行跳过，空字段和 null 为 None，零保留为文本。金额使用主单位十进制文本。Excel 编号和日期应设为文本，读取存储值，不推断显示格式或还原 Excel 已舍入的精度。
- 多工作表须指定名称，所选表的首行应为表头。XLSX 使用 defusedxml 读取原始数值和字符串，拒绝 DTD、宏部件、外部关系、所选表公式及解压后超过 64 MiB 的工作簿。openpyxl 用于生成静态工作簿。CSV 与 JSON 中的文本不会执行或联网，后续导出仍须防范表格公式注入。
- 本接口不作字段映射、业务校验、去重、批次写入或 ERP 调用。
