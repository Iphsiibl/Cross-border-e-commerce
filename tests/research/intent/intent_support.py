"""T-202 意图识别与通用问答测试替身（固定响应、可记录提示词）。"""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any


def json_text(**fields: Any) -> str:
    """把字段序列化为模型可能返回的 JSON 文本。"""
    return json.dumps(fields, ensure_ascii=False)


class RecordingLLM:
    """可替换的模型调用：记录提示词并按 responder 或固定响应返回。"""

    def __init__(
        self,
        responder: Callable[[str], object] | None = None,
        response: object = "",
    ):
        self.calls: list[str] = []
        self._responder = responder
        self._response = response

    def __call__(self, prompt: str) -> object:
        self.calls.append(prompt)
        if self._responder is not None:
            return self._responder(prompt)
        return self._response
