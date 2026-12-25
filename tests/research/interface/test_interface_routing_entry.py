"""T-210 / FR-017、FR-002 双端为 T-208 路由与 T-209 管线提供的入口。

覆盖：
- 配置模型时，T-202 的意图分类结果经 T-208 路由到单工具查询，界面返回
  结构化结果；
- 模型分类为完整调研时，经 T-208 的 ``full_pipeline`` 路径调用 T-209 的
  九阶段管线；
- 模型输出非法时按 T-202／T-208 的口径降级为通用问答并标明原因；
- 未配置模型时，问题输入走通用问答并给出「问答服务暂不可用」提示。

离线替身只替换模型调用，不改动任何业务规则。
"""

from __future__ import annotations

import json

from interface_support import KEYWORD, WebHarness, final_frame, run_cli


def _fake_llm(intent: str, keyword: str = KEYWORD):
    """构造离线模型替身：按提示词类型返回固定分类或回答。"""

    def llm(prompt: str) -> str:
        if "意图分类器" in prompt:
            return json.dumps(
                {
                    "intent": intent,
                    "keyword": keyword,
                    "marketplace": "US",
                    "additional_params": {"price": "40", "cost": "12"},
                },
                ensure_ascii=False,
            )
        return "这是离线替身给出的回答。"

    return llm


def test_single_tool_intent_routes_to_tool_and_returns_structured_result():
    from research.interface.service import ResearchService

    service = ResearchService(llm=_fake_llm("profit"))
    result = run_cli("宠物饮水机的利润是多少\n/exit\n", service=service)

    assert result.exit_code == 0
    assert result.stderr == ""
    assert "profit_margin_percent" in result.stdout
    assert "选品调研报告" not in result.stdout


def test_full_pipeline_intent_routes_to_nine_stage_pipeline():
    from research.interface.service import ResearchService

    service = ResearchService(llm=_fake_llm("full_pipeline"))
    result = run_cli(f"{KEYWORD}\n/exit\n", service=service)

    assert result.exit_code == 0
    assert [label for label, _ in result.stage_lines()] == [
        "市场概览",
        "趋势分析",
        "类目穿透",
        "竞品分析",
        "评论分析",
        "关键词研究",
        "利润测算",
        "供应商寻源",
        "综合评分",
    ]
    assert "# 选品调研报告" in result.stdout


def test_invalid_model_output_degrades_to_general_answer():
    from research.interface.service import ResearchService

    def broken_llm(prompt: str) -> str:
        return "not json"

    service = ResearchService(llm=broken_llm)
    result = run_cli("随便问一句\n/exit\n", service=service)

    assert result.exit_code == 0
    assert "降级说明" in result.stdout
    assert "意图识别结果无法解析" in result.stdout


def test_question_without_model_returns_readable_notice():
    from research.interface.service import ResearchService

    service = ResearchService()
    result = run_cli("宠物饮水机怎么样？\n/exit\n", service=service)

    assert result.exit_code == 0
    assert result.stderr == ""
    assert "问答服务暂不可用" in result.stdout


def test_web_single_tool_intent_returns_structured_result():
    from research.interface.service import ResearchService
    from research.interface.web import ResearchWebServer

    server = ResearchWebServer(service=ResearchService(llm=_fake_llm("profit")))
    server.start()
    harness = WebHarness(server)
    harness.open_session()
    try:
        status, frames = harness.post_research({"keyword": "宠物饮水机的利润是多少"})
        assert status == 200
        done = final_frame(frames)
        assert done.data["kind"] == "tool"
        assert "profit_margin_percent" in done.data["text"]
        assert done.data["stages"] == []
    finally:
        server.stop()
