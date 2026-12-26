import { access } from './imports.js'

export const types = {
  missing: '缺失', duplicate: '重复', abnormal: '异常', expired: '过期', unlinked: '关联失败',
}
export const fields = {
  'fees.amount': '费用金额', 'orders.sales': '标价销售', 'rates.rate': '历史汇率',
  'actual.amount': '实际结算金额', 'expected.expected_amount': '预期结算金额',
}
export const decisions = { pending: '待复核', adopted: '已采纳候选值', kept: '已保留原值' }
export const scanLabels = { queued: '等待执行', completed: '检查完成', failed: '检查失败' }
const text = value => typeof value === 'string' && value.trim().length > 0
const version = value => Number.isSafeInteger(value) && value >= 0
const validIssues = items => Array.isArray(items) && items.every(issue => Object.hasOwn(types, issue?.type))

export function issueCounts(issues) {
  const counts = Object.fromEntries(Object.keys(types).map(key => [key, 0]))
  for (const issue of issues) if (Object.hasOwn(types, issue.type)) counts[issue.type]++
  return counts
}

function validResult(data) {
  return version(data?.version) && validIssues(data.issues) &&
    Array.isArray(data.rules) && data.rules.every(rule => Object.hasOwn(fields, rule.field) &&
      version(rule.version) && text(rule.source)) &&
    Array.isArray(data.scans) && data.scans.every(scan => Object.hasOwn(scanLabels, scan.state) &&
      validIssues(scan.issues)) &&
    Array.isArray(data.cases) && data.cases.every(item => version(item.id) && item.id > 0 &&
      Object.hasOwn(decisions, item.state) && version(item.rule_version) && text(item.original) &&
      text(item.candidate) && text(item.currency) && text(item.original_source) && text(item.candidate_source))
}

export function qualityState() {
  return { data: null, period: '', pending: '', error: '', message: '' }
}

export function qualityActions(state, api, identity, shop) {
  let sequence = 0

  function clear() {
    sequence++
    Object.assign(state, qualityState())
  }

  async function request(period, action, send, message) {
    if (!shop || !access(identity)) return
    const token = ++sequence
    Object.assign(state, { pending: action, error: '', message: '' })
    try {
      const { ok, data, status } = await send()
      if (token !== sequence) return
      if ([401, 403].includes(status)) {
        clear()
        state.error = '会话或店铺授权已变更，请返回工作台重新核对。'
        return
      }
      if (!ok) {
        if (status === 409) clear()
        state.error = text(data?.detail) ? data.detail : '请求未完成，请重新查询。'
        return
      }
      if (status !== 200) throw new Error()
      if (action === 'load') {
        if (!validResult(data)) throw new Error()
        Object.assign(state, { data, period, message })
      } else {
        if (data?.ok !== true) throw new Error()
        return load(period, message)
      }
    } catch {
      if (token !== sequence) return
      clear()
      state.error = '未收到有效结果，请重新查询并核对最新版本。'
    } finally {
      if (token === sequence) state.pending = ''
    }
  }

  function load(period, message = '') {
    clear()
    if (!/^\d{4}-(0[1-9]|1[0-2])$/.test(period)) {
      state.error = '请选择要检查的账期。'
      return
    }
    return request(period, 'load', () => api.quality({ shop, period }), message)
  }

  function write(action, send, values, message) {
    if (!state.data || state.pending || access(identity) !== 'write') return
    const period = state.period
    return request(period, action, () => send({ shop, period, ...values }), message)
  }

  function rule(field, source) {
    if (!Object.hasOwn(fields, field) || !text(source)) return
    const previous = state.data?.rules.find(item => item.field === field)
    return write('rule', api.setQualityRule, { field, source: source.trim(), version: previous?.version ?? 0 },
      '已更新权威来源。')
  }

  function schedule(date) {
    if (!text(date) || !Number.isFinite(Date.parse(date))) return
    return write('schedule', api.scheduleQuality, { scheduled_at: new Date(date).toISOString() },
      '已安排定时检查，请在执行后刷新结果。')
  }

  function resolve(id, decision, reason) {
    if (!state.data?.cases.some(item => item.id === id && item.state === 'pending') ||
        !['adopt', 'keep'].includes(decision) || !text(reason)) return
    return write('resolve', api.resolveQuality, { id, decision, reason: reason.trim() }, '已记录复核决定与依据。')
  }

  return { load, rule, schedule, resolve, clear }
}
