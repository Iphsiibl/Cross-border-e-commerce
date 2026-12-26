"""FR-091：以 CLI 的真实 JSON 输出为逐字段对照，金额与缺项不得另算。"""
import json
import os
import subprocess
import sys

import pytest

from platform_helpers import REPO_DIR


ORDER = dict(
    order_id="O1", sku="A-01", as_of="2026-11-10", source_id="O1-001",
    sales="1000", discount="50", refund="100", received="950", cost="1400",
    cost_currency="CNY", platform_fee="120", fulfillment_fee="80", ad_fee="150",
    rate="7", rate_source="DEMO-FX", rate_date="2026-11-10", rate_version="FX1",
)


@pytest.fixture
def calculate(monkeypatch):
    monkeypatch.syspath_prepend(str(REPO_DIR / "src"))
    from records.calculation import calculate
    return calculate


@pytest.mark.parametrize("source,exit_code", [("DEMO-FX", 0), (" DEMO-FX ", 0), ("", 2)])
def test_552_556_cli_contract_and_four_scopes(calculate, source, exit_code):
    fields = [
        ("标价销售", "1000"), ("折扣", "50"), ("已收款", "950"), ("退款", "100"),
        ("商品成本", "1400"), ("平台费", "120"), ("履约费", "80"), ("广告费", "150"),
    ]
    payload = {
        "as_of": "2026-11-10",
        "amounts": [dict(name=name, value=value, currency="CNY" if name == "商品成本" else "USD",
                         source="手工录入") for name, value in fields],
        "exchange_rate": {"source": source or None, "rate": "7", "date": "2026-11-10"},
    }
    cli = subprocess.run(
        [sys.executable, "-m", "finance.bridge", "-", "--format", "json"],
        input=json.dumps(payload), capture_output=True, encoding="utf-8", timeout=20,
        cwd=REPO_DIR, env=dict(os.environ, PYTHONPATH=str(REPO_DIR / "src")),
    )
    assert cli.returncode == exit_code, cli.stderr
    original = dict(ORDER, rate_source=source)
    result = calculate(original)
    assert original == dict(ORDER, rate_source=source)
    expected = json.loads(cli.stdout)
    assert {k: result[k] for k in expected} == expected
    scopes = {s["label"]: s for s in result["scopes"]}
    assert scopes["结算"]["value"] is None and scopes["结算"]["reasons"]
    assert scopes["订单额"]["definition"] and scopes["订单额"]["evidence_sources"]
    if source:
        assert (result["net_sales"], result["contribution_profit"], result["contribution_rate"]) == (
            "850.00", "300.00", "35.29%")
        assert scopes["净实收"]["value"] == "850.00"
        assert scopes["贡献利润（ERP 口径）"]["value"] == "530.00"
        assert scopes["贡献利润（Agent 口径）"]["deduction_table"] == expected["deduction_table"]
        erp = scopes["贡献利润（ERP 口径）"]["deduction_table"]
        assert erp["title"] != expected["deduction_table"]["title"]
        assert {"平台费", "商品成本"} <= {item["field"] for item in erp["items"]}
        assert result["record_status"] == "已保存" and not result["missing"]
        assert result["rule_version"]
    else:
        assert result["record_status"] == "待补"
        assert result["contribution_profit"] is None and result["contribution_rate"] is None
        assert "来源" in "".join(result["missing"])


def test_552_usd_cost_needs_no_rate_and_absent_receipt_is_not_evidence(calculate):
    result = calculate(dict(ORDER, cost_currency="USD", cost="200", rate="", rate_source="",
                            rate_date="", rate_version="", received=""))
    assert result["contribution_profit"] == "300.00" and result["record_status"] == "已保存"
    assert result["erp_comparison"] is None
    for scope in result["scopes"]:
        if scope["label"] in ("净实收", "贡献利润（ERP 口径）"):
            assert scope["value"] is None and scope["reasons"]
            assert "按标价销售" not in scope["definition"]


@pytest.mark.parametrize("bad", [
    {"sales": 1.1}, {"sales": "1e3"}, {"as_of": "2026-02-30"}, {"password": "private"},
    {"cost": []}, {"role": "finance"}, {"rate": True}, {"sku": " "}, {"order_id": ""},
])
def test_552_invalid_inputs(calculate, bad):
    with pytest.raises(ValueError):
        calculate(dict(ORDER, **bad))


def test_556_partial_cost_and_zero_are_distinct(calculate):
    partial = calculate(dict(ORDER, platform_fee=""))
    assert partial["record_status"] == "待补" and partial["contribution_profit"] is None
    assert partial["net_sales"] == "850.00"
    assert calculate(dict(ORDER, platform_fee="0"))["contribution_profit"] == "420.00"
