"""ACC-509：字段名精确命中与业务语义召回均返回，且标注 score 是相似度。"""

import hashlib

from search_support import (
    FIELD_TEXT,
    REFUND_TEXT,
    STUDENT_KEY,
    make_service,
    post_search,
)
from service.search import KnowledgeSearchHttpServer


def test_acc509_exact_identifier_hit_has_complete_provenance():
    service = make_service()
    with KnowledgeSearchHttpServer(service) as server:
        response = post_search(
            server.url,
            {"query": "paid_cents", "limit": 10},
            api_key=STUDENT_KEY,
        )

    assert response.status == 200
    hits = response.body["hits"]
    assert hits
    field_hit = next(hit for hit in hits if hit["id"] == "KN-FIELD")
    required = {
        "id",
        "score",
        "source",
        "title",
        "section",
        "text",
        "role",
        "sha256",
        "version",
    }
    assert required <= set(field_hit)
    assert field_hit["text"] == FIELD_TEXT
    assert field_hit["source"] == "S-002"
    assert field_hit["section"] == "3.1"
    assert field_hit["version"] == "v1"
    assert field_hit["sha256"] == hashlib.sha256(
        FIELD_TEXT.encode("utf-8")
    ).hexdigest()
    assert field_hit["role"] == "student"
    assert field_hit["status"] == "published"
    assert 0.0 < field_hit["score"] <= 1.0


def test_acc509_semantic_query_returns_refund_recall_result():
    service = make_service()
    with KnowledgeSearchHttpServer(service) as server:
        response = post_search(
            server.url,
            {"query": "退款后还剩多少钱", "limit": 10},
            api_key=STUDENT_KEY,
        )

    assert response.status == 200
    hits = response.body["hits"]
    assert hits
    refund_hit = next(hit for hit in hits if hit["id"] == "KN-REFUND")
    assert refund_hit["text"] == REFUND_TEXT
    assert refund_hit["source"] == "S-001"
    assert refund_hit["section"] == "4.2"
    assert refund_hit["version"] == "v1"
    assert refund_hit["sha256"] == hashlib.sha256(
        REFUND_TEXT.encode("utf-8")
    ).hexdigest()
    assert 0.0 < refund_hit["score"] <= 1.0


def test_acc509_validation_marks_score_as_similarity_not_accuracy():
    service = make_service()
    with KnowledgeSearchHttpServer(service) as server:
        response = post_search(
            server.url,
            {"query": "退款后还剩多少钱", "limit": 10},
            api_key=STUDENT_KEY,
        )

    assert response.status == 200
    validation = response.body["validation"]
    assert validation["score_semantics"] == "similarity"
    assert "相似度" in validation["score_note"]
    assert "正确率" in validation["score_note"]
    assert validation["score_note"] == "score 是向量相似度，不是答案正确率"
    assert validation["vector_version"]
