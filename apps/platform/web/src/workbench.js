// FR-090 只保存视图状态。权限范围、实际操作者及通知状态始终取自服务端。
const example = {
  order_id: 'O1', sku: 'A-01', as_of: '2026-11-10',
  sales: '1000', discount: '50', received: '950', refund: '100',
  cost: '1400', cost_currency: 'CNY', platform_fee: '120', fulfillment_fee: '80', ad_fee: '150',
  rate: '7', rate_date: '2026-11-10', rate_source: 'DEMO-FX', rate_version: 'FX1',
}

export function orderDraft(kind, sample = false) {
  if (kind === 'demo' && sample) return { ...example }
  return Object.fromEntries(Object.keys(example).map(key => [key, '']))
}

export function localTarget(target) {
  return typeof target === 'string' && /^#(record\/[\w-]+|backup|operations|sync)$/.test(target) ? target : null
}

export function canSwitch(identity) {
  return identity.workspace.kind === 'demo' && identity.can_switch === true
}

export function activeSection(panel) {
  if (!panel) return 'home'
  if (panel.mode === 'domain') return panel.id
  return panel.mode === 'detail' ? 'history' : panel.mode
}

export function openSession(identity) {
  return {
    identity, identities: [], board: null, accounts: null, includeDisabled: false,
    manual: false, detail: null, sequence: 0, pending: false, error: '',
  }
}

function check(result) {
  if (!result.ok) throw new Error('请求被拒绝')
  return result.data
}

export async function loadWorkbench(state, api, { username, shop } = {}) {
  const token = ++state.sequence
  // 先卸载包含订单、通知、账号及汇总的面板，迟到的响应不能恢复旧内容。
  Object.assign(state, {
    board: null, accounts: null, detail: null, manual: false,
    pending: true, error: '', identities: [],
  })
  if (username || shop) state.includeDisabled = false
  try {
    if (username) {
      if (!canSwitch(state.identity)) throw new Error('没有演示切换权限')
      const identity = check(await api.selectIdentity(username))
      if (token !== state.sequence) return
      state.identity = identity
    }
    if (canSwitch(state.identity)) {
      const choices = check(await api.identities())
      if (token !== state.sequence) return
      state.identities = choices.items
    }
    const [board, accounts] = await Promise.all([
      shop ? api.selectShop(shop) : api.workbench(),
      api.accounts(state.includeDisabled),
    ])
    if (token !== state.sequence) return
    state.board = check(board)
    state.accounts = accounts.ok ? accounts.data : null
  } catch {
    if (token === state.sequence) state.error = '当前身份或店铺不可用，请刷新并重新核对权限。'
  } finally {
    if (token === state.sequence) state.pending = false
  }
}
