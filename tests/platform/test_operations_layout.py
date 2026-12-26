"""运维信息分组与键盘可用性，真实模型只显示后端授权状态。"""
from test_workbench_web import WEB


def view(name):
    return (WEB / "views" / (name + ".vue")).read_text(encoding="utf8")


def test_model_controls_precede_counters_and_have_distinct_labels():
    page = view("OperationsSummary")
    assert page.index("<ModelControl") < page.index("接口与任务")
    for label in ("模型 API", "接口与任务", "回放预算"):
        assert f'aria-label="{label}"' in page
    assert 'class="surface statistics"' in page
    assert 'v-if="denied"' in page


def test_control_discloses_pending_and_confirmation_with_visible_keyboard_focus():
    page = view("ModelControl")
    assert 'aria-describedby="model-terms"' in page and 'id="model-terms"' in page
    assert ':aria-expanded="state.confirm"' in page
    assert ':focus-visible' in page
    assert 'role="alert"' in page and 'role="status"' in page


def test_metrics_have_labels_and_trace_durations_remain_visible_on_small_screens():
    page = view("OperationsView")
    assert '<dl class="metrics"' in page
    assert '<dt>{{ label }}</dt>' in page and '<dd>{{ data.metrics[key] }}</dd>' in page
    assert '<meter ' in page and 'meter { display: none' not in page
    assert 'role="search"' in page and 'aria-label="复算链路"' in page
