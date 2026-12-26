// 同源接口。配置目标账号时只提交目标授权，操作者始终来自服务端会话。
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

function query(params) {
  return new URLSearchParams(Object.entries(params).filter(([, value]) => value != null && value !== ''))
}

export const api = {
  duties: () => request('/api/duties'),
  domainNotices: () => request('/api/domain-notices'),
  assign: body => request('/api/duties', { method: 'POST', body }),
  domainOptions: shop => request('/api/domain-options?' + query({ shop })),
  book: (domain, shop) => request('/api/domains/' + encodeURIComponent(domain) + '?' + query({ shop })),
  act: (domain, body) => request('/api/domains/' + encodeURIComponent(domain), { method: 'POST', body }),
  setupStatus: () => request('/api/setup/status'),
  setup: (payload) => request('/api/setup', { method: 'POST', body: payload }),
  login: (payload) => request('/api/auth/login', { method: 'POST', body: payload }),
  logout: () => request('/api/auth/logout', { method: 'POST' }),
  session: () => request('/api/session'),
  // 本工作区的读取面：店铺集合、账号集合与汇总数都按服务端会话的工作区过滤。
  // 页面不传工作区编号，也不提供切换到其他工作区的入口。
  identities: () => request('/api/demo/identities'),
  selectIdentity: username => request('/api/demo/identity', { method: 'POST', body: { username } }),
  workbench: () => request('/api/workbench'),
  periods: (shop, period) => request('/api/periods?' + query({ shop, period })),
  runPeriod: body => request('/api/periods', { method: 'POST', body }),
  periodSnapshot: (shop, id) => request('/api/periods/' + encodeURIComponent(id) + '?' + query({ shop })),
  periodReview: (id, shop) => request('/api/periods/' + encodeURIComponent(id) + '/review?' + query({ shop })),
  investigation: (id, shop, ref) => request('/api/periods/' + encodeURIComponent(id) + '/investigation?' + query({ shop, ref })),
  updateReview: (id, body) => request('/api/periods/' + encodeURIComponent(id) + '/review', { method: 'POST', body }),
  async exportPeriod(id, shop, fmt, sheet) {
    const params = query({ shop, fmt, sheet: fmt === 'csv' ? sheet : null })
    const response = await fetch('/api/periods/' + encodeURIComponent(id) + '/export?' + params,
      { credentials: 'same-origin' })
    const { ok, status } = response
    return { ok, status, data: ok ? await response.blob() : await response.json() }
  },
  syncJobs: () => request('/api/sync/jobs'),
  syncPreview: body => request('/api/sync/preview', { method: 'POST', body }),
  syncSubmit: body => request('/api/sync/jobs', { method: 'POST', body }),
  syncAction: (id, action) => request('/api/sync/jobs/' + encodeURIComponent(id) + '/' + encodeURIComponent(action),
    { method: 'POST', body: {} }),
  imports: params => request('/api/imports?' + query(params)),
  async importFile(kind, params) {
    if (!['template', 'sample', 'export'].includes(kind)) throw new Error()
    const response = await fetch('/api/imports/' + kind + '?' + query(params), { credentials: 'same-origin' })
    const { ok, status } = response
    return { ok, status, data: ok ? await response.blob() : await response.json() }
  },
  previewImport: body => request('/api/imports/preview', { method: 'POST', body }),
  confirmImport: body => request('/api/imports/confirm', { method: 'POST', body }),
  quality: params => request('/api/imports/quality?' + query(params)),
  reviewQuality: body => request('/api/imports/quality/review', { method: 'POST', body }),
  setQualityRule: body => request('/api/imports/quality/rule', { method: 'POST', body }),
  scheduleQuality: body => request('/api/imports/quality/schedule', { method: 'POST', body }),
  resolveQuality: body => request('/api/imports/quality/resolve', { method: 'POST', body }),
  operations: id => request('/api/operations' + (id ? '?' + new URLSearchParams({ trace_id: id }) : '')),
  operationsSummary: () => request('/api/operations/summary'),
  modelStatus: () => request('/api/operations/model'),
  changeModel: body => request('/api/operations/model', { method: 'POST', body }),
  maintenance: () => request('/api/maintenance'),
  backup: () => request('/api/maintenance/backup', { method: 'POST', body: {} }),
  verify: id => request('/api/maintenance/verify', { method: 'POST', body: { id } }),
  previewRestore: id => request('/api/maintenance/preview', { method: 'POST', body: { id } }),
  restore: (id, token) => request('/api/maintenance/restore', {
    method: 'POST', body: { id, token, confirm: true },
  }),
  preview: (shop, inputs) => request('/api/records/preview', { method: 'POST', body: { shop, inputs } }),
  saveRecord: (shop, inputs, id) => request(
    id == null ? '/api/records' : '/api/records/' + encodeURIComponent(id) + '/revise',
    { method: 'POST', body: { shop, inputs } }),
  history: (shop, { order_id, as_of, status }) => {
    const query = new URLSearchParams({ shop })
    if (order_id) query.set('order_id', order_id)
    if (as_of) query.set('as_of', as_of)
    if (status) query.set('status', status)
    return request('/api/records?' + query)
  },
  record: (shop, id) => request('/api/records/' + encodeURIComponent(id) + '?' + new URLSearchParams({ shop })),
  selectShop: shop => request('/api/workbench/scope', { method: 'POST', body: { shop } }),
  readNotification: id => request('/api/workbench/notifications/' + encodeURIComponent(id) + '/read',
    { method: 'POST' }),
  shops: () => request('/api/shops'),
  accounts: (all = false) => request('/api/accounts' + (all ? '?include_disabled=1' : '')),
  grantOptions: () => request('/api/grant-options'),
  createAccount: body => request('/api/accounts', { method: 'POST', body }),
  updateGrants: (user, body) => request('/api/accounts/' + encodeURIComponent(user) + '/grants',
    { method: 'POST', body }),
  disableAccount: (user, revision) => request('/api/accounts/' + encodeURIComponent(user) + '/disable',
    { method: 'POST', body: { revision } }),
  audit: user => request('/api/accounts/' + encodeURIComponent(user) + '/audit'),
  summary: () => request('/api/summary'),
}
