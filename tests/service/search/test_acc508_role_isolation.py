"""ACC-508：角色由服务端密钥判定，学生只见 student 切片，教师可见全部切片。"""

from search_support import (
    SEARCH_PATH,
    STUDENT_KEY,
    TEACHER_KEY,
    make_service,
    post_search,
)
from service.search import KnowledgeSearchHttpServer


def test_acc508_student_key_returns_only_student_and_teacher_key_returns_both():
    service = make_service()
    with KnowledgeSearchHttpServer(service) as server:
        student = post_search(
            server.url,
            {"query": "退款后还剩多少钱", "limit": 10},
            api_key=STUDENT_KEY,
        )
        teacher = post_search(
            server.url,
            {"query": "退款后还剩多少钱", "limit": 10},
            api_key=TEACHER_KEY,
        )

    assert student.status == 200
    assert teacher.status == 200
    assert student.body["hits"], "学生密钥应命中已发布切片"
    assert {hit["role"] for hit in student.body["hits"]} == {"student"}
    assert {hit["role"] for hit in teacher.body["hits"]} == {
        "student",
        "teacher",
    }
    assert student.body["validation"]["role"] == "student"
    assert teacher.body["validation"]["role"] == "teacher"


def test_acc508_json_role_teacher_cannot_escalate_student_key():
    service = make_service()
    with KnowledgeSearchHttpServer(service) as server:
        response = post_search(
            server.url,
            {"query": "退款后还剩多少钱", "limit": 10, "role": "teacher"},
            api_key=STUDENT_KEY,
        )

    assert response.status == 200
    assert response.body["hits"]
    assert {hit["role"] for hit in response.body["hits"]} == {"student"}
    assert response.body["validation"]["role"] == "student"
    assert all(hit["id"] != "KN-TEACHER" for hit in response.body["hits"])


def test_acc508_json_role_cannot_downgrade_or_override_teacher_key():
    service = make_service()
    with KnowledgeSearchHttpServer(service) as server:
        response = post_search(
            server.url,
            {"query": "退款后还剩多少钱", "limit": 10, "role": "student"},
            api_key=TEACHER_KEY,
        )

    assert response.status == 200
    assert {hit["role"] for hit in response.body["hits"]} == {
        "student",
        "teacher",
    }
    assert response.body["validation"]["role"] == "teacher"


def test_acc508_missing_or_unknown_api_key_is_rejected_without_leaking_secret():
    service = make_service()
    secret = "unknown-secret-key-xyz"
    with KnowledgeSearchHttpServer(service) as server:
        missing = post_search(
            server.url, {"query": "paid_cents"}, api_key=None
        )
        unknown = post_search(
            server.url, {"query": "paid_cents"}, api_key=secret
        )

    assert missing.status == 401
    assert unknown.status == 401
    assert "hits" not in missing.body
    assert "hits" not in unknown.body
    assert secret not in unknown.raw
    assert missing.body["error"]["code"] == "unauthorized"
    assert unknown.body["error"]["code"] == "unauthorized"


def test_acc508_endpoint_path_is_the_contract_path():
    service = make_service()
    with KnowledgeSearchHttpServer(service) as server:
        assert server.url.endswith(SEARCH_PATH)
        response = post_search(
            server.url, {"query": "paid_cents"}, api_key=STUDENT_KEY
        )

    assert response.status == 200
