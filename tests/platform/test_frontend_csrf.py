"""前端写操作必须带 CSRF token。

真实浏览器验证发现过一处缺陷：退出登录的 POST 没有请求体，前端因此没有带上
X-CSRFToken，服务端以 403 拒绝，页面停留在会话视图。本文件用 Node 执行前端的
请求层，固定住「所有写操作都带 CSRF token」这条行为，避免同类回归。
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

REPO_DIR = Path(__file__).resolve().parents[2]
API_JS = REPO_DIR / "apps" / "platform" / "web" / "src" / "api.js"

CHECK_SCRIPT = """
globalThis.document = { cookie: 'platform_csrftoken=test-csrf-token' }
const calls = []
globalThis.fetch = async (path, init) => {
  calls.push({ path, init })
  return { ok: true, status: 200, text: async () => '{}' }
}
const mod = await import(process.argv[2])
await mod.api.setupStatus()
await mod.api.setup({ username: 'u', password: 'p' })
await mod.api.login({ username: 'u', password: 'p' })
await mod.api.logout()
await mod.api.session()
await mod.api.createAccount({ username: 'test' })
await mod.api.updateGrants('joe+sam', { revision: 1 })
await mod.api.disableAccount('joe+sam', 2)
await mod.api.audit('joe+sam')
if (calls.at(-1).path !== '/api/accounts/joe%2Bsam/audit') process.exit(1)
let failed = 0
for (const call of calls) {
  const method = String(call.init.method || 'GET').toUpperCase()
  if (method === 'GET') {
    continue
  }
  if (call.init.headers['X-CSRFToken'] !== 'test-csrf-token') {
    console.error('缺少 CSRF token: ' + method + ' ' + call.path)
    failed += 1
  }
}
if (failed) {
  console.error('失败 ' + failed + ' 项')
  process.exit(1)
}
console.log('写操作 ' + calls.length + ' 次，全部带上 CSRF token')
"""


@pytest.mark.skipif(shutil.which("node") is None, reason="需要 Node 才能执行前端请求层检查。")
def test_every_write_request_carries_the_csrf_token(tmp_path):
    script = tmp_path / "csrf_check.mjs"
    script.write_text(CHECK_SCRIPT, encoding="utf-8")
    result = subprocess.run(
        ["node", str(script), API_JS.as_uri()],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "全部带上 CSRF token" in result.stdout


def test_csrf_header_is_not_gated_on_request_body():
    """静态兜底：CSRF 头不能只在「有请求体」时才发送。"""
    source = API_JS.read_text(encoding="utf-8")
    assert "X-CSRFToken" in source
    guarded_by_body = False
    for line in source.splitlines():
        stripped = line.strip()
        if stripped.startswith("if (body !== null"):
            guarded_by_body = True
            continue
        if guarded_by_body and stripped.startswith("}"):
            guarded_by_body = False
            continue
        if guarded_by_body:
            assert "X-CSRFToken" not in line, line
    assert "SAFE_METHODS" in source
