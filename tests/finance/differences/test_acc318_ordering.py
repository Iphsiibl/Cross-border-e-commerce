"""ACC-318：先按金额影响、再按证据完整度、再按解决期限排序，三者相同保持原记录顺序。

验收原文（specs/assets/FR-050.yaml）：
输入 3 条差异，金额影响分别为 1、10000、500 USD，输出顺序为 10000、500、1；
两条金额影响均为 500 时，证据完整度高者在前，证据完整度相同时解决期限早者在前。
"""

from decimal import Decimal

from finance.differences import DifferenceMetadata


def _three_impact_scenario(make_order, make_settlement):
    orders = [
        make_order("ORD-1", order_no="O1", expected_amount="100"),
        make_order("ORD-2", order_no="O2", expected_amount="0"),
        make_order("ORD-3", order_no="O3", expected_amount="100"),
    ]
    settlements = [
        make_settlement("SET-1", order_no="O1", amount="101"),
        make_settlement("SET-2", order_no="O2", amount="10000"),
        make_settlement("SET-3", order_no="O3", amount="600"),
    ]
    return orders, settlements


def test_acc318_sorts_by_impact_descending(make_order, make_settlement, build_scenario):
    orders, settlements = _three_impact_scenario(make_order, make_settlement)
    snapshot, result, table = build_scenario(orders, settlements)

    assert [abs(row.difference) for row in sorted(result.differences, key=lambda row: row.order_no)] == [
        Decimal("1"),
        Decimal("10000"),
        Decimal("500"),
    ]
    assert [entry.source_order_no for entry in table.entries] == ["O2", "O3", "O1"]
    assert [entry.impact_amount for entry in table.entries] == [
        Decimal("10000"),
        Decimal("500"),
        Decimal("1"),
    ]
    assert [entry.to_dict()["impact"] for entry in table.entries] == [
        "10000.00",
        "500.00",
        "1.00",
    ]


def test_acc318_equal_impact_higher_evidence_completeness_first(
    make_order, make_settlement, build_scenario
):
    orders = [
        make_order("ORD-1", order_no="O1", expected_amount="100"),
        make_order("ORD-2", order_no="O2", expected_amount="200"),
    ]
    settlements = [
        make_settlement("SET-1", order_no="O1", amount="600"),
        make_settlement("SET-2", order_no="O2", amount="700"),
    ]
    metadata = (
        DifferenceMetadata(order_no="O1", record_id="SET-1", evidence_completeness=50),
        DifferenceMetadata(order_no="O2", record_id="SET-2", evidence_completeness=90),
    )
    snapshot, result, table = build_scenario(
        orders, settlements, metadata=metadata
    )
    assert [entry.source_order_no for entry in table.entries] == ["O2", "O1"]
    assert [entry.evidence_completeness for entry in table.entries] == [90, 50]


def test_acc318_same_completeness_earlier_deadline_first(
    make_order, make_settlement, build_scenario
):
    orders = [
        make_order("ORD-1", order_no="O1", expected_amount="100"),
        make_order("ORD-2", order_no="O2", expected_amount="200"),
    ]
    settlements = [
        make_settlement("SET-1", order_no="O1", amount="600"),
        make_settlement("SET-2", order_no="O2", amount="700"),
    ]
    metadata = (
        DifferenceMetadata(
            order_no="O1", record_id="SET-1", evidence_completeness=70, deadline="2026-10-05"
        ),
        DifferenceMetadata(
            order_no="O2", record_id="SET-2", evidence_completeness=70, deadline="2026-10-01"
        ),
    )
    snapshot, result, table = build_scenario(orders, settlements, metadata=metadata)
    assert [entry.source_order_no for entry in table.entries] == ["O2", "O1"]
    assert [entry.deadline for entry in table.entries] == ["2026-10-01", "2026-10-05"]


def test_acc318_all_equal_keeps_original_record_order(
    make_order, make_settlement, build_scenario
):
    orders = [
        make_order("ORD-1", order_no="O1", expected_amount="100"),
        make_order("ORD-2", order_no="O2", expected_amount="200"),
        make_order("ORD-3", order_no="O3", expected_amount="300"),
    ]
    settlements = [
        make_settlement("SET-1", order_no="O1", amount="600"),
        make_settlement("SET-2", order_no="O2", amount="700"),
        make_settlement("SET-3", order_no="O3", amount="800"),
    ]
    metadata = tuple(
        DifferenceMetadata(
            order_no=f"O{index}",
            record_id=f"SET-{index}",
            evidence_completeness=70,
            deadline="2026-10-01",
        )
        for index in (1, 2, 3)
    )
    snapshot, result, table = build_scenario(orders, settlements, metadata=metadata)
    original_order = [row.order_no for row in result.differences]
    assert original_order == ["O1", "O2", "O3"]
    assert [entry.source_order_no for entry in table.entries] == original_order


def test_none_deadline_sorts_after_explicit_deadline(
    make_order, make_settlement, build_scenario
):
    orders = [
        make_order("ORD-1", order_no="O1", expected_amount="100"),
        make_order("ORD-2", order_no="O2", expected_amount="200"),
    ]
    settlements = [
        make_settlement("SET-1", order_no="O1", amount="600"),
        make_settlement("SET-2", order_no="O2", amount="700"),
    ]
    metadata = (
        DifferenceMetadata(order_no="O1", record_id="SET-1", evidence_completeness=70),
        DifferenceMetadata(
            order_no="O2",
            record_id="SET-2",
            evidence_completeness=70,
            deadline="2026-10-01",
        ),
    )
    snapshot, result, table = build_scenario(orders, settlements, metadata=metadata)
    assert [entry.source_order_no for entry in table.entries] == ["O2", "O1"]
    assert table.entries[1].deadline is None


def test_explicit_impact_amount_overrides_difference_for_sorting(
    make_order, make_settlement, build_scenario
):
    orders = [
        make_order("ORD-1", order_no="O1", expected_amount="100"),
        make_order("ORD-2", order_no="O2", expected_amount="100"),
    ]
    settlements = [
        make_settlement("SET-1", order_no="O1", amount="110"),
        make_settlement("SET-2", order_no="O2", amount="120"),
    ]
    metadata = (
        DifferenceMetadata(order_no="O1", record_id="SET-1", impact_amount="1000"),
    )
    snapshot, result, table = build_scenario(orders, settlements, metadata=metadata)
    # O1 原差额仅 10，但记录的影响规模为 1000，排在原差额 20 的 O2 之前。
    assert [entry.impact_amount for entry in table.entries] == [
        Decimal("1000"),
        Decimal("20"),
    ]
    assert [entry.source_order_no for entry in table.entries] == ["O1", "O2"]
    # 差异本身的金额与差额不被影响规模改写。
    assert table.entries[0].difference == Decimal("10")
    assert table.entries[0].impact_amount == Decimal("1000")


def test_review_sort_before_rounding(make_order, make_settlement, build_scenario):
    from decimal import localcontext

    orders = [make_order(f"ORD-{i}", order_no=f"O{i}", expected_amount="0")
              for i in (1, 2)]
    settlements = [make_settlement(f"SET-{i}", order_no=f"O{i}", amount=f"100.00{i}")
                   for i in (1, 2)]
    with localcontext() as context:
        context.prec = 4
        _, _, table = build_scenario(orders, settlements)
    assert [row.impact_amount for row in table.entries] == [
        Decimal("100.002"), Decimal("100.001")
    ]


def test_review_currency_groups_do_not_mix_nominal_values(
    make_order, make_settlement, build_scenario
):
    values = [("CNY", "1"), ("USD", "500"), ("CNY", "10")]
    orders = [make_order(f"R{i}", order_no=f"O{i}", currency=c, expected_amount="0")
              for i, (c, _) in enumerate(values)]
    settlements = [make_settlement(f"S{i}", order_no=f"O{i}", currency=c, amount=v)
                   for i, (c, v) in enumerate(values)]
    _, _, table = build_scenario(orders, settlements)
    assert [(e.currency, e.impact_amount) for e in table.entries] == [
        ("CNY", 10), ("CNY", 1), ("USD", 500)
    ]
