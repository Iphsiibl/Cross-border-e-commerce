const isTrace = id => typeof id === 'string' && /^[a-f0-9]{32}$/.test(id)
const isRecord = id => typeof id === 'string' && /^[1-9][0-9]*$/.test(id)
const isText = value => typeof value === 'string' && value.trim().length > 0
const keyOf = (names, value) => isText(value) && Object.hasOwn(names, value) ? value : ''
const timestamp = value => isText(value) && Number.isFinite(Date.parse(value)) ? value : ''

export const stepNames = {
  authorize: '授权核验', validate: '录入校验', calculate: '利润复算',
  present: '结果生成', persist: '写入版本', audit: '审计与通知',
}
export const logNames = { ok: '完成', missing_rate: '缺少历史汇率来源', failed: '复算失败' }
export const operations = { preview: '预览', save: '保存', revise: '修订' }
export const modelStatuses = Object.freeze({
  configured: '已配置，待验证',
  verified: '本机曾通过合成验证',
  unavailable: '配置或验证不可用',
})

export function canOperate(identity) {
  return Array.isArray(identity?.actions) && identity.actions.includes('operations')
}

export function recordTarget(id) {
  return Number.isSafeInteger(id) && id > 0 ? '/operations#record-' + id : null
}

export function jaegerTarget(trace) {
  if (trace?.exported !== true || !isTrace(trace.trace_id)) return null
  return '/operations/jaeger/trace/' + trace.trace_id
}

export function initialFilters(hash) {
  return {
    record: /^#record-([1-9][0-9]*)$/.exec(hash)?.[1] || '',
    failure: hash === '#failures' ? 'failed' : 'all',
  }
}

export function operationsState() {
  return { data: null, summary: null, summaryError: '', pending: false, error: '', sequence: 0 }
}

export function clearOperations(state) {
  Object.assign(state, operationsState(), { sequence: state.sequence + 1 })
}

function deny(state) {
  clearOperations(state)
  state.error = '当前会话无权查看这些运维数据，请返回工作台核对身份。'
}

function count(value) {
  if (!Number.isSafeInteger(value) || value < 0) throw new Error()
  return value
}

function summaryProjection({ interfaces, tasks, model, alerts }) {
  function metrics({ total, failed, timeouts, average_ms }) {
    if (average_ms !== null && (!Number.isFinite(average_ms) || average_ms < 0)) throw new Error()
    return { total: count(total), failed: count(failed), timeouts: count(timeouts), average_ms }
  }
  const { success_rate } = interfaces
  const deepseek = Object.hasOwn(model, 'deepseek') && keyOf(modelStatuses, model.deepseek)
  if (typeof model.enabled !== 'boolean' || !Array.isArray(alerts) || !alerts.every(isText) ||
      (success_rate !== null && (!isText(success_rate) || !/^\d+(\.\d+)?%$/.test(success_rate)))) throw new Error()
  return {
    interfaces: { ...metrics(interfaces), success_rate }, tasks: metrics(tasks), alerts,
    model: {
      enabled: model.enabled, calls: count(model.calls), limit: count(model.limit),
      used: count(model.used), denied: count(model.denied), timeouts: count(model.timeouts),
      ...(deepseek ? { deepseek } : {}),
    },
  }
}

// 两个接口并行读取。摘要不可用时保留原始监控，任一接口拒绝时同时清空两块内容。
export async function refreshOperations(state, api, identity, id = '') {
  if (!canOperate(identity)) return deny(state)
  const primary = fetchOperations(state, api, id)
  const token = state.sequence
  if (!state.pending) return primary
  const summary = async () => {
    try {
      const result = await api.operationsSummary()
      if (token !== state.sequence) return
      if ([401,403].includes(result.status)) return deny(state)
      if (!result.ok) throw new Error()
      state.summary = summaryProjection(result.data)
    } catch {
      if (token === state.sequence) state.summaryError = '接口、任务和模型统计暂不可用，请刷新重试。'
    }
  }
  await Promise.all([primary, summary()])
}

// 只采纳接口约定的字段和枚举值，禁止把未知参数、错误原文或后端链接带到页面。
function projection(data, id) {
  const keys = ['cpu', 'memory', 'disk', 'database']
  if (typeof data?.degraded !== 'boolean' || !keys.every(key => isText(data.metrics?.[key])) ||
      !Array.isArray(data.traces) || !Array.isArray(data.logs) || !Array.isArray(data.alerts)) {
    throw new Error()
  }
  const matches = row => isTrace(row?.trace_id) && (!id || row.trace_id === id)
  const traces = data.traces.filter(matches).map(row => {
    const steps = Array.isArray(row.steps) ? row.steps.map(step => {
      if (!keyOf(stepNames, step.name) || !Number.isFinite(step.duration_ms) ||
          step.duration_ms < 0 || typeof step.failed !== 'boolean') throw new Error()
      return { name: step.name, duration_ms: step.duration_ms, failed: step.failed }
    }) : []
    return {
      trace_id: row.trace_id, time: timestamp(row.time),
      operation: keyOf(operations, row.operation),
      record_id: isRecord(row.record_id) ? row.record_id : '', steps,
      slowest: keyOf(stepNames, row.slowest),
      failed_at: keyOf(stepNames, row.failed_at),
      exported: row.exported === true,
    }
  })
  const logs = data.logs.filter(matches).map(row => ({
    trace_id: row.trace_id, time: timestamp(row.time), code: keyOf(logNames, row.code),
  }))
  return {
    metrics: Object.fromEntries(keys.map(key => [key, data.metrics[key]])),
    degraded: data.degraded, alerts: data.alerts.filter(isText), traces, logs,
  }
}

export async function fetchOperations(state, api, id = '') {
  const token = ++state.sequence
  Object.assign(state, { data: null, pending: true, error: '', summary: null, summaryError: '' })
  try {
    if (id !== '' && !isTrace(id)) {
      state.error = '请输入完整的 32 位小写十六进制追踪编号。'
      return
    }
    const response = await api.operations(id)
    if (state.sequence !== token) return
    if ([401, 403].includes(response.status)) {
      deny(state)
    } else if (response.status === 400) {
      state.error = '追踪编号无效，请重新输入。'
    } else if (!response.ok) {
      throw new Error()
    } else {
      state.data = projection(response.data, id)
    }
  } catch {
    if (state.sequence === token) state.error = '运维数据暂不可用，请检查本机服务并重试。'
  } finally {
    if (state.sequence === token) state.pending = false
  }
}

export function linkedLogs(data, id) {
  return data.logs.filter(log => log.trace_id === id)
}

export function filterTraces(data, { record, failure }) {
  return data.traces.filter(row => {
    if (record && row.record_id !== record) return false
    const logs = linkedLogs(data, row.trace_id)
    if (failure === 'missing_rate') return logs.some(log => log.code === 'missing_rate')
    if (failure === 'failed') return row.failed_at || row.steps.some(step => step.failed) ||
      logs.some(log => ['missing_rate', 'failed'].includes(log.code))
    return true
  })
}
