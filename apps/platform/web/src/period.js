import { access } from './imports.js'

const index = n => Number.isSafeInteger(n) && n >= 0
const positive = n => index(n) && n > 0
const text = value => typeof value === 'string' && value.trim().length > 0

// Date 仅用于整秒和时区换算。保留原始截点提交，用微秒精度比较版本边界。
function instant(value) {
  const parts = /^(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)(?:\.(\d{1,6}))?(Z|[+-]\d\d:\d\d)$/.exec(value)
  if (!parts) return null
  const ms = Date.parse(parts[1] + parts[3])
  if (!Number.isFinite(ms)) return null
  return BigInt(ms) * 1000n + BigInt((parts[2] || '').padEnd(6, '0'))
}

export function periodState() {
  return { overview: null, snapshot: null, version: null, cutoff: '', pending: '', error: '', message: '' }
}

export function canRun({ overview, pending, version, cutoff }, identity) {
  if (!overview || pending || access(identity) !== 'write') return false
  const entry = overview.versions.find(item => item.version === version)
  const from = instant(entry?.time)
  const selected = instant(cutoff)
  const to = instant(overview.cutoff)
  return from !== null && selected !== null && to !== null && from <= selected && selected <= to
}

export function ordersFor(profit, { sku, currency }) {
  return profit.orders.filter(row => row.sku === sku && row.currency === currency)
}

export function signed(amount) {
  if (amount == null) return '不可用'
  return /^\d/.test(amount) && /[1-9]/.test(amount) ? '+' + amount : amount
}

export function sourceRows(snapshot, refs) {
  const entries = new Map(snapshot.rows.map(row => [row.id, row]))
  return refs.map(id => entries.get(id)).filter(Boolean)
}

export function pageRows(entries, page) {
  return entries.slice((page - 1) * 10, page * 10)
}

function sameScope(data, scope) {
  return data?.shop === scope.shop && data.period === scope.period
}

function validOverview(data, scope) {
  return sameScope(data, scope) && text(data.timezone) && text(data.currency) && index(data.version) &&
    instant(data.cutoff) !== null && Array.isArray(data.versions) && Array.isArray(data.snapshots) &&
    data.versions.every(v => index(v.version) && instant(v.time) !== null) &&
    data.snapshots.every(item => positive(item.id) && index(item.version) && instant(item.cutoff) !== null)
}

function validSnapshot(data, overview, target) {
  const { profit, settlement } = data || {}
  return sameScope(data, overview) && positive(data.id) && (target.id == null || data.id === target.id) &&
    data.site === overview.site && data.currency === overview.currency && data.timezone === overview.timezone &&
    data.version === target.version && instant(data.cutoff) === instant(target.cutoff) &&
    [data.rows, data.issues, profit?.groups, profit?.orders, profit?.skus, profit?.unallocated, settlement?.totals,
      settlement?.matched, settlement?.differences, settlement?.unmatched, settlement?.expanded].every(Array.isArray) &&
    data.rows.every(row => positive(row.id) && index(row.version) && row.version <= data.version &&
      row.values?.shop === data.shop)
}

export function periodActions(state, api, identity, shop) {
  let sequence = 0

  function clear() {
    sequence++
    Object.assign(state, periodState())
  }

  function select(version, cutoff) {
    sequence++
    Object.assign(state, { version, cutoff, pending: '', snapshot: null, error: '', message: '' })
  }

  async function perform(action, send, accept) {
    if (state.pending || !shop || !access(identity)) return
    const token = ++sequence
    Object.assign(state, { pending: action, error: '', message: '', snapshot: null })
    try {
      const { ok, data, status } = await send()
      if (token !== sequence) return
      if ([401, 403].includes(status)) {
        clear()
        state.error = '会话或店铺授权已变更，请返回工作台核对身份。'
      } else if (!ok) {
        if (status === 409) clear()
        state.error = text(data?.detail) ? data.detail : '操作未完成，请刷新范围后重试。'
      } else {
        accept(data, status)
      }
    } catch {
      if (token === sequence) state.error = '未收到与当前选择一致的快照数据，请刷新范围后重新核对。'
    } finally {
      if (token === sequence) state.pending = ''
    }
  }

  function load(period) {
    clear()
    if (!/^\d{4}-(0[1-9]|1[0-2])$/.test(period)) {
      state.error = '请选择有效账期。'
      return
    }
    return perform('load', () => api.periods(shop, period), (data, status) => {
      if (status !== 200 || !validOverview(data, { shop, period })) throw new Error()
      Object.assign(state, { overview: data, version: data.version, cutoff: data.cutoff })
    })
  }

  function open(id) {
    const summary = state.overview?.snapshots.find(item => item.id === id)
    if (!summary) return
    return perform('open', () => api.periodSnapshot(shop, id), (data, status) => {
      if (status !== 200 || !validSnapshot(data, state.overview, summary)) throw new Error()
      Object.assign(state, { snapshot: data, version: data.version, cutoff: data.cutoff })
    })
  }

  function run() {
    if (!canRun(state, identity)) return
    const { period, currency, timezone } = state.overview
    const body = { shop, period, currency, timezone, version: state.version, cutoff: state.cutoff }
    return perform('run', () => api.runPeriod(body), (data, status) => {
      if (![200, 201].includes(status) || !validSnapshot(data, state.overview, body)) throw new Error()
      const { id, version, cutoff, rule_version, actor, time } = data
      state.overview.snapshots = [
        { id, version, cutoff, rule_version, actor, time },
        ...state.overview.snapshots.filter(item => item.id !== id),
      ]
      state.snapshot = data
      state.message = status === 201 ? '已生成快照，请在「复核与锁定」中确认。' : '已复现同一版本与截点的快照。'
    })
  }

  return { load, open, run, clear, select }
}
