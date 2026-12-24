"""T-504 边界与异常：HTTP 入口错误、limit 上限、不可用转人工、回环绑定与关闭。"""

import urllib.error
import urllib.request

import pytest

from search_support import (
    STUDENT_KEY,
    make_service,
    make_slice,
    post_search,
)
from service.search import (
    DEFAULT_LIMIT,
    MAX_LIMIT,
    KnowledgeSearchHttpServer,
    SearchInputError,
    SearchUnavailableError,
)


def test_http_server_only_binds_loopback_and_stops_cleanly():
    service = make_service()
    with pytest.raises(ValueError):
        KnowledgeSearchHttpServer(service, host="0.0.0.0")

    server = KnowledgeSearchHttpServer(service)
    assert server.host == "127.0.0.1"
    assert not server.is_running
    with server:
        assert server.is_running
        result = post_search(
            server.url, {"query": "paid_cents"}, api_key=STUDENT_KEY
        )
        assert result.status == 200
        bound_host = server.bound_host
        assert bound_host == "127.0.0.1"
    assert not server.is_running
    # 服务关闭后端口不再接受连接。
    with pytest.raises((urllib.error.URLError, ConnectionError, OSError)):
        urllib.request.urlopen(
            urllib.request.Request(server.url, data=b"{}", method="POST"),
            timeout=1.0,
        )


def test_server_stop_without_start_closes_socket_and_is_idempotent():
    server = KnowledgeSearchHttpServer(make_service())

    server.stop()

    assert not server.is_running
    server.stop()
    assert not server.is_running


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"query": ""},
        {"query": "   "},
        {"query": 123},
        {"query": "paid_cents", "limit": 0},
        {"query": "paid_cents", "limit": -1},
        {"query": "paid_cents", "limit": True},
        {"query": "paid_cents", "limit": "10"},
        {"query": "paid_cents", "limit": 2.5},
    ],
)
def test_invalid_request_payload_returns_readable_400(payload):
    service = make_service()
    with KnowledgeSearchHttpServer(service) as server:
        response = post_search(server.url, payload, api_key=STUDENT_KEY)

    assert response.status == 400
    assert response.body["error"]["code"] == "invalid_request"
    assert response.body["error"]["message"]


def test_malformed_json_and_non_object_json_return_400():
    service = make_service()
    with KnowledgeSearchHttpServer(service) as server:
        malformed = post_search_raw(server, "{not-json")
        array_body = post_search_raw(server, "[1, 2, 3]")

    assert malformed.status == 400
    assert malformed.body["error"]["code"] == "invalid_request"
    assert array_body.status == 400
    assert array_body.body["error"]["code"] == "invalid_request"


def post_search_raw(server, raw: str):
    from search_support import http_call

    return http_call(
        "POST",
        server.url,
        raw_body=raw,
        api_key=STUDENT_KEY,
    )


def test_unknown_path_returns_404_and_get_returns_405():
    from search_support import http_call

    service = make_service()
    with KnowledgeSearchHttpServer(service) as server:
        base = f"http://127.0.0.1:{server.port}"
        not_found = http_call(
            "POST", f"{base}/data-lab/knowledge/other", payload={"query": "x"}
        )
        method_not_allowed = http_call("GET", server.url)

    assert not_found.status == 404
    assert not_found.body["error"]["code"] == "not_found"
    assert method_not_allowed.status == 405
    assert method_not_allowed.body["error"]["code"] == "method_not_allowed"


def test_limit_over_service_max_is_capped_and_explained():
    slices = [
        make_slice(
            f"KN-{index:02d}",
            text=f"订单字段 paid_cents 规则 {index}",
            source="S-002",
            section="3.1",
        )
        for index in range(MAX_LIMIT + 5)
    ]
    service = make_service(slices)
    with KnowledgeSearchHttpServer(service) as server:
        capped = post_search(
            server.url,
            {"query": "paid_cents", "limit": MAX_LIMIT + 30},
            api_key=STUDENT_KEY,
        )
        defaulted = post_search(
            server.url, {"query": "paid_cents"}, api_key=STUDENT_KEY
        )
        exact = post_search(
            server.url,
            {"query": "paid_cents", "limit": 3},
            api_key=STUDENT_KEY,
        )

    assert capped.status == 200
    assert len(capped.body["hits"]) == MAX_LIMIT
    validation = capped.body["validation"]
    assert validation["limit_requested"] == MAX_LIMIT + 30
    assert validation["limit_applied"] == MAX_LIMIT
    assert validation["limit_capped"] is True
    assert any(str(MAX_LIMIT) in note and "上限" in note for note in validation["notes"])
    assert defaulted.status == 200
    assert defaulted.body["validation"]["limit_requested"] == DEFAULT_LIMIT
    assert defaulted.body["validation"]["limit_applied"] == DEFAULT_LIMIT
    assert len(defaulted.body["hits"]) == DEFAULT_LIMIT
    assert exact.status == 200
    assert len(exact.body["hits"]) == 3
    assert exact.body["validation"]["limit_capped"] is False


def test_empty_index_returns_empty_hits_with_validation():
    service = make_service([])
    with KnowledgeSearchHttpServer(service) as server:
        response = post_search(
            server.url, {"query": "paid_cents"}, api_key=STUDENT_KEY
        )

    assert response.status == 200
    assert response.body["hits"] == []
    assert response.body["validation"]["filtered_count"] == 0
    assert response.body["validation"]["score_semantics"] == "similarity"


def test_search_unavailable_returns_readable_503_and_human_handoff():
    class UnavailableService:
        def search(self, query, limit=None, *, api_key):
            raise SearchUnavailableError("知识检索服务暂不可用，请转人工处理")

    with KnowledgeSearchHttpServer(UnavailableService()) as server:
        response = post_search(
            server.url, {"query": "paid_cents"}, api_key=STUDENT_KEY
        )

    assert response.status == 503
    assert response.body["error"]["code"] == "search_unavailable"
    assert "转人工" in response.body["error"]["message"]
    assert response.body["escalate_to_human"] is True


def test_service_rejects_invalid_configuration_and_context():
    with pytest.raises(SearchInputError):
        make_service(api_keys={"key": "owner"})
    with pytest.raises(SearchInputError):
        make_service(api_keys={"": "student"})
    with pytest.raises(SearchInputError):
        make_service(max_limit=0)
    with pytest.raises(SearchInputError):
        make_service(default_limit=MAX_LIMIT + 1)
    with pytest.raises(SearchInputError):
        make_service(region=" ")
    with pytest.raises(SearchInputError):
        make_slice("KN-BAD-ROLE", role="teacherx")
    with pytest.raises(SearchInputError):
        make_slice("KN-BAD-SHA", sha256="")
