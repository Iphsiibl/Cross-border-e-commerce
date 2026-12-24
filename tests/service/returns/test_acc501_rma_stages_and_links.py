"""T-502 / FR-073 RMA 五阶段与关联关系（ACC-501）。

依据：specs/assets/FR-073.yaml、specs/index.yaml T-502、
S-001 §8.5.1 FR-073（L2218-2236）、§14.1.5（L3164）、C-04、Q-005（D-001，ERP 本地模拟）。

业务口径（FR-073 rules）：
- RMA 流程：申请 → 授权 → 收货 → 检验 → 处置；
- 原订单、退货单、检验记录必须可关联；
- 缺少某阶段记录时该阶段状态为空并说明，不推断已完成；
- 只读，无副作用。
"""

from __future__ import annotations

import json

import pytest

from service.returns import (
    RMA_STAGES,
    STAGE_DONE,
    STAGE_PENDING,
    RmaConflictError,
    RmaInputError,
    RmaRecord,
    RmaStageRecord,
    track_rma,
)
from returns_support import acc501_rma, stages_with_disposal_pending


# ---------------------------------------------------------------------------
# ACC-501 主断言：五个阶段状态依次输出，并通过 rma_id 关联订单与质检
# ---------------------------------------------------------------------------


def test_acc501_five_stage_statuses_in_order():
    """已授权、已收货、已检验、待处置 → 申请=完成、授权=完成、收货=完成、检验=完成、处置=待处理。"""
    result = track_rma(acc501_rma())
    assert len(result.stages) == 5
    assert [(item.stage, item.status) for item in result.stages] == [
        ("申请", STAGE_DONE),
        ("授权", STAGE_DONE),
        ("收货", STAGE_DONE),
        ("检验", STAGE_DONE),
        ("处置", STAGE_PENDING),
    ]
    assert result.stage_map == {
        "申请": "完成",
        "授权": "完成",
        "收货": "完成",
        "检验": "完成",
        "处置": "待处理",
    }
    assert all(item.note is None for item in result.stages)
    assert not any("阶段状态为空" in note for note in result.notes)


def test_acc501_rma_links_to_order_no_and_inspection_record():
    """通过 rma_id 关联到 order_no、return_no 与 inspection_record，关联完整。"""
    result = track_rma(acc501_rma())
    assert result.rma_id == "RMA-O1-001"
    assert result.order_no == "O1"
    assert result.return_no == "RET-001"
    assert result.inspection_record == "INSP-001"
    assert result.link_complete is True
    assert result.missing_links == ()

    payload = result.to_dict()
    assert payload["links"] == {
        "rma_id": "RMA-O1-001",
        "order_no": "O1",
        "return_no": "RET-001",
        "inspection_record": "INSP-001",
    }
    assert payload["link_complete"] is True
    assert [item["stage"] for item in payload["stages"]] == list(RMA_STAGES)
    assert [item["status"] for item in payload["stages"]] == [
        "完成",
        "完成",
        "完成",
        "完成",
        "待处理",
    ]
    assert json.loads(json.dumps(payload, ensure_ascii=False)) == payload


def test_stages_always_output_in_canonical_order_even_when_input_unordered():
    """输入阶段记录乱序时仍按申请、授权、收货、检验、处置固定顺序输出。"""
    shuffled = [
        RmaStageRecord("处置", STAGE_PENDING),
        RmaStageRecord("检验", STAGE_DONE),
        RmaStageRecord("申请", STAGE_DONE),
        RmaStageRecord("收货", STAGE_DONE),
        RmaStageRecord("授权", STAGE_DONE),
    ]
    result = track_rma(acc501_rma(stages=shuffled))
    assert [item.stage for item in result.stages] == list(RMA_STAGES)
    assert [item.status for item in result.stages] == [
        "完成",
        "完成",
        "完成",
        "完成",
        "待处理",
    ]


# ---------------------------------------------------------------------------
# 异常与边界：缺失阶段记录为空并说明，不推断已完成
# ---------------------------------------------------------------------------


def test_missing_stage_is_empty_with_explanation_and_not_inferred():
    """只提供申请与授权记录时，收货、检验、处置状态为空并说明，不推断已完成或待处理。"""
    record = acc501_rma(
        stages=[
            RmaStageRecord("申请", STAGE_DONE),
            RmaStageRecord("授权", STAGE_DONE),
        ]
    )
    result = track_rma(record)
    assert result.stage_map == {
        "申请": "完成",
        "授权": "完成",
        "收货": None,
        "检验": None,
        "处置": None,
    }
    for item in result.stages[2:]:
        assert item.status is None
        assert item.status not in (STAGE_DONE, STAGE_PENDING)
        assert item.note is not None
        assert item.stage in item.note
        assert "为空" in item.note
        assert "不推断" in item.note
    for stage in ("收货", "检验", "处置"):
        assert any(stage in note and "为空" in note for note in result.notes)
    payload = result.to_dict()
    assert [item["status"] for item in payload["stages"]] == [
        "完成",
        "完成",
        None,
        None,
        None,
    ]


def test_rma_without_any_stage_records_has_all_stages_empty():
    """完全没有阶段记录时五个阶段全为空并逐项说明，不把任何阶段推定为完成。"""
    result = track_rma(acc501_rma(stages=[]))
    assert list(result.stage_map.values()) == [None, None, None, None, None]
    missing_notes = [note for note in result.notes if "阶段状态为空" in note]
    assert len(missing_notes) == 5
    assert all(item.note for item in result.stages)


def test_missing_inspection_record_marks_link_incomplete_without_fabricating():
    """检验完成但缺少 inspection_record 时，关联不完整并说明，不编造检验记录编号。"""
    record = acc501_rma(inspection_record=None)
    result = track_rma(record)
    assert result.inspection_record is None
    assert result.link_complete is False
    assert result.missing_links == ("inspection_record",)
    assert result.stage_map["检验"] == "完成"
    assert any("inspection_record" in note and "检验记录" in note for note in result.notes)
    payload = result.to_dict()
    assert payload["link_complete"] is False
    assert payload["missing_links"] == ["inspection_record"]
    assert payload["links"]["inspection_record"] is None
    assert payload["links"]["order_no"] == "O1"


# ---------------------------------------------------------------------------
# 重复与冲突、非法输入
# ---------------------------------------------------------------------------


def test_identical_duplicate_stage_records_collapse_once():
    """完全相同的重复阶段记录只计一次，阶段数仍为五。"""
    stages = stages_with_disposal_pending() + [RmaStageRecord("授权", STAGE_DONE)]
    result = track_rma(acc501_rma(stages=stages))
    assert len(result.stages) == 5
    assert result.stage_map["授权"] == "完成"
    assert not any("阶段状态为空" in note for note in result.notes)
    assert not any("冲突" in note for note in result.notes)


def test_conflicting_stage_records_stop_and_do_not_echo_identifier():
    """同一阶段出现互相冲突的状态记录时停止并说明，不回显单据标识或凭据内容。"""
    stages = stages_with_disposal_pending() + [RmaStageRecord("处置", STAGE_DONE)]
    record = acc501_rma(rma_id="token=TEST_SECRET", stages=stages)
    with pytest.raises(RmaConflictError) as excinfo:
        track_rma(record)
    message = str(excinfo.value)
    assert "处置" in message
    assert "冲突" in message
    assert "TEST_SECRET" not in message


@pytest.mark.parametrize(
    ("stage", "status"),
    [
        ("TEST_SECRET", "完成"),
        ("申请", "TEST_SECRET"),
        (None, "完成"),
        ("申请", None),
        ("申请", "进行中"),
        (123, 456),
    ],
)
def test_unknown_stage_or_status_rejected_without_echoing_input(stage, status):
    """非法阶段或非法状态抛输入错误，错误消息不回显传入值。"""
    with pytest.raises(RmaInputError) as excinfo:
        RmaStageRecord(stage, status)
    assert "TEST_SECRET" not in str(excinfo.value)


@pytest.mark.parametrize("field", ["rma_id", "order_no", "return_no"])
@pytest.mark.parametrize("invalid", ["", "   ", "\t\n", None, 123])
def test_rma_record_requires_link_identifiers(field, invalid):
    """rma_id、order_no、return_no 必须是非空白文本。"""
    kwargs = {"rma_id": "RMA-1", "order_no": "O1", "return_no": "RET-1"}
    kwargs[field] = invalid
    with pytest.raises(RmaInputError, match=field):
        RmaRecord(**kwargs)


def test_inspection_record_is_optional_but_blank_string_rejected():
    """inspection_record 可为 None（缺失），但空白字符串与其他类型一律拒绝。"""
    for invalid in ("", "   ", "\t\n", 123):
        with pytest.raises(RmaInputError, match="inspection_record"):
            RmaRecord(
                rma_id="RMA-1",
                order_no="O1",
                return_no="RET-1",
                inspection_record=invalid,
            )
    with pytest.raises(RmaInputError, match="inspection_record"):
        track_rma(
            RmaRecord(
                rma_id="RMA-1",
                order_no="O1",
                return_no="RET-1",
                inspection_record="  ",
            )
        )


def test_stages_container_must_be_list_or_tuple_of_stage_records():
    """stages 只接受阶段记录列表或元组；字典、字符串、None 与混入的非记录项均拒绝。"""
    base = {"rma_id": "RMA-1", "order_no": "O1", "return_no": "RET-1"}
    for bad in (None, {"申请": "完成"}, "申请", RmaStageRecord("申请", "完成")):
        with pytest.raises(RmaInputError):
            RmaRecord(**base, stages=bad)
    with pytest.raises(RmaInputError) as excinfo:
        RmaRecord(**base, stages=[{"stage": "申请", "status": "TEST_SECRET"}])
    assert "TEST_SECRET" not in str(excinfo.value)
    with pytest.raises(RmaInputError):
        RmaRecord(**base, stages=["TEST_SECRET"])


def test_list_stages_are_frozen_into_tuple_without_mutating_input():
    """传入阶段列表时不修改原列表，RmaRecord 内部冻结为元组。"""
    stages = stages_with_disposal_pending()
    snapshot = list(stages)
    record = acc501_rma(stages=stages)
    assert isinstance(record.stages, tuple)
    assert stages == snapshot


def test_refund_and_restock_types_validated_on_rma_record():
    """RMA 记录只接受 RmaRefundRecord / RmaRestockRecord 或 None。"""
    base = {"rma_id": "RMA-1", "order_no": "O1", "return_no": "RET-1"}
    with pytest.raises(RmaInputError, match="refund"):
        RmaRecord(**base, refund={"amount": 30, "currency": "USD"})
    with pytest.raises(RmaInputError, match="restock"):
        RmaRecord(**base, restock="无")


@pytest.mark.parametrize("bad", [None, {"rma_id": "RMA-1"}, "TEST_SECRET", 123])
def test_track_rma_rejects_non_record_input_without_echo(bad):
    """track_rma 只接受 RmaRecord；非法输入不泄露传入内容。"""
    with pytest.raises(RmaInputError) as excinfo:
        track_rma(bad)
    assert "TEST_SECRET" not in str(excinfo.value)


def test_review_missing_status_never_implies_completion():
    with pytest.raises(TypeError):
        RmaStageRecord("检验")


def test_review_refund_keeps_original_money():
    from finance.precision import parse_amount
    from service.returns import FundingRefund, RmaRefundRecord

    for record in (RmaRefundRecord, FundingRefund):
        for raw in (3000, "30.00"):
            refund = record(raw, "USD")
            assert refund.money == parse_amount(raw)
            assert refund.amount == refund.money.exact
