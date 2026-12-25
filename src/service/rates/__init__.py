"""src.service.rates：退货率与样本可信度（FR-076 / T-503）。

公开接口：
- ``calculate_return_rate``：按一致口径计算数量退货率，输出低置信标记与
  分母缺失的「未知」标注（ACC-037、ACC-504、ACC-505）。
- 分母缺失或履约 0 件标「未知」，不补 0、不输出 0% 或无穷大；
- 履约不足 30 件或适用退货期未满标「低置信」；低样本不判质量问题（RET-002）；
- 退货窗口与履约窗口不一致时提示口径不一致并拒绝计算，不以现有履约数作分母；
- 数据对象均为冻结数据类，函数为只读纯函数，可并发重入。

口径来源：S-001 §8.5.4 FR-076（L2280-2299）、§9.5.1（L2866-2874）、
§14.1.5（L3166）、§17 ACC-037；Q-003（D-001，示例数值作回归样例）、
Q-032（D-003，试行门槛）；C-04。观察截点由调用方按站点业务时区解析后传入，
本模块不含站点时区字段、不执行 Q-058「时区不明不得判成熟」；时区不明时调用方
传空，模块保守按未满标低置信（Q-184）。退货数超过履约数也标低置信（Q-189）。
"""

from .models import (
    CONFIDENCE_NORMAL,
    LOW_CONFIDENCE,
    MANUAL_CONFIRMATION_NOTE,
    MIN_FULFILLED_QTY,
    QUALITY_ISSUE_BLOCK_NOTE,
    UNKNOWN_MARK,
    RateInputError,
    RatesError,
    ReturnRateRequest,
    ReturnRateResult,
    TimeWindow,
)
from .return_rate import calculate_return_rate

__all__ = [
    "CONFIDENCE_NORMAL",
    "LOW_CONFIDENCE",
    "MANUAL_CONFIRMATION_NOTE",
    "MIN_FULFILLED_QTY",
    "QUALITY_ISSUE_BLOCK_NOTE",
    "UNKNOWN_MARK",
    "RateInputError",
    "RatesError",
    "ReturnRateRequest",
    "ReturnRateResult",
    "TimeWindow",
    "calculate_return_rate",
]
