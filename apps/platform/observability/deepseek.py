"""固定合成场景核验。部署端一次性预留，管理端逐次授权，读取状态不联网。"""
from __future__ import annotations

from http.client import HTTPException, HTTPSConnection
import json
import os
from pathlib import Path
import sys
from time import monotonic

SECRET = Path("/run/secrets/deepseek_api_key")
MODEL = "deepseek-flash"
HOST = "api.deepseek.com"
TOOLS = ["orders", "rates", "settlements"]
PROMPT_VERSION = "v16-investigation-1"
MAX_OUTPUT = 64


def _key():
    if not SECRET.exists():
        return None
    if (os.environ.get("DEEPSEEK_API_BASE", "").rstrip("/") != "https://" + HOST
            or os.environ.get("LLM_MODEL") != MODEL):
        raise ValueError
    key = SECRET.read_text(encoding="utf-8").strip()
    if not key or len(key) > 512 or not key.isascii() or not key.isprintable() or " " in key:
        raise ValueError
    return key


def _receipt():
    folder = Path(os.environ.get("PLATFORM_TRACE_DIR", ""))
    if not folder.is_absolute() or not folder.is_dir():
        raise ValueError
    return folder / (PROMPT_VERSION + ".json")


def status():
    try:
        if _key() is None:
            return None
        path = _receipt()
        if not path.exists():
            return "configured"
        if json.loads(path.read_text(encoding="utf-8")).get("passed") is True:
            return "verified"
    except (OSError, ValueError, AttributeError):
        pass
    return "unavailable"


def _completion(key):
    # 输入完全固定。模型只能返回三个既定查询名的排列，不接收业务内容或工具调用。
    payload = {
        "model": MODEL, "max_tokens": MAX_OUTPUT, "thinking": {"type": "disabled"},
        "response_format": {"type": "json_object"},
        "messages": [{"role": "user", "content":
            'Synthetic refund discrepancy, missing rate basis. Order evidence checks by priority. '
            'Return only JSON {"tools":["orders","rates","settlements"]} with these three names in your chosen order.'}],
    }
    client = HTTPSConnection(HOST, timeout=12)
    try:
        client.request("POST", "/chat/completions", body=json.dumps(payload).encode(),
                       headers={"Authorization": "Bearer " + key, "Content-Type": "application/json"})
        response = client.getresponse()
        if response.status != 200:
            raise ValueError
        raw = response.read(65537)
        if len(raw) > 65536:
            raise ValueError
        result = json.loads(raw)
    finally:
        client.close()
    usage = result["usage"]
    prompt, output = usage["prompt_tokens"], usage["completion_tokens"]
    if (type(prompt) is not int or type(output) is not int or not 0 < prompt <= 1024
            or not 0 < output <= MAX_OUTPUT):
        raise ValueError
    # 2026-12-26 Flash 高峰未命中单价上界，每百万 token 2 / 8 元。
    receipt = {"input_tokens": prompt, "output_tokens": output,
               "max_cost_micro_cny": 2 * prompt + 8 * output, "passed": False}
    choice = result["choices"][0]
    if choice["finish_reason"] == "stop":
        try:
            data = json.loads(choice["message"]["content"])
            if (type(data) is dict and set(data) == {"tools"} and type(data["tools"]) is list
                    and sorted(data["tools"]) == sorted(TOOLS)):
                receipt["passed"] = True
                receipt["tools"] = data["tools"]
        except (ValueError, KeyError, TypeError):
            pass
    return receipt


def configured() -> bool:
    try:
        return _key() is not None
    except (OSError, ValueError):
        return False


def run_fixed_sample() -> dict:
    """调用方须先持久预留一次请求。禁止回显服务端错误和模型原文。"""
    start = monotonic()
    try:
        key = _key()
        record = _completion(key) if key else {"passed": False}
    except (OSError, HTTPException, ValueError, KeyError, IndexError, TypeError, RecursionError):
        record = {"passed": False}
    record.update(model=MODEL, version=PROMPT_VERSION, elapsed_ms=int((monotonic() - start) * 1000))
    return record


def verify_sample():
    """先在持久追踪卷排他预留。失败、超时和重启均不自动返还额度。"""
    try:
        if not configured():
            return None
        with _receipt().open("x", encoding="utf-8") as stream:
            record = run_fixed_sample()
            json.dump(record, stream)
            return record if record["passed"] else None
    except (ValueError, OSError):
        return None


if __name__ == "__main__":
    if sys.argv[1:] == ["--verify-sample"]:
        result = verify_sample()
        if not result:
            sys.exit("未通过或已预留本次联调额度，不重试。")
        print(json.dumps(result))
    else:
        print(status() or "not configured")
