"""ACC-302：输出中每个利润数字都带口径前缀（订单额、净实收、贡献利润、结算之一）
并对应一张扣费范围表，不出现无前缀的「利润」。
"""

import re

from finance.basis import build_basis_report, render_report

PROFIT_VALUE_LINE = re.compile(r"^贡献利润（(.+)口径）\s\d+\.\d{2} USD$")
SCOPE_PREFIXES = ("订单额", "净实收", "贡献利润", "结算")


def _render(first_batch_amounts, first_batch_definitions, sample_rate):
    report = build_basis_report(first_batch_amounts, first_batch_definitions, sample_rate)
    return report, render_report(report)


def test_no_unprefixed_profit_word(
    first_batch_amounts, first_batch_definitions, sample_rate
):
    _, text = _render(first_batch_amounts, first_batch_definitions, sample_rate)
    # 每个「利润」都必须是「贡献利润」的一部分，不允许裸「利润」出现
    assert re.findall(r"(?<!贡献)利润", text) == []


def test_every_profit_number_is_scope_prefixed(
    first_batch_amounts, first_batch_definitions, sample_rate
):
    _, text = _render(first_batch_amounts, first_batch_definitions, sample_rate)
    profit_lines = [
        line for line in text.splitlines() if PROFIT_VALUE_LINE.match(line.strip())
    ]
    assert len(profit_lines) == 2
    assert all(
        line.strip().startswith(SCOPE_PREFIXES) for line in profit_lines
    )


def test_every_amount_line_starts_with_scope_prefix(
    first_batch_amounts, first_batch_definitions, sample_rate
):
    _, text = _render(first_batch_amounts, first_batch_definitions, sample_rate)
    for line in text.splitlines():
        # 以「数值 USD」结尾的行是口径数值行，必须带四类口径前缀；
        # 表格行与说明行不受此约束
        if re.search(r"\d+\.\d{2}\sUSD$", line):
            assert line.strip().startswith(SCOPE_PREFIXES), line


def test_each_profit_number_has_a_deduction_table(
    first_batch_amounts, first_batch_definitions, sample_rate
):
    report, text = _render(first_batch_amounts, first_batch_definitions, sample_rate)
    assert text.count("扣费范围表（贡献利润·Agent 口径）") == 1
    assert text.count("扣费范围表（贡献利润·ERP 口径）") == 1
    variants = {s.variant for s in report.scopes if s.scope == "贡献利润"}
    assert variants == {"Agent 口径", "ERP 口径"}
    for scope in report.scopes:
        if scope.scope == "贡献利润" and scope.value is not None:
            assert scope.deductions is not None
            assert len(scope.deductions.items) > 0
