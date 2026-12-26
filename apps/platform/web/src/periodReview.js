import { access } from './imports.js'

export const sheets = {
  summary: '汇总', profit: '利润明细', differences: '差异', unmatched: '未匹配', missing: '待补清单',
}
export const states = {
  open: '待认领', claimed: '已认领', documented: '已补证', reviewed: '已复核', closed: '已关闭',
}
export const labels = {
  claim: '认领', evidence: '保存凭证', review: '提交复核', close: '关闭差异', lock: '确认锁定', allocate: '保存分摊',
}

export function reviewState() {
  return { data: null, pending: '', error: '', message: '', denied: false }
}

export function refundsFor(data, key) {
  return ['orders', 'settlements'].includes(key) ? data.analysis.refunds[key] : []
}

const positive = n => Number.isSafeInteger(n) && n > 0
const text = value => typeof value === 'string' && value.trim().length > 0
export const validAmount = value => text(value) && /^-?\d+(?:\.\d+)?$/.test(value.trim())

function valid(data) {
  const analysis = data?.analysis
  return Number.isSafeInteger(data?.revision) && data.revision >= 0 && typeof data.locked === 'boolean' &&
    (data.previous_id === null || positive(data.previous_id)) && Array.isArray(data.events) &&
    Array.isArray(data.items) && data.items.every(row => positive(row.ref) && Object.hasOwn(states, row.state)) &&
    [analysis?.refunds?.orders, analysis?.refunds?.settlements, analysis?.fees, analysis?.totals].every(Array.isArray)
}

function parameters(data, id, action, fields) {
  const { ref, amount, rule, correction_id, previous_id } = fields
  const reason = text(fields.reason) ? fields.reason.trim() : ''
  if (action === 'lock') {
    if (data.locked || fields.confirm !== true || previous_id !== data.previous_id || previous_id === id) return
    return { confirm: true, previous_id }
  }
  if (action === 'allocate') {
    if (data.locked || !data.analysis.fees.some(f => f.ref === ref && f.adjustable === true) ||
        !reason || !text(rule) || !validAmount(amount)) return
    return { ref, amount: amount.trim(), rule: rule.trim(), reason }
  }
  const item = data.items.find(row => row.ref === ref)
  if (!item) return
  if (action === 'claim' && item.state === 'open') return { ref }
  if (!reason) return
  if (action === 'evidence' && ['claimed', 'documented'].includes(item.state)) return { ref, reason }
  if (!positive(correction_id) || correction_id === id || !text(item.evidence)) return
  if ((action === 'review' && item.state === 'documented') ||
      (action === 'close' && item.state === 'reviewed' && item.correction_id === correction_id)) {
    return { ref, correction_id, reason }
  }
}

export function reviewActions(state, api, identity, snapshot) {
  const { id, shop } = snapshot
  let sequence = 0

  function clear() {
    sequence++
    Object.assign(state, reviewState())
  }

  async function perform(action, send, accept) {
    if (!access(identity) || state.pending || state.denied || !shop || !positive(id)) return
    if (action !== 'load' && (access(identity) !== 'write' || !state.data)) return
    const token = ++sequence
    Object.assign(state, { pending: action, error: '', message: '' })
    try {
      const { ok, status, data } = await send()
      if (sequence !== token) return
      if ([401, 403].includes(status)) {
        clear()
        state.denied = true
        state.error = '会话或店铺授权已变更，请返回工作台核对权限。'
        return
      }
      if (!ok) {
        if (status === 409) clear()
        state.error = text(data?.detail) ? data.detail : '操作未完成，请刷新复核记录。'
        return
      }
      if (status !== 200) throw new Error()
      accept(data)
    } catch {
      if (token !== sequence) return
      clear()
      state.error = '未收到有效结果，请刷新复核记录后再核对。'
    } finally {
      if (token === sequence) state.pending = ''
    }
  }

  function load() {
    if (state.pending || state.denied) return
    state.data = null
    return perform('load', () => api.periodReview(id, shop), data => {
      if (!valid(data)) throw new Error()
      state.data = data
    })
  }

  function post(action, fields) {
    if (!state.data || state.pending) return
    const body = parameters(state.data, id, action, fields)
    if (!body) return
    const revision = state.data.revision
    return perform(action, () => api.updateReview(id, { shop, revision, action, ...body }), data => {
      if (!valid(data) || data.revision !== revision + 1 ||
          (action === 'lock' && (!data.locked || data.previous_id !== body.previous_id))) throw new Error()
      state.data = data
      state.message = '已保存 · ' + labels[action]
    })
  }

  function download(fmt, sheet, save) {
    if (fmt !== 'xlsx' && (fmt !== 'csv' || !Object.hasOwn(sheets, sheet))) return
    return perform('download', () => api.exportPeriod(id, shop, fmt, fmt === 'csv' ? sheet : null), blob => {
      if (!(blob instanceof Blob) || blob.size === 0) throw new Error()
      const suffix = fmt === 'xlsx' ? '.xlsx' : '-' + sheet + '.csv'
      save(blob, 'snapshot-' + id + suffix)
    })
  }

  return { load, post, download, clear }
}
