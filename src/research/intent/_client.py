"""模型调用辅助：参数校验、超时隔离与内部错误类型。

不记录提示词、用户输入或异常原文，避免通过结果、日志或错误消息泄露。
"""

from __future__ import annotations

from collections.abc import Callable
from decimal import Decimal
import math
import threading

from .models import IntentInputError

#: 可替换的模型调用：接收完整提示词，返回 JSON 文本、映射或回答文本。
LLMCall = Callable[[str], object]


class LLMTimeout(Exception):
    """模型调用超过时限（内部异常，不向用户暴露）。"""


class LLMError(Exception):
    """模型调用缺失或失败（内部异常，不向用户暴露）。"""


def validate_text(text: object, label: str = "用户输入") -> str:
    if not isinstance(text, str):
        raise IntentInputError(f"{label}必须为文本")
    return text


def validate_timeout(timeout: object) -> float:
    if isinstance(timeout, bool) or not isinstance(timeout, (int, float, Decimal)):
        raise IntentInputError("超时时间必须为大于 0 的有限数字")
    value = float(timeout)
    if not math.isfinite(value) or value <= 0:
        raise IntentInputError("超时时间必须为大于 0 的有限数字")
    return value


def validate_llm(llm: object) -> LLMCall | None:
    if llm is None:
        return None
    if not callable(llm):
        raise IntentInputError("LLM 调用必须为可调用对象或 None")
    return llm


def call_llm(llm: LLMCall | None, prompt: str, timeout: float) -> object:
    """在独立守护线程中调用模型并等待至超时。

    超时或异常只抛出内部类型，异常原文与提示词不会进入调用方结果；
    守护线程即使超时后结束也不会阻塞进程退出。
    """
    timeout_seconds = validate_timeout(timeout)
    if llm is None:
        raise LLMError("unavailable")

    outcome: list[tuple[bool, object]] = []
    done = threading.Event()

    def run() -> None:
        try:
            outcome.append((True, llm(prompt)))
        except BaseException as exc:  # noqa: BLE001 - 模型替身可能抛任意异常
            outcome.append((False, exc))
        finally:
            done.set()

    worker = threading.Thread(target=run, name="research-intent-llm", daemon=True)
    worker.start()
    if not done.wait(timeout_seconds):
        raise LLMTimeout()
    ok, payload = outcome[0]
    if ok:
        return payload
    if isinstance(payload, TimeoutError):
        raise LLMTimeout()
    raise LLMError("call_failed")
