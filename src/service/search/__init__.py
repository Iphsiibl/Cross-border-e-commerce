"""客服合规知识检索（T-504，FR-078、FR-080）。

公开接口：
- ``evaluate_rule`` / ``filter_rules``：按 FR-078 过滤规则，只有可信元数据
  为 published、版本与来源可核验、有效期严格可表达且当前生效、地区与类目
  匹配的规则进入可用集合；draft、withdrawn、缺失 status 被过滤，9999 年
  占位日期或缺失/无法严格表达的日期标 needs_review（ACC-045、506、507）。
- ``KnowledgeSlice`` / ``KnowledgeIndex``：带来源、章节、角色、版本、状态与
  校验摘要的只读知识切片索引。
- ``search_knowledge``：字段名精确匹配与向量语义召回合并，先按角色再按
  FR-078 过滤，输出命中集合与校验结论（ACC-508～511）。
- ``KnowledgeSearchService``：由服务端密钥绑定表判定 student/teacher 角色，
  忽略调用方自报角色，固定适用范围上下文（Q-013、FR-080）。
- ``KnowledgeSearchHttpServer``：本机回环 HTTP 入口
  ``POST /data-lab/knowledge/search``，最多 2 个并发查询，排队超过 5 秒
  返回 HTTP 429 与 Retry-After，且不执行超时查询（ACC-510）。

本地模拟口径（Q-005、Q-012、Q-034）：检索语料与向量生成器使用确定性测试
替身 ``char-bigram-hash-v1``，尚未接入真实模型；业务规则语料由安全与合规
负责人签认后替换。
"""

from .errors import AuthenticationError, SearchInputError, SearchUnavailableError
from .http import (
    SEARCH_PATH,
    ConcurrencyGate,
    KnowledgeSearchHttpServer,
    ManualClock,
    MonotonicClock,
    QueueTimeout,
)
from .retrieval import (
    DEFAULT_LIMIT,
    MAX_LIMIT,
    ROLES,
    STUDENT_ROLE,
    TEACHER_ROLE,
    VECTOR_DIMENSION,
    VECTOR_VERSION,
    FilteredStatusCounts,
    KnowledgeIndex,
    KnowledgeSlice,
    SearchHit,
    SearchResponse,
    ValidationConclusion,
    search_knowledge,
)
from .rules import (
    Rule,
    RuleAssessment,
    RuleDecision,
    RuleFilterResult,
    evaluate_rule,
    filter_rules,
)
from .service import KnowledgeSearchService

__all__ = [
    "AuthenticationError",
    "ConcurrencyGate",
    "DEFAULT_LIMIT",
    "FilteredStatusCounts",
    "KnowledgeIndex",
    "KnowledgeSearchHttpServer",
    "KnowledgeSearchService",
    "KnowledgeSlice",
    "MAX_LIMIT",
    "ManualClock",
    "MonotonicClock",
    "QueueTimeout",
    "ROLES",
    "Rule",
    "RuleAssessment",
    "RuleDecision",
    "RuleFilterResult",
    "SEARCH_PATH",
    "STUDENT_ROLE",
    "SearchHit",
    "SearchInputError",
    "SearchResponse",
    "SearchUnavailableError",
    "TEACHER_ROLE",
    "VECTOR_DIMENSION",
    "VECTOR_VERSION",
    "ValidationConclusion",
    "evaluate_rule",
    "filter_rules",
    "search_knowledge",
]
