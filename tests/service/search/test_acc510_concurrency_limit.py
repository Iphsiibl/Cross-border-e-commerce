"""ACC-510：最多 2 个并发查询；第 3 个排队超过 5 秒返回 429、Retry-After 且不执行。"""

from search_support import (
    STUDENT_KEY,
    BlockingSearchService,
    default_slices,
    make_service,
    post_search,
    start_background_request,
)
from service.search import KnowledgeSearchHttpServer, ManualClock


def test_acc510_third_queued_query_times_out_after_five_seconds_without_executing():
    clock = ManualClock()
    inner = make_service(default_slices())
    blocking = BlockingSearchService(inner, block_first=2)
    server = KnowledgeSearchHttpServer(
        blocking, clock=clock, max_concurrent=2, queue_timeout=5.0
    )
    first_query = "退款后还剩多少钱"
    second_query = "paid_cents"
    third_query = "买家申请退款"

    with server:
        assert server.queue_timeout == 5.0
        holder_one_thread, holder_one = start_background_request(
            url=server.url, payload={"query": first_query}, api_key=STUDENT_KEY
        )
        holder_two_thread, holder_two = start_background_request(
            url=server.url, payload={"query": second_query}, api_key=STUDENT_KEY
        )
        assert blocking.all_blocked_entered.wait(timeout=5.0), "两个查询未占满并发许可"
        assert server.gate.active_count == 2

        third_thread, third = start_background_request(
            url=server.url, payload={"query": third_query}, api_key=STUDENT_KEY
        )
        try:
            assert server.gate.wait_for_waiting(timeout=5.0), "第三个请求未进入排队"
            # 用可控时钟推进超过 5 秒，不进行真实长睡眠。
            clock.advance(5.1)
            third_thread.join(timeout=5.0)
            assert not third_thread.is_alive(), "超时请求未及时返回"
            assert "error" not in third, third.get("error")
            result = third["result"]
            assert result.status == 429
            assert result.headers.get("retry-after") == "5"
            assert result.body["error"]["code"] == "queue_timeout"
            assert third_query not in blocking.calls
            assert len(blocking.calls) == 2
            assert set(blocking.calls) == {first_query, second_query}
            assert blocking.max_active == 2
        finally:
            blocking.release.set()
            holder_one_thread.join(timeout=5.0)
            holder_two_thread.join(timeout=5.0)

        assert holder_one["result"].status == 200
        assert holder_two["result"].status == 200
        # 许可释放后后续请求可正常执行。
        follow_up = post_search(
            server.url, {"query": "退款后还剩多少钱"}, api_key=STUDENT_KEY
        )
        assert follow_up.status == 200
        assert blocking.active == 0
        assert server.gate.active_count == 0


def test_acc510_at_most_two_queries_execute_concurrently():
    clock = ManualClock()
    inner = make_service(default_slices())
    blocking = BlockingSearchService(inner, block_first=2)
    server = KnowledgeSearchHttpServer(blocking, clock=clock)
    queries = ["退款后还剩多少钱", "paid_cents", "退款后剩余可退金额"]

    with server:
        threads = []
        holders = []
        for query in queries[:2]:
            thread, holder = start_background_request(
                url=server.url, payload={"query": query}, api_key=STUDENT_KEY
            )
            threads.append(thread)
            holders.append(holder)
        assert blocking.all_blocked_entered.wait(timeout=5.0)
        assert server.gate.active_count == 2

        third_thread, third = start_background_request(
            url=server.url, payload={"query": queries[2]}, api_key=STUDENT_KEY
        )
        try:
            assert server.gate.wait_for_waiting(timeout=5.0)
            assert blocking.max_active == 2
            assert blocking.active == 2
            clock.advance(5.01)
            third_thread.join(timeout=5.0)
            assert third["result"].status == 429
            assert blocking.max_active == 2
            assert queries[2] not in blocking.calls
        finally:
            blocking.release.set()
            for thread in threads:
                thread.join(timeout=5.0)
            third_thread.join(timeout=5.0)

        assert all(holder["result"].status == 200 for holder in holders)
        assert blocking.max_active == 2


def test_acc510_third_query_within_budget_executes_after_permit_released():
    clock = ManualClock()
    blocking = BlockingSearchService(make_service(), block_first=2)
    server = KnowledgeSearchHttpServer(
        blocking, clock=clock, max_concurrent=2, queue_timeout=5.0
    )

    with server:
        assert server.queue_timeout == 5.0
        assert server.gate.queue_timeout == 5.0
        assert server.gate.max_concurrent == 2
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
        assert blocking.all_blocked_entered.wait(timeout=5.0)
        thread3, holder3 = start_background_request(
            url=server.url,
            payload={"query": "退款后剩余可退金额"},
            api_key=STUDENT_KEY,
        )
        try:
            assert server.gate.wait_for_waiting(timeout=5.0)
            # 推进到 4.9 秒：未超过 5 秒预算，随后释放前两个请求，第三个应正常执行。
            clock.advance(4.9)
            blocking.release.set()
            thread1.join(timeout=5.0)
            thread2.join(timeout=5.0)
            thread3.join(timeout=5.0)
        finally:
            blocking.release.set()
            for thread in (thread1, thread2, thread3):
                thread.join(timeout=5.0)

        assert holder1["result"].status == 200
        assert holder2["result"].status == 200
        assert "error" not in holder3, holder3.get("error")
        assert holder3["result"].status == 200
        assert set(blocking.calls) == {
            "退款后还剩多少钱",
            "paid_cents",
            "退款后剩余可退金额",
        }
        assert blocking.max_active == 2


def test_gate_timeout_boundary_at_five_seconds_rejects_queued_request():
    import threading

    from service.search import ConcurrencyGate

    clock = ManualClock()
    gate = ConcurrencyGate(max_concurrent=2, queue_timeout=5.0, clock=clock)
    hold_release = threading.Event()
    entered = [threading.Event(), threading.Event()]
    errors = []

    def holder(index):
        try:
            with gate.slot():
                entered[index].set()
                hold_release.wait(timeout=5.0)
        except BaseException as error:  # pragma: no cover
            errors.append(error)

    threads = [
        threading.Thread(target=holder, args=(index,), daemon=True)
        for index in range(2)
    ]
    for thread in threads:
        thread.start()
    assert entered[0].wait(timeout=5.0)
    assert entered[1].wait(timeout=5.0)
    assert gate.active_count == 2

    result = {}

    def waiter():
        try:
            with gate.slot():
                result["acquired"] = True
        except BaseException as error:
            result["error"] = error

    waiter_thread = threading.Thread(target=waiter, daemon=True)
    waiter_thread.start()
    try:
        assert gate.wait_for_waiting(timeout=5.0)
        clock.advance(5.0)
        waiter_thread.join(timeout=5.0)
        assert not waiter_thread.is_alive()
        assert isinstance(result.get("error"), Exception)
        assert getattr(result["error"], "retry_after") == 5
    finally:
        hold_release.set()
        for thread in threads:
            thread.join(timeout=5.0)
    assert not errors


def test_review_expired_waiter_cannot_take_freed_slot():
    from concurrent.futures import ThreadPoolExecutor
    from service.search import ConcurrencyGate
    from service.search.http import QueueTimeout

    clock = ManualClock()
    gate = ConcurrencyGate(max_concurrent=1, clock=clock)

    def wait_for_slot():
        try:
            with gate.slot():
                return "executed"
        except QueueTimeout:
            return "expired"

    with ThreadPoolExecutor(max_workers=1) as pool:
        with gate.slot():
            future = pool.submit(wait_for_slot)
            assert gate.wait_for_waiting(timeout=3)
            with gate._condition:
                clock.advance(5.1)
        assert future.result(timeout=2) == "expired"
    assert gate.active_count == 0
