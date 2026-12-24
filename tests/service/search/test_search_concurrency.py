"""T-504 并发与异常释放：异常不泄漏许可，并发只读请求结果互不污染。"""

from search_support import (
    STUDENT_KEY,
    TEACHER_KEY,
    FailingThenBlockingService,
    default_slices,
    make_service,
    post_search,
    run_parallel,
    start_background_request,
)
from service.search import KnowledgeSearchHttpServer, KnowledgeIndex


def test_failed_query_releases_permit_so_two_more_queries_can_run():
    inner = make_service(default_slices())
    failing = FailingThenBlockingService(inner, block_at_least=2)
    server = KnowledgeSearchHttpServer(
        failing, max_concurrent=2, queue_timeout=5.0
    )

    with server:
        first = post_search(
            server.url, {"query": "bad-query"}, api_key=STUDENT_KEY
        )
        assert first.status == 503
        assert server.gate.active_count == 0

        thread1, holder1 = start_background_request(
            url=server.url,
            payload={"query": "退款后还剩多少钱"},
            api_key=STUDENT_KEY,
        )
        thread2, holder2 = start_background_request(
            url=server.url,
            payload={"query": "paid_cents"},
            api_key=STUDENT_KEY,
        )
        try:
            assert failing.all_blocked_entered.wait(timeout=5.0)
            assert failing.active == 2
            assert failing.max_active == 2
        finally:
            failing.release.set()
            thread1.join(timeout=5.0)
            thread2.join(timeout=5.0)

        assert holder1["result"].status == 200
        assert holder2["result"].status == 200
        assert server.gate.active_count == 0


def test_concurrent_readonly_searches_keep_role_results_isolated():
    service = make_service(default_slices())
    with KnowledgeSearchHttpServer(service, max_concurrent=2) as server:
        for _ in range(5):
            results = run_parallel(
                [
                    lambda: post_search(
                        server.url,
                        {"query": "退款后还剩多少钱", "limit": 10},
                        api_key=STUDENT_KEY,
                    ),
                    lambda: post_search(
                        server.url,
                        {"query": "退款后还剩多少钱", "limit": 10},
                        api_key=TEACHER_KEY,
                    ),
                ]
            )
            student, teacher = results
            assert student.status == 200
            assert teacher.status == 200
            assert {hit["role"] for hit in student.body["hits"]} == {"student"}
            assert {hit["role"] for hit in teacher.body["hits"]} == {
                "student",
                "teacher",
            }
            assert student.body["validation"]["role"] == "student"
            assert teacher.body["validation"]["role"] == "teacher"


def test_index_and_rule_filtering_are_read_only_and_repeatable():
    slices = default_slices()
    index = KnowledgeIndex(slices)
    snapshot = tuple(slices)
    assert tuple(index.slices) == snapshot

    service = make_service(slices)
    first = service.search("paid_cents", 10, api_key=STUDENT_KEY).to_dict()
    second = service.search("paid_cents", 10, api_key=STUDENT_KEY).to_dict()
    assert first == second
    assert tuple(index.slices) == snapshot
