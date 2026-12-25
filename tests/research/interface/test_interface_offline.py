from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest

from interface_support import KEYWORD, WebHarness, final_frame, run_cli
from research.config import load_config
from research.interface.service import ResearchService
from research.interface.web import ResearchWebServer


@pytest.mark.parametrize("environment", ["25", "100"])
def test_concurrent_target_snapshots(monkeypatch, environment):
    services = [
        ResearchService(config=load_config({"RESEARCH_TARGET_MARGIN": value}))
        for value in ("99", "30")
    ]
    monkeypatch.setenv("RESEARCH_TARGET_MARGIN", environment)
    barrier = Barrier(2, timeout=5)

    def run(service):
        barrier.wait()
        return service.run(KEYWORD)

    with ThreadPoolExecutor(max_workers=2) as pool:
        high, equal = pool.map(run, services)
    assert high.termination and high.termination["trigger_value"] == "30.00%"
    assert "99%" in high.termination["basis"]
    assert [s.status for s in high.stages] == ["完成"] * 7 + ["跳过"] * 2
    assert equal.termination is None
    assert [s.status for s in equal.stages] == ["完成"] * 9
    for service, expected in zip(services, (high, equal)):
        cli = run_cli(KEYWORD + "\n", service=service)
        server = ResearchWebServer(service=service)
        server.start()
        try:
            web = WebHarness(server)
            web.open_session()
            _, page, _ = web.get("/")
            status, frames = web.post_research({"keyword": KEYWORD})
            assert status == 200
            assert final_frame(frames).data["text"] == expected.text
            assert expected.text in cli.stdout
            target = "99%" if expected is high else "30%"
            assert target in page and target in cli.stdout
        finally:
            server.stop()



@pytest.mark.parametrize("keyword,kind", [(KEYWORD, "research"), ("价格？", "answer")])
def test_offline_reason_distinct_from_report_and_key(keyword, kind):
    secret = "synthetic-interface-only"
    service = ResearchService(config=load_config({"OPENAI_API_KEY": secret}))
    cli = run_cli(keyword + "\n", service=service)
    server = ResearchWebServer(service=service)
    server.start()
    try:
        web = WebHarness(server)
        web.open_session()
        _, page, _ = web.get("/")
        _, frames = web.post_research({"keyword": keyword})
        done = final_frame(frames).data
        assert done["kind"] == kind
        assert done["routing_degraded"] is True
        reason = done["routing_degradation_reason"]
        assert "未接入" in reason and reason in cli.stdout
        assert secret not in page + cli.stdout + str(frames)
        assert "已配置" in page and "已配置" in cli.stdout
        for display in (page, cli.stdout):
            assert "重启失效" in display and "本机内存" in display
            assert "售价 40" in display and "成本 12" in display
            assert "固定离线样例" in display and "非真实报价" in display
        if kind == "research":
            assert done["degraded"] is False and done["report_degraded"] is False
            assert done["report_format"] == "markdown"
            assert done["text"] in cli.stdout
            assert "商品总数 5" in done["text"]
            assert "综合评分 73.5" not in done["text"]
    finally:
        server.stop()


def test_refresh_preserves_scenario_stages_and_notice():
    server = ResearchWebServer()
    server.start()
    try:
        web = WebHarness(server)
        web.open_session()
        _, frames = web.post_research({"keyword": KEYWORD, "scenario": "trend_down"})
        _, page, _ = web.get("/")
        assert 'value="trend_down" selected' in page
        assert page.count('data-role="status">跳过') == 7
        assert final_frame(frames).data["routing_degradation_reason"] in page
        assert "建议放弃" in page
    finally:
        server.stop()



def test_report_failure_and_offline_route_are_independent(monkeypatch):
    import research.pipeline.runner as runner

    def timeout(**kwargs):
        raise TimeoutError("private diagnostic")

    monkeypatch.setattr(runner, "render_markdown_report", timeout)
    result = ResearchService().run(KEYWORD)
    payload = result.to_dict()
    assert payload["report_degraded"] and payload["routing_degraded"]
    assert "报告生成降级" in result.notice and "路由降级" in result.notice
    assert "private diagnostic" not in str(payload)
    assert result.notice in run_cli(KEYWORD + "\n").stdout


def test_concurrent_scenario_writes_keep_snapshot_consistent():
    from research.interface.session import SessionStore

    store = SessionStore()
    key = store.create().session_id
    before = store.get(key)
    service = ResearchService()
    barrier = Barrier(2, timeout=5)

    def write(scenario):
        result = service.run(KEYWORD, scenario=scenario)
        barrier.wait()
        store.record(key, scenario, result, scenario=scenario)
        return store.get(key)

    with ThreadPoolExecutor(max_workers=2) as pool:
        snapshots = list(pool.map(write, ("trend_down", "default")))
    assert before.messages == [] and before.last_outcome is None
    assert len(store.get(key).messages) == 4
    for snapshot in snapshots:
        assert snapshot.messages[-2].text == snapshot.scenario
        assert snapshot.messages[-1].text == snapshot.last_outcome.text
        assert bool(snapshot.last_outcome.termination) == (snapshot.scenario == "trend_down")
