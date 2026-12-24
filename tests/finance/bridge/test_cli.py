"""真实 CLI 端到端：python -m finance.bridge 读取脱敏 JSON 并复算利润桥。

覆盖：
- ACC-028/029 首批样例：净销售 850、贡献利润 300、贡献率 35.29%、USD 成本 200；
- ACC-305 ERP 对照：Agent 300 与 ERP 530 并排，差额 230；
- ACC-303 非正净销售与关键成本缺失；
- ACC-029/040 历史汇率缺来源或缺日期即停止、不读今日配置；
- ACC-306 成本币种缺失停止、USD 成本无需汇率；
- ACC-307 汇率 6.5 时成本 215.38、贡献利润 284.62、差额 15.38；
- ACC-304 连续五次与并发五次结果一致，未来汇率配置变化不影响结果。
"""

from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]
SRC_DIR = REPO_ROOT / "src"


def _payload(**overrides):
    payload = {
        "as_of": "2026-09-01",
        "amounts": [
            {"name": "标价销售", "value": "1000", "currency": "USD", "source": "订单系统"},
            {"name": "折扣", "value": "50", "currency": "USD", "source": "订单系统"},
            {"name": "退款", "value": "100", "currency": "USD", "source": "订单系统"},
            {"name": "商品成本", "value": "1400", "currency": "CNY", "source": "ERP"},
            {"name": "平台费", "value": "120", "currency": "USD", "source": "平台结算"},
            {"name": "履约费", "value": "80", "currency": "USD", "source": "履约系统"},
            {"name": "广告费", "value": "150", "currency": "USD", "source": "广告系统"},
        ],
        "exchange_rate": {
            "rate": "7",
            "source": "订单保存汇率",
            "date": "2026-09-01",
        },
    }
    payload.update(overrides)
    return payload


def _run(tmp_path, payload, fmt="json", name="input.json"):
    path = tmp_path / name
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return _run_file(path, fmt)


def _run_file(path, fmt="json"):
    env = dict(os.environ)
    env["PYTHONPATH"] = str(SRC_DIR) + os.pathsep + env.get("PYTHONPATH", "")
    env["PYTHONIOENCODING"] = "utf-8"
    return subprocess.run(
        [sys.executable, "-m", "finance.bridge", str(path), "--format", fmt],
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=60,
    )


def _set_amount(payload, name, **changes):
    payload = json.loads(json.dumps(payload))
    for item in payload["amounts"]:
        if item["name"] == name:
            item.update(changes)
            return payload
    raise AssertionError(f"payload 缺少金额 {name}")


def _remove_amount(payload, name):
    payload = json.loads(json.dumps(payload))
    payload["amounts"] = [item for item in payload["amounts"] if item["name"] != name]
    return payload


@pytest.mark.parametrize(
    ("field", "status", "returncode", "net"),
    [
        ("商品成本", "incomplete", 0, "850.00"),
        ("平台费", "incomplete", 0, "850.00"),
        ("折扣", "stopped", 2, None),
    ],
)
def test_cli_null_amount_preserves_structured_result(tmp_path, field, status, returncode, net):
    completed = _run(tmp_path, _set_amount(_payload(), field, value=None))
    assert completed.returncode == returncode
    assert not completed.stderr
    result = json.loads(completed.stdout)
    assert result["status"] == status
    assert result["net_sales"] == net
    assert result["contribution_profit"] is result["contribution_rate"] is None
    assert field in result["required_items"]


def test_cli_stopped_report_leaves_unconverted_discount_unvalued(tmp_path):
    payload = _set_amount(_payload(), "折扣", currency="CNY")
    completed = _run(tmp_path, payload, fmt="text")
    assert completed.returncode == 2
    assert "折扣 50.00 USD" not in completed.stdout
    result = json.loads(_run(tmp_path, payload).stdout)
    assert result["status"] == "stopped"
    discount = next(item for item in result["profit_bridge"] if item["name"] == "折扣")
    assert discount["amount"] is discount["cents"] is None
    deduction = next(item for item in result["deduction_table"]["items"] if item["field"] == "折扣")
    assert deduction["amount"] is None
    assert deduction["status"] == "未知"


@pytest.mark.parametrize("fields", [{"value": "50", "cents": None}, {"value": None, "cents": 5000}])
def test_cli_amount_allows_an_unused_null_representation(tmp_path, fields):
    completed = _run(tmp_path, _set_amount(_payload(), "折扣", **fields))
    assert completed.returncode == 0, completed.stderr
    assert json.loads(completed.stdout)["net_sales"] == "850.00"


@pytest.mark.parametrize(("current", "baseline", "expected"), [("6", "24", "0.13"), ("24", "6", "-0.13")])
def test_cli_rate_impact_rounds_both_differences_at_half_cent(tmp_path, current, baseline, expected):
    payload = _set_amount(_payload(baseline_rate=baseline), "商品成本", value="1")
    payload["exchange_rate"]["rate"] = current
    completed = _run(tmp_path, payload)
    assert completed.returncode == 0, completed.stderr
    impact = json.loads(completed.stdout)["rate_impact"]
    assert impact["cost_difference"] == impact["profit_difference"] == expected


def test_cli_keeps_profit_bridge_when_rate_preview_exceeds_json_float_range(tmp_path):
    payload = _payload()
    for item in payload["amounts"]:
        item["value"] = {"标价销售": "0." + "0" * 319 + "1", "商品成本": "1"}.get(item["name"], "0")
        item["currency"] = "USD"

    completed = _run(tmp_path, payload)
    assert completed.returncode == 0, completed.stderr
    result = json.loads(completed.stdout)
    assert result["status"] == "computed"
    assert result["contribution_profit"] == "-1.00"
    assert result["contribution_rate"] == "-" + "9" * 320 + "00.00%"
    assert result["contribution_rate_json"] is None
    assert any("仅展示，不用于记账" in note for note in result["notes"])


@pytest.mark.parametrize(
    ("raw", "diagnostic"),
    [
        (b'\xff', "UTF-8"),
        (b'{"amounts":[{"cents":' + b"1" * 4500 + b"}]}", "JSON"),
    ],
    ids=["invalid-utf8", "oversized-integer"],
)
def test_cli_bad_input_returns_readable_error_without_stack(tmp_path, raw, diagnostic):
    path = tmp_path / "malformed.json"
    path.write_bytes(raw)
    completed = _run_file(path)

    assert completed.returncode == 2
    assert completed.stdout == ""
    assert "输入错误" in completed.stderr and diagnostic in completed.stderr
    assert "Traceback" not in completed.stderr


def test_cli_real_process_recomputes_first_batch_sample(tmp_path):
    completed = _run(tmp_path, _payload())
    assert completed.returncode == 0, completed.stderr
    data = json.loads(completed.stdout)
    assert data["status"] == "computed"
    assert data["net_sales"] == "850.00"
    assert data["contribution_profit"] == "300.00"
    assert data["contribution_rate"] == "35.29%"
    assert [item["name"] for item in data["profit_bridge"]] == [
        "标价销售",
        "折扣",
        "退款",
        "商品成本",
        "平台费",
        "履约费",
        "广告费",
    ]
    conversion = data["cost_conversion"]
    assert conversion["usd_cost"] == "200.00"
    assert conversion["metadata"]["direction"] == "1 USD = rate CNY"
    assert conversion["metadata"]["date"] == "2026-09-01"
    assert conversion["metadata"]["source"] == "订单保存汇率"


def test_cli_text_report_is_human_readable(tmp_path):
    completed = _run(tmp_path, _payload(), fmt="text")
    assert completed.returncode == 0, completed.stderr
    for expected in (
        "850.00",
        "300.00",
        "35.29%",
        "200.00",
        "1 USD = 7 CNY",
        "订单保存汇率",
        "2026-09-01",
        "标价销售",
        "履约费",
        "广告费",
        "扣费范围表",
    ):
        assert expected in completed.stdout
    assert "None" not in completed.stdout


def test_cli_erp_comparison_530_side_by_side(tmp_path):
    payload = _payload()
    payload["amounts"].append(
        {"name": "已收款", "value": "950", "currency": "USD", "source": "支付网关"}
    )
    completed = _run(tmp_path, payload)
    assert completed.returncode == 0, completed.stderr
    data = json.loads(completed.stdout)
    erp = data["erp_comparison"]
    assert data["contribution_profit"] == "300.00"
    assert erp["agent_contribution_profit"] == "300.00"
    assert erp["erp_contribution_profit"] == "530.00"
    assert erp["difference"] == "230.00"
    assert erp["components"] == [
        {"name": "履约费", "amount": "80.00"},
        {"name": "广告费", "amount": "150.00"},
    ]
    assert "仅在该假设下成立" in erp["assumption_note"]


def test_cli_non_positive_net_sales_returns_null_rate(tmp_path):
    for refund, expected_net in (("950", "0.00"), ("1000", "-50.00")):
        payload = _set_amount(_payload(), "退款", value=refund)
        completed = _run(tmp_path, payload, name=f"refund_{refund}.json")
        assert completed.returncode == 0, completed.stderr
        data = json.loads(completed.stdout)
        assert data["net_sales"] == expected_net
        assert data["contribution_rate"] is None
        assert data["contribution_rate_json"] is None
        assert any("净销售不大于 0" in note for note in data["notes"])


def test_cli_missing_cost_returns_null_profit_and_rate(tmp_path):
    payload = _remove_amount(_payload(), "商品成本")
    completed = _run(tmp_path, payload)
    assert completed.returncode == 0, completed.stderr
    data = json.loads(completed.stdout)
    assert data["status"] == "incomplete"
    assert data["net_sales"] == "850.00"
    assert data["contribution_profit"] is None
    assert data["contribution_rate"] is None
    assert any("关键成本缺失" in note for note in data["notes"])


@pytest.mark.parametrize(
    ("field", "reason", "required"),
    [
        ("source", "汇率来源缺失", "汇率来源"),
        ("date", "汇率日期缺失", "汇率日期"),
    ],
)
def test_cli_missing_rate_evidence_stops_without_usd_cost(
    tmp_path, field, reason, required
):
    payload = _payload()
    del payload["exchange_rate"][field]
    # 即使提供今日汇率配置，也不得读取它
    payload["today_rate_config"] = {
        "rate": "7.1",
        "source": "今日汇率配置",
        "date": "2026-12-24",
    }
    completed = _run(tmp_path, payload, name=f"missing_{field}.json")
    assert completed.returncode == 2
    data = json.loads(completed.stdout)
    assert data["status"] == "stopped"
    assert data["cost_conversion"]["ok"] is False
    assert data["cost_conversion"]["usd_cost"] is None
    assert data["contribution_profit"] is None
    assert data["contribution_rate"] is None
    assert any(reason in item for item in data["stop_reasons"])
    assert required in data["required_items"]


def test_cli_unit_rate_without_source_stops(tmp_path):
    payload = _payload()
    payload["exchange_rate"] = {"rate": "1", "date": "2026-09-01"}
    completed = _run(tmp_path, payload)
    assert completed.returncode == 2
    data = json.loads(completed.stdout)
    assert data["cost_conversion"]["usd_cost"] is None
    assert any("汇率来源缺失" in item for item in data["stop_reasons"])


def test_cli_missing_cost_currency_stops_with_currency_unknown(tmp_path):
    payload = _set_amount(_payload(), "商品成本", value="1400")
    payload["amounts"] = [
        {k: v for k, v in item.items() if not (item["name"] == "商品成本" and k == "currency")}
        for item in payload["amounts"]
    ]
    completed = _run(tmp_path, payload)
    assert completed.returncode == 2
    data = json.loads(completed.stdout)
    assert data["status"] == "stopped"
    assert data["cost_conversion"]["usd_cost"] is None
    assert any("币种不明" in item for item in data["stop_reasons"])
    assert "成本币种" in data["required_items"]


def test_cli_usd_cost_without_rate_matches_sample(tmp_path):
    payload = _set_amount(_payload(), "商品成本", value="200", currency="USD")
    del payload["exchange_rate"]
    completed = _run(tmp_path, payload)
    assert completed.returncode == 0, completed.stderr
    data = json.loads(completed.stdout)
    assert data["net_sales"] == "850.00"
    assert data["contribution_profit"] == "300.00"
    assert data["contribution_rate"] == "35.29%"
    assert data["cost_conversion"]["native_usd"] is True
    assert data["cost_conversion"]["usd_cost"] == "200.00"
    assert data["cost_conversion"]["metadata"] is None


def test_cli_rate_6_5_reports_rate_impact(tmp_path):
    payload = _payload()
    payload["exchange_rate"]["rate"] = "6.5"
    payload["baseline_rate"] = "7"
    completed = _run(tmp_path, payload)
    assert completed.returncode == 0, completed.stderr
    data = json.loads(completed.stdout)
    assert data["cost_conversion"]["usd_cost"] == "215.38"
    assert data["contribution_profit"] == "284.62"
    impact = data["rate_impact"]
    assert impact["label"] == "汇率变动影响"
    assert impact["cost_difference"] == "15.38"
    assert impact["profit_difference"] == "15.38"


def test_cli_sequential_and_concurrent_five_runs_identical(tmp_path):
    payload = _payload()
    path = tmp_path / "concurrent.json"
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    env = dict(os.environ)
    env["PYTHONPATH"] = str(SRC_DIR) + os.pathsep + env.get("PYTHONPATH", "")
    env["PYTHONIOENCODING"] = "utf-8"

    def run_once(index):
        return subprocess.run(
            [sys.executable, "-m", "finance.bridge", str(path), "--format", "json"],
            cwd=REPO_ROOT,
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=60,
        )

    sequential = [run_once(i) for i in range(5)]
    with ThreadPoolExecutor(max_workers=5) as pool:
        concurrent = list(pool.map(run_once, range(5)))

    outputs = []
    for completed in sequential + concurrent:
        assert completed.returncode == 0, completed.stderr
        data = json.loads(completed.stdout)
        assert data["net_sales"] == "850.00"
        assert data["contribution_profit"] == "300.00"
        assert data["contribution_rate"] == "35.29%"
        outputs.append(completed.stdout)
    assert len(set(outputs)) == 1


def test_cli_future_rate_config_change_does_not_change_history(tmp_path):
    first = _payload()
    first["future_rate_config"] = {
        "rate": "7.2",
        "source": "未来汇率配置",
        "date": "2026-12-31",
    }
    second = _payload()
    second["future_rate_config"] = {
        "rate": "6.5",
        "source": "未来汇率配置",
        "date": "2027-01-01",
    }
    completed_first = _run(tmp_path, first, name="first.json")
    completed_second = _run(tmp_path, second, name="second.json")
    assert completed_first.returncode == 0, completed_first.stderr
    assert completed_second.returncode == 0, completed_second.stderr
    data_first = json.loads(completed_first.stdout)
    data_second = json.loads(completed_second.stdout)
    for data in (data_first, data_second):
        assert data["net_sales"] == "850.00"
        assert data["contribution_profit"] == "300.00"
        assert data["contribution_rate"] == "35.29%"
        assert data["cost_conversion"]["usd_cost"] == "200.00"
    assert data_first == data_second


def test_cli_json_number_amounts_are_rejected_with_hint(tmp_path):
    payload = _set_amount(_payload(), "履约费", value=80)
    completed = _run(tmp_path, payload)
    assert completed.returncode == 2
    assert "字符串" in completed.stderr or "cents" in completed.stderr


def test_cli_float_amount_is_rejected(tmp_path):
    payload = _set_amount(_payload(), "履约费", value=80.5)
    completed = _run(tmp_path, payload)
    assert completed.returncode == 2


def test_cli_explicit_cents_amount_is_supported(tmp_path):
    payload = _set_amount(_payload(), "标价销售", value=None)
    payload["amounts"] = [
        {k: v for k, v in item.items() if not (item["name"] == "标价销售" and k == "value")}
        for item in payload["amounts"]
    ]
    for item in payload["amounts"]:
        if item["name"] == "标价销售":
            item["cents"] = 100000
    completed = _run(tmp_path, payload)
    assert completed.returncode == 0, completed.stderr
    data = json.loads(completed.stdout)
    assert data["net_sales"] == "850.00"
    assert data["contribution_profit"] == "300.00"
