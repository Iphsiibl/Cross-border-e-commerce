"""知识切片检索与命中校验（FR-080、FR-078、ACC-508～ACC-511）。

首版按 Q-005 使用本地数据模拟知识服务：字段名查询走精确标识符匹配，
业务语义查询使用同一版本的确定性字符二元组向量（``char-bigram-hash-v1``）
计算余弦相似度；两路候选合并后先按服务端密钥判定的角色过滤，再按
FR-078 过滤发布状态、版本/来源、有效期与适用范围。

``score`` 是向量相似度，不是答案正确率；精确标识符命中记最大相似度 1.0。
"""

from __future__ import annotations

import hashlib
import math
import re
from dataclasses import dataclass
from datetime import date
from typing import Any

from .errors import SearchInputError
from .rules import Rule, RuleDecision, evaluate_rule, validate_context

__all__ = [
    "DEFAULT_LIMIT",
    "FilteredStatusCounts",
    "KnowledgeIndex",
    "KnowledgeSlice",
    "MAX_LIMIT",
    "ROLES",
    "STUDENT_ROLE",
    "TEACHER_ROLE",
    "SearchHit",
    "SearchResponse",
    "ValidationConclusion",
    "VECTOR_DIMENSION",
    "VECTOR_VERSION",
    "search_knowledge",
]

VECTOR_VERSION = "char-bigram-hash-v1"
VECTOR_DIMENSION = 128
MAX_LIMIT = 20
DEFAULT_LIMIT = 10
STUDENT_ROLE = "student"
TEACHER_ROLE = "teacher"
ROLES = (STUDENT_ROLE, TEACHER_ROLE)

_IDENTIFIER_QUERY = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_TOKEN_SEGMENT = re.compile(r"[0-9A-Za-z_\u4e00-\u9fff]+")


@dataclass(frozen=True)
class KnowledgeSlice:
    """带来源、章节、角色与校验摘要的知识切片（FR-077、FR-080）。"""

    rule: Rule
    title: str
    section: str
    role: str
    sha256: str

    def __post_init__(self) -> None:
        if not isinstance(self.rule, Rule):
            raise SearchInputError("切片 rule 必须是 Rule 实例")
        if not isinstance(self.title, str) or not self.title.strip():
            raise SearchInputError("切片 title 必须是非空白文本")
        if not isinstance(self.section, str) or not self.section.strip():
            raise SearchInputError("切片 section 必须是非空白文本")
        if self.role not in ROLES:
            raise SearchInputError(
                "切片 role 必须是 student 或 teacher"
            )
        if not isinstance(self.sha256, str) or not self.sha256.strip():
            raise SearchInputError("切片 sha256 必须是非空白文本")


def embed_text(text: str) -> tuple[float, ...]:
    """确定性字符二元组哈希向量；切片与查询共用同一生成器。"""
    if not isinstance(text, str):
        raise SearchInputError("向量文本必须是字符串")
    counts: dict[str, float] = {}
    for segment in _TOKEN_SEGMENT.findall(text.lower()):
        if len(segment) == 1:
            grams = (segment,)
        else:
            grams = (
                segment[index : index + 2]
                for index in range(len(segment) - 1)
            )
        for gram in grams:
            counts[gram] = counts.get(gram, 0.0) + 1.0
    vector = [0.0] * VECTOR_DIMENSION
    for gram, count in counts.items():
        digest = hashlib.blake2b(
            gram.encode("utf-8"), digest_size=8
        ).digest()
        bucket = int.from_bytes(digest[:4], "big") % VECTOR_DIMENSION
        sign = 1.0 if digest[4] & 1 else -1.0
        vector[bucket] += sign * count
    norm = math.sqrt(sum(value * value for value in vector))
    if norm == 0.0:
        return tuple(0.0 for _ in vector)
    return tuple(value / norm for value in vector)


def _cosine(left: tuple[float, ...], right: tuple[float, ...]) -> float:
    return sum(a * b for a, b in zip(left, right))


class KnowledgeIndex:
    """只读内存切片索引，构造时预计算切片向量。"""

    def __init__(self, slices: list[KnowledgeSlice] | tuple[KnowledgeSlice, ...]):
        if isinstance(slices, (str, bytes, dict)) or not isinstance(
            slices, (list, tuple)
        ):
            raise SearchInputError("切片集合必须是列表或元组")
        snapshot = tuple(slices)
        seen: set[str] = set()
        vectors: list[tuple[float, ...]] = []
        for item in snapshot:
            if not isinstance(item, KnowledgeSlice):
                raise SearchInputError("切片集合只能包含 KnowledgeSlice 实例")
            rule_id = item.rule.rule_id
            if rule_id in seen:
                raise SearchInputError(f"切片编号重复：{rule_id}")
            seen.add(rule_id)
            vectors.append(embed_text(f"{item.title}\n{item.rule.text}"))
        self._slices = snapshot
        self._vectors = tuple(vectors)

    @property
    def slices(self) -> tuple[KnowledgeSlice, ...]:
        return self._slices

    @property
    def vectors(self) -> tuple[tuple[float, ...], ...]:
        return self._vectors

    def __len__(self) -> int:
        return len(self._slices)


@dataclass(frozen=True)
class FilteredStatusCounts:
    draft: int = 0
    withdrawn: int = 0
    missing: int = 0
    other: int = 0

    def to_dict(self) -> dict[str, int]:
        return {
            "draft": self.draft,
            "withdrawn": self.withdrawn,
            "missing": self.missing,
            "other": self.other,
        }


@dataclass(frozen=True)
class ValidationConclusion:
    """命中校验结论：score 语义、适用范围过滤数量与 limit 说明。"""

    role: str
    score_semantics: str
    score_note: str
    vector_version: str
    filtered_count: int
    filtered_needs_review_count: int
    filtered_status_counts: FilteredStatusCounts
    limit_requested: int
    limit_applied: int
    limit_capped: bool
    notes: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "role": self.role,
            "score_semantics": self.score_semantics,
            "score_note": self.score_note,
            "vector_version": self.vector_version,
            "filtered_count": self.filtered_count,
            "filtered_needs_review_count": self.filtered_needs_review_count,
            "filtered_status_counts": self.filtered_status_counts.to_dict(),
            "limit_requested": self.limit_requested,
            "limit_applied": self.limit_applied,
            "limit_capped": self.limit_capped,
            "notes": list(self.notes),
        }


@dataclass(frozen=True)
class SearchHit:
    """单条命中，字段覆盖 FR-080 与命中校验所需来源信息。"""

    id: str
    score: float
    source: str
    title: str
    section: str
    text: str
    role: str
    sha256: str
    version: str
    status: str
    effective_from: str | None
    effective_to: str | None
    region: str
    category: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "score": self.score,
            "source": self.source,
            "title": self.title,
            "section": self.section,
            "text": self.text,
            "role": self.role,
            "sha256": self.sha256,
            "version": self.version,
            "status": self.status,
            "effective_from": self.effective_from,
            "effective_to": self.effective_to,
            "region": self.region,
            "category": self.category,
        }


@dataclass(frozen=True)
class SearchResponse:
    hits: tuple[SearchHit, ...]
    validation: ValidationConclusion

    def to_dict(self) -> dict[str, Any]:
        return {
            "hits": [hit.to_dict() for hit in self.hits],
            "validation": self.validation.to_dict(),
        }


def _normalize_limit(
    limit: int | None, *, max_limit: int, default_limit: int
) -> tuple[int, int, bool]:
    requested = default_limit if limit is None else limit
    if (
        isinstance(requested, bool)
        or not isinstance(requested, int)
        or requested <= 0
    ):
        raise SearchInputError("limit 必须是正整数")
    if requested > max_limit:
        return requested, max_limit, True
    return requested, requested, False


def _iso_date(value: date | str | None) -> str | None:
    if isinstance(value, str):
        return date.fromisoformat(value).isoformat()
    if isinstance(value, date):
        return value.isoformat()
    return None


def _status_bucket(status: object) -> str | None:
    if not isinstance(status, str) or not status.strip():
        return "missing"
    normalized = status.strip()
    if normalized in ("draft", "withdrawn"):
        return normalized
    if normalized == "published":
        return None
    return "other"


def search_knowledge(
    index: KnowledgeIndex,
    *,
    query: str,
    limit: int | None = None,
    role: str,
    as_of: date,
    region: str,
    category: str,
    platform: str,
    max_limit: int = MAX_LIMIT,
    default_limit: int = DEFAULT_LIMIT,
) -> SearchResponse:
    """执行精确标识符与向量语义两路检索，合并后按权限与适用性过滤。"""
    if not isinstance(index, KnowledgeIndex):
        raise SearchInputError("index 必须是 KnowledgeIndex 实例")
    if role not in ROLES:
        raise SearchInputError("role 必须是 student 或 teacher")
    if not isinstance(query, str) or not query.strip():
        raise SearchInputError("query 必须是非空白文本")
    validate_context(as_of=as_of, region=region, category=category, platform=platform)
    requested_limit, applied_limit, limit_capped = _normalize_limit(
        limit, max_limit=max_limit, default_limit=default_limit
    )

    query_text = query.strip()
    candidates: dict[str, float] = {}
    if _IDENTIFIER_QUERY.fullmatch(query_text):
        pattern = re.compile(
            r"(?<![A-Za-z0-9_])"
            + re.escape(query_text)
            + r"(?![A-Za-z0-9_])"
        )
        for slice_item in index.slices:
            if pattern.search(slice_item.rule.text) or pattern.search(
                slice_item.title
            ):
                candidates[slice_item.rule.rule_id] = 1.0

    query_vector = embed_text(query_text)
    for slice_item, vector in zip(index.slices, index.vectors):
        similarity = _cosine(query_vector, vector)
        if similarity > 0.0:
            rule_id = slice_item.rule.rule_id
            candidates[rule_id] = max(
                candidates.get(rule_id, 0.0), similarity
            )

    by_id = {item.rule.rule_id: item for item in index.slices}
    hits: list[SearchHit] = []
    filtered_count = 0
    needs_review_count = 0
    status_counts = {
        "draft": 0,
        "withdrawn": 0,
        "missing": 0,
        "other": 0,
    }

    for rule_id in candidates:
        slice_item = by_id[rule_id]
        # 权限先过滤：学生仅 student 切片，教师可检索全部切片。
        if role == STUDENT_ROLE and slice_item.role != STUDENT_ROLE:
            continue
        assessment = evaluate_rule(
            slice_item.rule, as_of=as_of, region=region, category=category, platform=platform
        )
        if assessment.decision is not RuleDecision.AVAILABLE:
            filtered_count += 1
            if assessment.decision is RuleDecision.NEEDS_REVIEW:
                needs_review_count += 1
            bucket = _status_bucket(slice_item.rule.status)
            if bucket is not None:
                status_counts[bucket] += 1
            continue
        rule = slice_item.rule
        hits.append(
            SearchHit(
                id=rule.rule_id,
                score=round(candidates[rule_id], 6),
                source=rule.source if isinstance(rule.source, str) else "",
                title=slice_item.title,
                section=slice_item.section,
                text=rule.text,
                role=slice_item.role,
                sha256=slice_item.sha256,
                version=rule.version if isinstance(rule.version, str) else "",
                status=rule.status if isinstance(rule.status, str) else "",
                effective_from=_iso_date(rule.effective_from),
                effective_to=_iso_date(rule.effective_to),
                region=rule.region if isinstance(rule.region, str) else "",
                category=rule.category if isinstance(rule.category, str) else "",
            )
        )

    hits.sort(key=lambda hit: (-hit.score, hit.id))
    notes: list[str] = []
    if limit_capped:
        notes.append(f"limit 超过服务上限 {max_limit}，已按上限返回")
    validation = ValidationConclusion(
        role=role,
        score_semantics="similarity",
        score_note="score 是向量相似度，不是答案正确率",
        vector_version=VECTOR_VERSION,
        filtered_count=filtered_count,
        filtered_needs_review_count=needs_review_count,
        filtered_status_counts=FilteredStatusCounts(**status_counts),
        limit_requested=requested_limit,
        limit_applied=applied_limit,
        limit_capped=limit_capped,
        notes=tuple(notes),
    )
    return SearchResponse(
        hits=tuple(hits[:applied_limit]), validation=validation
    )
