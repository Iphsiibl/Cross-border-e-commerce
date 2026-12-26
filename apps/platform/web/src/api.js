// 同源接口调用。请求体只提交账号标识、口令与工作区类型，
// 不提交角色、工作区或店铺：这些只由服务端会话决定。
const CSRF_COOKIE = 'platform_csrftoken'
const SAFE_METHODS = new Set(['GET', 'HEAD', 'OPTIONS'])

function readCookie(name) {
  const prefix = `${name}=`
  const item = document.cookie.split('; ').find((entry) => entry.startsWith(prefix))
  return item ? decodeURIComponent(item.slice(prefix.length)) : ''
}

async function request(path, { method = 'GET', body = null } = {}) {
  const headers = {}
  // 所有写操作都要带 CSRF token，与是否带请求体无关（退出登录没有请求体）。
  if (!SAFE_METHODS.has(method)) {
    headers['X-CSRFToken'] = readCookie(CSRF_COOKIE)
  }
  if (body !== null) {
    headers['Content-Type'] = 'application/json'
  }
  const response = await fetch(path, {
    method,
    headers,
    credentials: 'same-origin',
    body: body === null ? null : JSON.stringify(body),
  })
  const text = await response.text()
  let data = {}
  try {
    data = text ? JSON.parse(text) : {}
  } catch {
    data = {}
  }
  return { ok: response.ok, status: response.status, data }
}

export const api = {
  setupStatus: () => request('/api/setup/status'),
  setup: (payload) => request('/api/setup', { method: 'POST', body: payload }),
  login: (payload) => request('/api/auth/login', { method: 'POST', body: payload }),
  logout: () => request('/api/auth/logout', { method: 'POST' }),
  session: () => request('/api/session'),
  // 本工作区的读取面：店铺集合、账号集合与汇总数都按服务端会话的工作区过滤。
  // 页面不传工作区编号，也不提供切换到其他工作区的入口。
  shops: () => request('/api/shops'),
  accounts: () => request('/api/accounts'),
  summary: () => request('/api/summary'),
}
