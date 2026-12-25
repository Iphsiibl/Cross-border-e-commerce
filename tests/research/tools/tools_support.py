"""T-208 路由单工具查询测试辅助：脱敏离线样本、固定响应 LLM 与工具替身。

所有样本均来自已验收的 T-203～T-207 离线口径，不发起在线请求。
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from research.intent import Intent, IntentResult
from research.margin import FbaFeeEntry, FbaFeeTable
from research.market import MarketSample, MarketSampleItem
from research.score import TrendPoint, TrendSeries
from research.tools import RouteRequest

KEYWORD = "宠物饮水机"
SITE = "US"
CATEGORY = "家居厨房"
EFFECTIVE_FROM = "2026-01-01"
EFFECTIVE_TO = "2026-12-31"
EFFECTIVE_ON = "2026-06-01"

SINGLE_TOOL_KEYS: tuple[str, ...] = (
    "market_overview",
    "trend",
    "category",
    "competitor",
    "review",
    "keyword",
    "profit",
    "supplier",
    "score",
)

MONTHS_24 = tuple(
    [f"2024-{month:02d}" for month in range(1, 13)]
    + [f"2025-{month:02d}" for month in range(1, 13)]
)


def us_fee_table() -> FbaFeeTable:
    """带站点、类目、尺寸档与生效期标记的离线费率表（与 T-206 口径一致）。"""
    return FbaFeeTable(
        version="us-fba-2026.1",
        source="财务离线条率表示例",
        entries=(
            FbaFeeEntry(
                site=SITE,
                category=CATEGORY,
                size_tier="小号标准",
                effective_from=EFFECTIVE_FROM,
                effective_to=EFFECTIVE_TO,
                fulfillment_fee="3.22",
            ),
            FbaFeeEntry(
                site=SITE,
                category=CATEGORY,
                size_tier="大号标准",
                effective_from=EFFECTIVE_FROM,
                effective_to=EFFECTIVE_TO,
                fulfillment_fee="5.68",
            ),
        ),
    )


def profit_additional_params(**overrides: object) -> dict[str, object]:
    """ACC-008 利润示例测算参数：固定 29.99 售价、8.50 成本，明确选择示例。"""
    params: dict[str, object] = {
        "price": "29.99",
        "cost": "8.50",
        "currency": "USD",
        "size_tier": "小号标准",
        "category": CATEGORY,
        "shipping_fee": "0",
        "tax_rate": "0",
        "effective_on": EFFECTIVE_ON,
        "fee_table": us_fee_table(),
        "example": True,
    }
    params.update(overrides)
    return params


def market_sample() -> MarketSample:
    """两条完整商品离线样本：价格 10/30、评分 4/5、评论 100/300、新品 1 件。"""
    return MarketSample(
        items=(
            MarketSampleItem(
                asin="B0ROUTE001",
                title="宠物饮水机 商品 A",
                price="10.00",
                rating="4.0",
                review_count=100,
                brand="Alpha",
                is_new=True,
            ),
            MarketSampleItem(
                asin="B0ROUTE002",
                title="宠物饮水机 商品 B",
                price="30.00",
                rating="5.0",
                review_count=300,
                brand="Beta",
                is_new=False,
            ),
        ),
        available=True,
        source="Amazon 搜索结果（离线样本）",
        data_updated_at="2025-12-01T00:00:00Z",
    )


def market_empty_sample() -> MarketSample:
    """空样本：按 ACC-020 返回字段齐全的空结构，不是工具失败。"""
    return MarketSample(items=(), available=True, source="Amazon 搜索结果（离线样本）")


def trend_series_24() -> TrendSeries:
    """24 个月样本：前 12 月 40、后 12 月 60 -> 比值 1.5，方向 up，增长率 50%。"""
    points = tuple(
        TrendPoint(month, Decimal("40")) for month in MONTHS_24[:12]
    ) + tuple(TrendPoint(month, Decimal("60")) for month in MONTHS_24[12:])
    return TrendSeries(points=points)


def intent_result(
    intent: Intent,
    *,
    keyword: str = KEYWORD,
    marketplace: str = SITE,
    additional_params: dict[str, object] | None = None,
) -> IntentResult:
    """模拟 T-202 的分类结果，用于验证 FR-002 的输入契约。"""
    return IntentResult(
        intent=intent,
        keyword=keyword,
        marketplace=marketplace,
        additional_params=additional_params or {},
    )


def single_tool_requests() -> dict[str, RouteRequest]:
    """九类单工具意图各一条有效离线请求（ACC-008 集成验证）。"""
    return {
        "market_overview": RouteRequest(
            intent="market_overview",
            keyword=KEYWORD,
            marketplace=SITE,
            additional_params={"sample": market_sample()},
        ),
        "trend": RouteRequest(
            intent="trend",
            keyword=KEYWORD,
            marketplace=SITE,
            additional_params={"series": trend_series_24()},
        ),
        "category": RouteRequest(
            intent="category",
            keyword="家居与厨房",
            marketplace=SITE,
            additional_params={"depth": 1},
        ),
        "competitor": RouteRequest(
            intent="competitor",
            keyword=KEYWORD,
            marketplace=SITE,
        ),
        "review": RouteRequest(
            intent="review",
            keyword="B0PET00001",
            marketplace=SITE,
        ),
        "keyword": RouteRequest(
            intent="keyword",
            keyword="pet water fountain",
            marketplace=SITE,
            additional_params={"max_keywords": 5},
        ),
        "profit": RouteRequest(
            intent="profit",
            keyword=KEYWORD,
            marketplace=SITE,
            additional_params=profit_additional_params(),
        ),
        "supplier": RouteRequest(
            intent="supplier",
            keyword=KEYWORD,
            marketplace=SITE,
        ),
        "score": RouteRequest(
            intent="score",
            keyword=KEYWORD,
            marketplace=SITE,
            additional_params={
                "demand": 90,
                "trend": 70,
                "competition": 60,
                "profit": 80,
                "supply_chain": 50,
            },
        ),
    }


class RecordingLLM:
    """可替换的通用问答模型：记录提示词并返回固定回答文本。"""

    def __init__(
        self,
        response: str = "这是通用问答的回答",
        *,
        responder=None,
    ):
        self.calls: list[str] = []
        self._response = response
        self._responder = responder

    def __call__(self, prompt: str) -> object:
        self.calls.append(prompt)
        if self._responder is not None:
            return self._responder(prompt)
        return self._response


@dataclass(frozen=True)
class StructuredStub:
    """工具替身返回的结构化结果，证明路由原样序列化目标工具输出。"""

    tool: str

    def to_dict(self) -> dict[str, Any]:
        return {"tool": self.tool, "structured": True}


class ToolSpy:
    """记录调用参数的工具体：可返回结构化桩或抛出指定异常。"""

    def __init__(
        self,
        name: str,
        *,
        result: object | None = None,
        error: BaseException | None = None,
    ):
        self.name = name
        self.calls: list[dict[str, object]] = []
        self._result = result if result is not None else StructuredStub(name)
        self._error = error

    def __call__(self, **kwargs: object) -> object:
        self.calls.append(dict(kwargs))
        if self._error is not None:
            raise self._error
        return self._result


def make_spies(**overrides: ToolSpy) -> dict[str, ToolSpy]:
    """为九类单工具意图各建一个替身；可用 overrides 替换指定意图。"""
    spies: dict[str, ToolSpy] = {
        key: ToolSpy(key) for key in SINGLE_TOOL_KEYS
    }
    spies.update(overrides)
    return spies


def call_counts(spies: dict[str, ToolSpy]) -> dict[str, int]:
    return {key: len(spy.calls) for key, spy in spies.items()}
