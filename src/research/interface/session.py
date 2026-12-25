"""T-210 / FR-017 交互会话状态与隔离。

依据 FR-017、S-001 §5.2 与技术方案「界面只读展示，不直接写数据」：

- 每个会话独立保存对话消息、最近一次调研结果与当前场景；会话之间互不共享
  状态，一个会话的输入与报告不会出现在另一个会话中；
- 会话状态只保存在进程内存中，重启即失效（Q-027）；不落盘、不写业务数据；
- 状态变更在锁内完成，读写使用同一把锁，可安全并发调用。
"""

from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass, field, replace
import secrets
import threading
from typing import Any

from .service import ResearchOutcome

#: 角色取值。
ROLE_USER = "user"
ROLE_ASSISTANT = "assistant"


@dataclass(frozen=True)
class ChatMessage:
    """一条对话消息。"""

    role: str
    text: str
    kind: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {"role": self.role, "text": self.text, "kind": self.kind}


@dataclass
class SessionState:
    """一个会话的全部可展示状态。"""

    session_id: str
    messages: list[ChatMessage] = field(default_factory=list)
    last_outcome: ResearchOutcome | None = None
    scenario: str = "default"
    csrf_token: str = field(default_factory=lambda: secrets.token_urlsafe(24))

    def to_dict(self) -> dict[str, Any]:
        return {
            "session_id": self.session_id,
            "messages": [message.to_dict() for message in self.messages],
            "last_outcome": (
                None if self.last_outcome is None else self.last_outcome.to_dict()
            ),
            "scenario": self.scenario,
        }


class SessionStore:
    """按会话标识保存状态的内存容器；不同会话互不可见。"""

    def __init__(self, *, max_sessions: int = 32) -> None:
        if (
            isinstance(max_sessions, bool)
            or not isinstance(max_sessions, int)
            or max_sessions <= 0
        ):
            raise ValueError("max_sessions 必须是正整数")
        self._max_sessions = max_sessions
        self._lock = threading.Lock()
        self._sessions: "OrderedDict[str, SessionState]" = OrderedDict()

    @property
    def max_sessions(self) -> int:
        return self._max_sessions

    def create(self) -> SessionState:
        """新建一个会话。"""
        with self._lock:
            session = SessionState(session_id=secrets.token_urlsafe(18))
            self._sessions[session.session_id] = session
            while len(self._sessions) > self._max_sessions:
                self._sessions.popitem(last=False)
            return session

    def get(self, session_id: object) -> SessionState | None:
        """按标识取会话；不存在时返回 None。"""
        if not isinstance(session_id, str) or not session_id:
            return None
        with self._lock:
            session = self._sessions.get(session_id)
            if session is not None:
                self._sessions.move_to_end(session_id)
                return replace(session, messages=session.messages.copy())
            return None

    def record(
        self, session_id: str, user_text: str, outcome: ResearchOutcome,
        *, scenario: str | None = None,
    ) -> SessionState | None:
        """记录一次交互（用户输入与助手结果）。"""
        with self._lock:
            session = self._sessions.get(session_id)
            if session is None:
                return None
            session.messages.append(
                ChatMessage(role=ROLE_USER, text=user_text)
            )
            session.messages.append(
                ChatMessage(
                    role=ROLE_ASSISTANT, text=outcome.text, kind=outcome.kind
                )
            )
            if scenario is not None:
                session.scenario = scenario
            session.last_outcome = outcome
            self._sessions.move_to_end(session_id)
            return session

    def clear(self, session_id: str) -> SessionState | None:
        """清空会话的对话与最近结果；会话标识保持不变。"""
        with self._lock:
            session = self._sessions.get(session_id)
            if session is None:
                return None
            session.messages.clear()
            session.last_outcome = None
            self._sessions.move_to_end(session_id)
            return session

    def count(self) -> int:
        """当前会话数量。"""
        with self._lock:
            return len(self._sessions)


__all__ = [
    "ROLE_ASSISTANT",
    "ROLE_USER",
    "ChatMessage",
    "SessionState",
    "SessionStore",
]
