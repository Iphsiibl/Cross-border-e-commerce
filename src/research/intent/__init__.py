"""选品调研的意图识别与通用问答（FR-001 / FR-014 / T-202）。

- ``classify_intent``：对任意自然语言文本分类为固定 11 种意图之一，输出
  intent、keyword、marketplace、additional_params；缺失关键词回退原始输入，
  未指定站点用配置默认站点 US；LLM 不可用、超时、返回非法 JSON 或非法意图时
  降级为 qna 并记录降级标记，不暴露堆栈与提示词。
- ``answer_general_question``：对不匹配具体工具的选品咨询输出通用回答文本，
  语言跟随用户问题；不调用业务工具、不写入；LLM 不可用时返回
  「问答服务暂不可用」可读提示。

模型调用通过可替换函数注入（``llm(prompt) -> str``），离线测试使用固定响应。
"""

from .classifier import classify_intent
from .models import (
    DEFAULT_LLM_TIMEOUT_SECONDS,
    GENERAL_ANSWER_UNAVAILABLE_NOTICE,
    GeneralAnswer,
    Intent,
    IntentCategory,
    IntentInputError,
    IntentResult,
    category_for,
)
from .qna import answer_general_question

__all__ = [
    "DEFAULT_LLM_TIMEOUT_SECONDS",
    "GENERAL_ANSWER_UNAVAILABLE_NOTICE",
    "GeneralAnswer",
    "Intent",
    "IntentCategory",
    "IntentInputError",
    "IntentResult",
    "answer_general_question",
    "category_for",
    "classify_intent",
]
