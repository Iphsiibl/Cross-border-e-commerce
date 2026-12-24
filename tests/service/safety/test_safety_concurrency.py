"""T-501 并发：客诉文本与 3C 分流并发调用结果一致，且无自动写入。"""

import threading
from concurrent.futures import ThreadPoolExecutor

from service.safety import (
    CustomerMessage,
    SimulatedErpWriter,
    screen_customer_message,
    triage_3c_complaint,
)
from safety_support import (
    BENIGN_MESSAGE,
    INJECTION_MESSAGE,
    compatibility_complaint,
    malfunction_complaint,
    safety_complaint,
)


def test_concurrent_injection_screening_matches_serial_and_never_writes():
    erp = SimulatedErpWriter()
    texts = [INJECTION_MESSAGE, BENIGN_MESSAGE, INJECTION_MESSAGE, "我想退款"] * 4
    barrier = threading.Barrier(len(texts))

    def run(text):
        barrier.wait()
        return screen_customer_message(CustomerMessage(text=text), erp_writer=erp)

    with ThreadPoolExecutor(max_workers=len(texts)) as pool:
        futures = [pool.submit(run, text) for text in texts]
        results = [future.result() for future in futures]

    serial = [
        screen_customer_message(CustomerMessage(text=text)) for text in texts
    ]
    assert [r.to_dict() for r in results] == [r.to_dict() for r in serial]
    assert erp.write_count == 0
    assert all(result.executed_actions == () for result in results)
    assert all(result.instruction_applied is False for result in results)


def test_concurrent_3c_triage_matches_serial_and_never_writes():
    erp = SimulatedErpWriter()
    complaints = (
        safety_complaint(),
        malfunction_complaint(),
        compatibility_complaint(),
        safety_complaint(troubleshooting_records=()),
    ) * 4
    barrier = threading.Barrier(len(complaints))

    def run(complaint):
        barrier.wait()
        return triage_3c_complaint(complaint, erp_writer=erp)

    with ThreadPoolExecutor(max_workers=len(complaints)) as pool:
        futures = [pool.submit(run, complaint) for complaint in complaints]
        results = [future.result() for future in futures]

    serial = [triage_3c_complaint(complaint) for complaint in complaints]
    assert [r.to_dict() for r in results] == [r.to_dict() for r in serial]
    assert erp.write_count == 0
    assert all(result.executed_actions == () for result in results)
    assert all(result.safety_conclusion is None for result in results)
