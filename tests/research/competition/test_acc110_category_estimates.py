"""T-204 / FR-006 类目 BSR 基准线与规模估计标注、节点未找到（ACC-110）。"""

from __future__ import annotations

import json

import pytest

from research.competition import (
    CompetitionDataError,
    build_category_tree,
)
from competition_support import category_node, category_payload, write_json

ESTIMATE_LABEL = "估计值"


def _all_nodes(tree):
    nodes = []
    for node in tree:
        nodes.append(node)
        nodes.extend(_all_nodes(node.children))
    return nodes


def test_acc110_bsr_benchmark_and_category_size_carry_estimate_label():
    result = build_category_tree()
    nodes = _all_nodes(result.tree)
    assert nodes
    for node in nodes:
        assert node.bsr_benchmark.label == ESTIMATE_LABEL
        assert node.estimated_category_size.label == ESTIMATE_LABEL
        assert ESTIMATE_LABEL in str(node.bsr_benchmark)
        assert ESTIMATE_LABEL in str(node.estimated_category_size)
        as_dict = node.to_dict()
        assert as_dict["bsr_benchmark"]["label"] == ESTIMATE_LABEL
        assert as_dict["estimated_category_size"]["label"] == ESTIMATE_LABEL

    payload_text = json.dumps(result.to_dict(), ensure_ascii=False)
    assert result.to_dict()["estimated"] is True
    assert ESTIMATE_LABEL in payload_text
    assert result.notes


def test_acc110_missing_node_returns_empty_tree_and_not_found_message():
    result = build_category_tree("不存在的类目", 2)

    assert result.tree == ()
    assert result.found is False
    assert result.requested_node == "不存在的类目"
    assert "未找到类目节点" in result.message
    assert "不存在的类目" in result.message
    # 不回退到根类目树，不编造节点。
    assert result.to_dict()["tree"] == []
    assert result.to_dict()["found"] is False


def test_acc110_missing_node_without_depth_also_returns_empty_tree():
    result = build_category_tree("完全未知节点")

    assert result.found is False
    assert result.tree == ()
    assert "未找到类目节点" in result.message


def test_acc110_missing_category_data_file_returns_empty_tree_with_explanation(tmp_path):
    missing = tmp_path / "missing_categories.json"

    result = build_category_tree(data_path=missing)

    assert result.tree == ()
    assert result.found is False
    assert result.message
    assert "类目" in result.message


def test_acc110_malformed_category_data_rejected_not_fabricated(tmp_path):
    path = write_json(
        tmp_path,
        "bad_categories.json",
        category_payload(
            roots=[
                {
                    "node_id": "1",
                    "name": "缺字段节点",
                    # 缺少 bsr_benchmark 与 estimated_category_size
                }
            ]
        ),
    )

    with pytest.raises(CompetitionDataError):
        build_category_tree(data_path=path)


def test_acc110_invalid_json_file_degrades_to_empty_tree(tmp_path):
    path = tmp_path / "broken.json"
    path.write_text("{not valid json", encoding="utf-8")

    result = build_category_tree(data_path=path)

    assert result.tree == ()
    assert result.found is False
    assert result.message


@pytest.mark.parametrize(
    "payload",
    [
        category_payload(
            roots=[
                category_node(
                    "DUP",
                    "重复节点",
                    children=[category_node("DUP", "重复子节点")],
                )
            ]
        ),
        category_payload(
            roots=[
                category_node("N1", "负规模", estimated_category_size=-1),
            ]
        ),
        category_payload(
            roots=[
                category_node("N2", "零基准线", bsr_benchmark=0),
            ]
        ),
    ],
)
def test_acc110_invalid_category_values_rejected(tmp_path, payload):
    path = write_json(tmp_path, "invalid_values.json", payload)
    with pytest.raises(CompetitionDataError):
        build_category_tree(data_path=path)
