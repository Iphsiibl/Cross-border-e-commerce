"""T-204 / FR-006 类目穿透：根类目树、下钻深度与独立维护（ACC-109）。"""

from __future__ import annotations

from decimal import Decimal

import pytest

from research.competition import CompetitionInputError, build_category_tree
from competition_support import category_node, category_payload, write_json

NODE_FIELDS = {
    "name",
    "node_id",
    "level",
    "bsr_benchmark",
    "estimated_category_size",
    "children",
}


def _collect_nodes(tree) -> list:
    nodes = []
    for node in tree:
        nodes.append(node)
        nodes.extend(_collect_nodes(node.children))
    return nodes


def _names(tree) -> list[str]:
    return [node.name for node in _collect_nodes(tree)]


def test_acc109_default_returns_root_tree_with_level_one_and_six_fields():
    result = build_category_tree()

    assert result.found is True
    assert result.requested_node is None
    assert result.depth is None
    assert result.tree, "未指定节点时应返回根类目树"
    for root in result.tree:
        assert root.level == 1
        as_dict = root.to_dict()
        assert set(as_dict) == NODE_FIELDS
        assert as_dict["level"] == 1
        assert as_dict["name"]
        assert as_dict["node_id"]
        assert isinstance(as_dict["children"], list)

    all_nodes = _collect_nodes(result.tree)
    for node in all_nodes:
        assert set(node.to_dict()) == NODE_FIELDS
    # 完整根类目树包含多级节点，证明返回的不是只有根节点的空壳。
    assert any(node.level == 2 for node in all_nodes)
    assert any(node.level == 3 for node in all_nodes)


def test_acc109_existing_level_two_node_with_depth_one_returns_direct_children_only():
    root_names = {root.name for root in build_category_tree().tree}
    result = build_category_tree("宠物用品", 1)

    assert result.found is True
    assert result.requested_node == "宠物用品"
    assert result.depth == 1
    node = result.tree[0]
    assert node.name == "宠物用品"
    assert node.level == 2
    assert [child.level for child in node.children] == [3, 3]
    assert [child.name for child in node.children] == ["狗用品", "猫用品"]
    # 只返回该二级节点及其直接子节点，不包含其他二级节点或根节点。
    assert root_names
    names = _names(result.tree)
    assert names == ["宠物用品", "狗用品", "猫用品"]
    assert "厨房用品" not in names
    assert "手机配件" not in names
    assert "家居与厨房" not in names


def test_acc109_node_and_depth_zero_returns_node_without_children():
    result = build_category_tree("宠物用品", 0)

    assert result.found is True
    assert [node.name for node in result.tree] == ["宠物用品"]
    assert result.tree[0].children == ()


def test_acc109_node_depth_beyond_leaf_clamps_to_available_descendants():
    result = build_category_tree("宠物用品", 10)

    assert _names(result.tree) == [
        "宠物用品",
        "狗用品",
        "猫用品",
        "猫饮水机",
    ]
    cat = result.tree[0].children[1]
    assert [child.name for child in cat.children] == ["猫饮水机"]


def test_acc109_root_depth_limits_descendant_levels():
    roots_only = build_category_tree(None, 0)
    assert all(root.level == 1 for root in roots_only.tree)
    assert all(root.children == () for root in roots_only.tree)
    assert {root.name for root in roots_only.tree} == {"家居与厨房", "电子产品"}

    one_level = build_category_tree(None, 1)
    assert all(root.level == 1 for root in one_level.tree)
    for root in one_level.tree:
        assert root.children
        for child in root.children:
            assert child.level == 2
            assert child.children == ()


def test_acc109_blank_node_is_treated_as_unspecified_root():
    result = build_category_tree("   ", None)
    assert result.found is True
    assert result.requested_node is None
    assert {root.name for root in result.tree} == {"家居与厨房", "电子产品"}


def test_acc109_category_tree_is_independently_maintainable_local_data(tmp_path):
    path = write_json(
        tmp_path,
        "custom_categories.json",
        category_payload(
            roots=[
                category_node(
                    "900",
                    "自定义根类目",
                    bsr_benchmark=321,
                    estimated_category_size=4567,
                    children=[
                        category_node(
                            "901",
                            "自定义二级",
                            bsr_benchmark=88,
                            estimated_category_size=123,
                        )
                    ],
                )
            ]
        ),
    )

    result = build_category_tree(data_path=path)

    assert [root.name for root in result.tree] == ["自定义根类目"]
    assert result.tree[0].children[0].name == "自定义二级"
    assert result.tree[0].bsr_benchmark.value == 321
    assert result.tree[0].estimated_category_size.value == 4567
    drill = build_category_tree("自定义二级", 0, data_path=path)
    assert drill.tree[0].level == 2
    assert drill.tree[0].bsr_benchmark.value == 88


@pytest.mark.parametrize("depth", [-1, -10, "1", 1.5, True, False])
def test_acc109_invalid_depth_rejected(depth):
    with pytest.raises(CompetitionInputError):
        build_category_tree("宠物用品", depth)


@pytest.mark.parametrize("node", [123, ["宠物用品"], {"name": "宠物用品"}])
def test_acc109_invalid_node_type_rejected(node):
    with pytest.raises(CompetitionInputError):
        build_category_tree(node, 1)


def test_acc109_node_levels_are_consistent_with_tree_structure():
    result = build_category_tree()
    for root in result.tree:
        assert root.level == 1
        for child in root.children:
            assert child.level == root.level + 1
            for grandchild in child.children:
                assert grandchild.level == child.level + 1


def test_acc109_decimal_independent_import_not_required_for_tree():
    # 结果只包含整数估计值，不引入浮点。
    node = build_category_tree("宠物用品", 0).tree[0]
    assert isinstance(node.bsr_benchmark.value, int)
    assert isinstance(node.estimated_category_size.value, int)
    assert not isinstance(node.bsr_benchmark.value, Decimal)
