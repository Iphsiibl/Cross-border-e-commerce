"""ACC-511：命中的 draft/withdrawn 切片被过滤并在校验结论列出数量。"""

from datetime import date

from search_support import (
    CATEGORY,
    REGION,
    STUDENT_KEY,
    make_service,
    make_slice,
    post_search,
)
from service.search import KnowledgeSearchHttpServer


def test_acc511_draft_and_withdrawn_slices_filtered_and_counted():
    slices = [
        make_slice(
            "KN-OK",
            text="买家申请退款后，剩余可退金额按净实收计算。",
            status="published",
        ),
        make_slice(
            "KN-DRAFT",
            text="买家申请退款后，剩余可退金额草稿规则。",
            status="draft",
        ),
        make_slice(
            "KN-WITHDRAWN",
            text="买家申请退款后，剩余可退金额撤回规则。",
            status="withdrawn",
        ),
    ]
    service = make_service(slices)
    with KnowledgeSearchHttpServer(service) as server:
        response = post_search(
            server.url,
            {"query": "退款后还剩多少钱", "limit": 10},
            api_key=STUDENT_KEY,
        )

    assert response.status == 200
    hits = response.body["hits"]
    assert [hit["id"] for hit in hits] == ["KN-OK"]
    validation = response.body["validation"]
    assert validation["filtered_count"] == 2
    assert validation["filtered_needs_review_count"] == 0
    assert validation["filtered_status_counts"]["draft"] == 1
    assert validation["filtered_status_counts"]["withdrawn"] == 1
    assert validation["filtered_status_counts"]["missing"] == 0


def test_http_missing_status_slice_is_filtered_and_counted_as_missing():
    slices = [
        make_slice(
            "KN-OK",
            text="买家申请退款后，剩余可退金额按净实收计算。",
            status="published",
        ),
        make_slice(
            "KN-NO-STATUS",
            text="买家申请退款后，剩余可退金额缺少状态规则。",
            status=None,
        ),
        make_slice(
            "KN-BLANK-STATUS",
            text="买家申请退款后，剩余可退金额空白状态规则。",
            status="   ",
        ),
    ]
    service = make_service(slices)
    with KnowledgeSearchHttpServer(service) as server:
        response = post_search(
            server.url,
            {"query": "退款后还剩多少钱", "limit": 10},
            api_key=STUDENT_KEY,
        )

    assert response.status == 200
    assert [hit["id"] for hit in response.body["hits"]] == ["KN-OK"]
    validation = response.body["validation"]
    assert validation["filtered_count"] == 2
    assert validation["filtered_status_counts"]["missing"] == 2
    assert validation["filtered_status_counts"]["draft"] == 0
    assert validation["filtered_status_counts"]["withdrawn"] == 0


def test_http_filters_missing_version_source_region_and_placeholder_expiry():
    slices = [
        make_slice(
            "KN-OK",
            text="买家申请退款后，剩余可退金额按净实收计算。",
            status="published",
            version="v1",
            source="S-001",
            region=REGION,
            category=CATEGORY,
        ),
        make_slice(
            "KN-NO-VERSION",
            text="买家申请退款后，剩余可退金额缺版本规则。",
            version=None,
        ),
        make_slice(
            "KN-NO-SOURCE",
            text="买家申请退款后，剩余可退金额缺来源规则。",
            source=None,
        ),
        make_slice(
            "KN-EU",
            text="买家申请退款后，剩余可退金额欧盟规则。",
            region="EU",
        ),
        make_slice(
            "KN-NEEDS-REVIEW",
            text="买家申请退款后，剩余可退金额占位有效期规则。",
            effective_to=date(9999, 12, 31),
        ),
    ]
    service = make_service(slices)
    with KnowledgeSearchHttpServer(service) as server:
        response = post_search(
            server.url,
            {"query": "退款后还剩多少钱", "limit": 10},
            api_key=STUDENT_KEY,
        )

    assert response.status == 200
    assert [hit["id"] for hit in response.body["hits"]] == ["KN-OK"]
    validation = response.body["validation"]
    assert validation["filtered_count"] == 4
    assert validation["filtered_needs_review_count"] == 1
    assert sum(validation["filtered_status_counts"].values()) == 0
