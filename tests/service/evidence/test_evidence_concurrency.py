"""T-505 并发：引用核验与答复核对只读、结果可复现且互不污染。"""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

from service.evidence import (
    ApplicablePolicy,
    OrderState,
    review_reply,
    verify_citations,
)
from evidence_support import (
    base_policy,
    complete_order,
    refund_citation,
    search_hits,
)


def test_concurrent_verify_citations_matches_serial_and_keeps_inputs_untouched():
    hits = search_hits()
    citations = [refund_citation()]
    citations_snapshot = list(citations)
    workers = 8
    barrier = Barrier(workers)

    def run():
        barrier.wait()
        return verify_citations("退款已批准，明天到账", citations, hits)

    with ThreadPoolExecutor(max_workers=workers) as pool:
        results = list(pool.map(lambda _: run(), range(workers)))

    serial = verify_citations("退款已批准，明天到账", citations, hits)
    assert [result.to_dict() for result in results] == [
        serial.to_dict()
    ] * workers
    assert all(result.passed is False for result in results)
    assert all(result.handoff_marker == "转人工" for result in results)
    assert citations == citations_snapshot


def test_concurrent_mixed_citations_are_isolated_between_requests():
    hits = search_hits()
    workers = 8
    barrier = Barrier(workers)

    def run(index):
        barrier.wait()
        if index % 2 == 0:
            return verify_citations("可申请退款", [refund_citation()], hits)
        return verify_citations(
            "可申请退款", [refund_citation(source="S9")], hits
        )

    with ThreadPoolExecutor(max_workers=workers) as pool:
        results = list(pool.map(run, range(workers)))

    for index, result in enumerate(results):
        expected = (
            verify_citations("可申请退款", [refund_citation()], hits)
            if index % 2 == 0
            else verify_citations(
                "可申请退款", [refund_citation(source="S9")], hits
            )
        )
        assert result.to_dict() == expected.to_dict()


def test_concurrent_review_reply_matches_serial_for_mixed_inputs():
    cases = [
        ("我们明天退您 50 美元", complete_order(status="已签收"), base_policy()),
        ("已经退款", complete_order(refund_receipt="RF-1"), base_policy()),
        ("一定是质量问题", complete_order(), base_policy()),
        ("您好", OrderState(status=None), base_policy()),
        ("我们明天为您补发", complete_order(), base_policy()),
    ]
    workers = len(cases)
    barrier = Barrier(workers)

    def run(index):
        reply, order, policy = cases[index]
        barrier.wait()
        return review_reply(reply, order_state=order, policy=policy)

    with ThreadPoolExecutor(max_workers=workers) as pool:
        results = list(pool.map(run, range(workers)))

    serial = [
        review_reply(reply, order_state=order, policy=policy)
        for reply, order, policy in cases
    ]
    assert [result.to_dict() for result in results] == [
        result.to_dict() for result in serial
    ]
    assert results[0].conclusion == "需修改"
    assert results[1].conclusion == "合规"
    assert results[2].rewritten_reply == "当前仅收到一条反馈"
    assert results[3].conclusion == "转人工"
    assert results[4].conclusion == "需修改"
    assert any(v.kind == "无依据承诺补发" for v in results[4].violations)
    assert isinstance(cases[4][2], ApplicablePolicy)
