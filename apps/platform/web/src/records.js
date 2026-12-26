import { orderDraft } from './workbench.js'

export function deductionTables(result) {
  // 顶层保留 CLI 的 Agent 表，四类口径中还会提供同一张表。
  const tables = new Map()
  for (const item of [result, ...result.scopes]) {
    const table = item.deduction_table
    if (table) tables.set(table.title, table)
  }
  return [...tables.values()]
}

export function panel(shop, actions) {
  return {
    shop, canCalculate: !!shop && actions.includes('calculate'), canSave: !!shop && actions.includes('save'),
    mode: 'history', filters: { order_id: '', as_of: '', status: '' }, items: [], total: null,
    inputs: {}, editing: null, preview: '', result: null, record: null,
    pending: false, sequence: 0, error: '', message: '', reloadId: null,
  }
}

export function cancelRequests(state) {
  state.sequence++
  state.pending = false
}

function reset(state, mode) {
  cancelRequests(state)
  Object.assign(state, {
    mode, record: null, result: null, preview: '', editing: null, inputs: {},
    items: [], total: null, error: '', message: '', reloadId: null,
  })
}

export function startEntry(state, kind, sample = false, record = null) {
  reset(state, 'entry')
  state.editing = record
  state.inputs = record ? { ...record.inputs } : {
    ...orderDraft(kind, sample), source_id: kind === 'demo' && sample ? 'O1-001' : '',
  }
}

function failure(state, response) {
  switch (response.status) {
    case 401: return '会话已失效，请刷新后重新登录。'
    case 403: return '当前身份或店铺无权执行此操作，请刷新工作台。'
    case 404: return '找不到该版本，请重新查询历史。'
    case 409:
      state.reloadId = response.data?.reload_id
      return '与已保存的版本冲突，请读取当前版本后再修订。'
    case 400: return response.data?.detail || '请核对订单、日期及金额格式。'
    default: return '操作未确认，请检查服务状态并查询历史后重试。'
  }
}

async function run(state, request, apply) {
  const token = ++state.sequence
  Object.assign(state, { pending: true, error: '', message: '', reloadId: null })
  try {
    const response = await request()
    if (state.sequence !== token) return
    if (!response.ok) state.error = failure(state, response)
    else apply(response.data, response.status)
  } catch {
    if (state.sequence === token) state.error = '未能确认结果，请检查连接并查询历史后重试。'
  } finally {
    if (state.sequence === token) state.pending = false
  }
}

function validRecord(state, row) {
  return row?.shop === state.shop && Number.isSafeInteger(row.id) && row.inputs && row.result
}

export function searchHistory(state, api) {
  if (!state.shop) return
  reset(state, 'history')
  return run(state, () => api.history(state.shop, state.filters), data => {
    if (!data.items.every(item => item.shop === state.shop) || !Number.isInteger(data.total)) {
      throw new Error()
    }
    state.items = data.items
    state.total = data.total
  })
}

export function openRecord(state, api, id) {
  if (!state.shop) return
  reset(state, 'detail')
  return run(state, () => api.record(state.shop, id), data => {
    if (!validRecord(state, data) || String(data.id) !== String(id)) throw new Error()
    state.record = data
  })
}

export function hasPreview(state) {
  return Boolean(state.result && state.preview === JSON.stringify(state.inputs))
}

export function submitEntry(state, api, save) {
  if (state.pending || state.mode !== 'entry' || !state.shop || !state.canCalculate) return
  const inputs = { ...state.inputs }
  if (!save) {
    state.result = null
    state.preview = ''
    return run(state, () => api.preview(state.shop, inputs), data => {
      if (!data.result?.record_status) throw new Error()
      state.preview = JSON.stringify(inputs)
      state.result = data.result
    })
  }
  if (!state.canSave || !hasPreview(state)) return
  if (!inputs.source_id?.trim()) {
    state.error = '请填写稳定的来源记录号，然后重新预览。'
    return
  }
  return run(state, () => api.saveRecord(state.shop, inputs, state.editing?.id), (data, status) => {
    if (![200, 201].includes(status) || !validRecord(state, data)) throw new Error()
    const event = data.event
    if (event?.success !== true || !Number.isSafeInteger(data.version) || event.version !== data.version ||
        (event.object_id != null && event.object_id !== data.id)) throw new Error()
    reset(state, 'detail')
    state.record = data
    state.message = status === 200 ? '内容相同，已打开原记录。' : '保存成功，已记录审计事件。'
  })
}
