"""T-204 / FR-006 类目穿透：类目树、BSR 基准线与规模估计（ACC-109、110）。

口径：
- 类目树来自包内可独立维护的离线 JSON 样本（§13.3、Q-016），可按路径替换；
- 未指定节点（或名称为空白）时返回根类目树；传入节点名称时只返回该节点
  及其下钻 ``depth`` 层子节点，不混入其他分支；
- ``depth`` 表示包含目标节点之外向下展开的子节点层数：``depth=0`` 仅目标
  节点本身，``depth=1`` 为目标节点及其直接子节点；未指定深度时展开全部后代；
- 每个节点的 BSR 基准线与类目规模均标注「估计值」（§16、FR-006）；
- 指定节点不存在时返回空树与「未找到类目节点」说明，不回退根类目树，
  不编造节点（C-04）；
- 数据文件缺失或无法解析时返回空树并说明；样本结构非法时抛出数据错误；
- 只读，无可变共享状态。
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace
from pathlib import Path
from typing import Any

from .catalog import CATEGORY_TREE_FILE, load_json_mapping, resolve_data_path
from .models import (
    ESTIMATE_LABEL,
    CategoryNode,
    CategoryTreeResult,
    CompetitionDataError,
    CompetitionInputError,
    Estimate,
)

_DEFAULT_SOURCE = "离线样本"
_ESTIMATE_NOTE = "BSR 基准线与类目规模均为估计值，仅作参考"


def _require_text(raw: Mapping[str, Any], key: str, context: str) -> str:
    value = raw.get(key)
    if not isinstance(value, str) or not value.strip():
        raise CompetitionDataError(f"类目数据{context}的 {key} 必须为非空字符串")
    return value.strip()


def _require_int(
    raw: Mapping[str, Any],
    key: str,
    context: str,
    *,
    minimum: int,
) -> int:
    value = raw.get(key)
    if isinstance(value, bool) or not isinstance(value, int) or value < minimum:
        raise CompetitionDataError(
            f"类目数据{context}的 {key} 必须为不小于 {minimum} 的整数，实际值 {value!r}"
        )
    return value


def _parse_node(
    raw: object,
    *,
    level: int,
    seen_ids: set[str],
) -> CategoryNode:
    if not isinstance(raw, Mapping):
        raise CompetitionDataError("类目数据节点必须为 JSON 对象")
    node_id = _require_text(raw, "node_id", f"节点（层级 {level}）")
    name = _require_text(raw, "name", f"节点（层级 {level}）")
    context = f"节点 {name}（{node_id}）"
    if node_id in seen_ids:
        raise CompetitionDataError(f"类目数据存在重复节点 ID：{node_id}")
    seen_ids.add(node_id)

    bsr = _require_int(raw, "bsr_benchmark", context, minimum=1)
    size = _require_int(raw, "estimated_category_size", context, minimum=0)

    children_raw = raw.get("children", [])
    if children_raw is None:
        children_raw = []
    if not isinstance(children_raw, list):
        raise CompetitionDataError(f"类目数据{context}的 children 必须为数组")
    children = tuple(
        _parse_node(child, level=level + 1, seen_ids=seen_ids)
        for child in children_raw
    )
    return CategoryNode(
        name=name,
        node_id=node_id,
        level=level,
        bsr_benchmark=Estimate(value=bsr, unit="名", label=ESTIMATE_LABEL),
        estimated_category_size=Estimate(value=size, unit="件", label=ESTIMATE_LABEL),
        children=children,
    )


def _load_roots(path: Path) -> tuple[CategoryNode, ...] | None:
    data = load_json_mapping(path)
    if data is None:
        return None
    roots_raw = data.get("roots")
    if not isinstance(roots_raw, list):
        raise CompetitionDataError("类目数据的 roots 必须为数组")
    seen_ids: set[str] = set()
    return tuple(
        _parse_node(raw, level=1, seen_ids=seen_ids)
        for raw in roots_raw
    )


def _slice_node(node: CategoryNode, depth: int | None) -> CategoryNode:
    if depth is None:
        return node
    if depth == 0:
        return replace(node, children=())
    return replace(
        node,
        children=tuple(_slice_node(child, depth - 1) for child in node.children),
    )


def _find_matches(
    nodes: tuple[CategoryNode, ...],
    target: str,
) -> list[CategoryNode]:
    matches: list[CategoryNode] = []
    for node in nodes:
        if node.name.casefold() == target:
            matches.append(node)
        matches.extend(_find_matches(node.children, target))
    return matches


def _validate_request(node: object, depth: object) -> tuple[str | None, int | None]:
    if node is not None and not isinstance(node, str):
        raise CompetitionInputError("类目节点名称必须为字符串或留空")
    normalized_node: str | None = None
    if isinstance(node, str):
        text = node.strip()
        normalized_node = text or None

    if depth is not None:
        if isinstance(depth, bool) or not isinstance(depth, int):
            raise CompetitionInputError("下钻深度必须为非负整数或留空")
        if depth < 0:
            raise CompetitionInputError("下钻深度必须为非负整数")
    return normalized_node, depth


def build_category_tree(
    node: str | None = None,
    depth: int | None = None,
    *,
    data_path: str | Path | None = None,
) -> CategoryTreeResult:
    """按类目节点与下钻深度返回类目树；只读、确定性、可并发调用。"""
    requested_node, normalized_depth = _validate_request(node, depth)
    path = resolve_data_path(CATEGORY_TREE_FILE, data_path)
    roots = _load_roots(path)

    if roots is None:
        return CategoryTreeResult(
            requested_node=requested_node,
            depth=normalized_depth,
            tree=(),
            found=False,
            message="类目数据文件缺失或无法读取，返回空树",
            notes=(_ESTIMATE_NOTE,),
            source=_DEFAULT_SOURCE,
        )

    if requested_node is None:
        tree = tuple(_slice_node(root, normalized_depth) for root in roots)
        return CategoryTreeResult(
            requested_node=None,
            depth=normalized_depth,
            tree=tree,
            found=True,
            message="返回根类目树",
            notes=(_ESTIMATE_NOTE,),
            source=_DEFAULT_SOURCE,
        )

    matches = _find_matches(roots, requested_node.casefold())
    if not matches:
        return CategoryTreeResult(
            requested_node=requested_node,
            depth=normalized_depth,
            tree=(),
            found=False,
            message=f"未找到类目节点：{requested_node}",
            notes=(_ESTIMATE_NOTE,),
            source=_DEFAULT_SOURCE,
        )

    tree = tuple(_slice_node(match, normalized_depth) for match in matches)
    return CategoryTreeResult(
        requested_node=requested_node,
        depth=normalized_depth,
        tree=tree,
        found=True,
        message=f"已找到类目节点：{requested_node}",
        notes=(_ESTIMATE_NOTE,),
        source=_DEFAULT_SOURCE,
    )


__all__ = ["build_category_tree"]
