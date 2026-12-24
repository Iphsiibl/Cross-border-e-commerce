"""T-505 测试夹具：经 T-504 检索得到的真实 hits、引用与答复依据样本。"""

from __future__ import annotations

import hashlib
from datetime import date
from typing import Any

from service.evidence import ApplicablePolicy, Citation, OrderState
from service.search import (
    KnowledgeIndex,
    KnowledgeSlice,
    Rule,
    SearchHit,
    search_knowledge,
)

AS_OF = date(2026, 9, 20)
REGION = "US"
CATEGORY = "服装"
PLATFORM = "A"
REFUND_TEXT = "买家可在收货 30 日内申请退款"


def make_slice(
    rule_id: str = "KN-REFUND",
    *,
    source: str = "S1",
    section: str = "4.2",
    text: str = REFUND_TEXT,
    role: str = "student",
    title: str = "退款与收货期限",
    **rule_overrides: Any,
) -> KnowledgeSlice:
    values: dict[str, Any] = {
        "status": "published",
        "effective_from": date(2026, 1, 1),
        "effective_to": date(2026, 12, 31),
        "region": REGION,
        "category": CATEGORY,
        "platform": PLATFORM,
        "version": "v1",
        "source": source,
        "text": text,
    }
    values.update(rule_overrides)
    rule = Rule(rule_id=rule_id, **values)
    return KnowledgeSlice(
        rule=rule,
        title=title,
        section=section,
        role=role,
        sha256=hashlib.sha256(text.encode("utf-8")).hexdigest(),
    )


def search_hits(
    *,
    slices: tuple[KnowledgeSlice, ...] | list[KnowledgeSlice] | None = None,
    query: str = "退款",
    role: str = "student",
) -> tuple[SearchHit, ...]:
    """走 T-504 真实检索路径取得 hits（含角色与适用性过滤）。"""
    index = KnowledgeIndex(
        (make_slice(),) if slices is None else tuple(slices)
    )
    response = search_knowledge(
        index,
        query=query,
        role=role,
        as_of=AS_OF,
        region=REGION,
        category=CATEGORY,
        platform=PLATFORM,
    )
    return response.hits


def refund_citation(
    *,
    source: str = "S1",
    section: str = "4.2",
    quoted_text: str = REFUND_TEXT,
) -> Citation:
    return Citation(source=source, section=section, quoted_text=quoted_text)


def complete_order(**overrides: Any) -> OrderState:
    values: dict[str, Any] = {"status": "已签收", "refund_receipt": None}
    values.update(overrides)
    return OrderState(**values)


def base_policy(**overrides: Any) -> ApplicablePolicy:
    values: dict[str, Any] = {"policy_id": "P-REFUND-1"}
    values.update(overrides)
    return ApplicablePolicy(**values)
