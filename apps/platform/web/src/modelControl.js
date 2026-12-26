export function modelControl() {
  return { data: null, pending: '', confirm: false, denied: false, error: '', sequence: 0 }
}

export function clearControl(state) {
  Object.assign(state, modelControl(), { sequence: state.sequence + 1 })
}

function flag(value) {
  if (typeof value !== 'boolean') throw new Error()
  return value
}

function count(value) {
  if (!Number.isSafeInteger(value) || value < 0) throw new Error()
  return value
}

const optional = value => value === null ? null : count(value)

function projection({ available, enabled, busy, revision, last }) {
  return {
    available: flag(available), enabled: flag(enabled), busy: flag(busy), revision: count(revision),
    last: last === null ? null : {
      passed: flag(last.passed), elapsed_ms: count(last.elapsed_ms),
      input_tokens: optional(last.input_tokens), output_tokens: optional(last.output_tokens),
      max_cost_micro_cny: optional(last.max_cost_micro_cny),
    },
  }
}

export function costText(micro) {
  if (micro === null) return '暂无数据'
  const digits = String(count(micro)).padStart(7, '0')
  return digits.slice(0, -6) + '.' + digits.slice(-6) + ' 元'
}

export function canAct({ data, denied, pending }, action) {
  if (denied || (pending && !(pending === 'test' && action === 'disable'))) return false
  if (action === 'read') return true
  if (!data) return false
  if (action === 'disable') return data.enabled
  if (!data.available || data.busy) return false
  return action === 'enable' ? !data.enabled : action === 'test' && data.enabled
}

export async function perform(state, api, action) {
  if (!canAct(state, action) || (action === 'test' && !state.confirm)) return
  const token = ++state.sequence
  Object.assign(state, { pending: action, confirm: false, error: '' })
  try {
    let result = action === 'read' ? await api.modelStatus() : await api.changeModel({
      action, revision: state.data.revision, ...(action === 'test' ? { confirm: true } : {}),
    })
    if (state.sequence !== token) return
    // 写冲突只重读一次，永不自动重发真实调用。
    if (action !== 'read' && result.status === 409) {
      state.data = null
      result = await api.modelStatus()
      if (state.sequence !== token) return
      state.error = '状态已变更，已重新读取。请核对结果，操作未自动重试。'
    }
    if (result.status === 401 || result.status === 403) {
      clearControl(state)
      state.denied = true
      return
    }
    if (!result.ok) throw new Error()
    state.data = projection(result.data)
  } catch {
    if (state.sequence !== token) return
    state.data = null
    state.error = '无法确认最新状态，请先刷新状态核对。操作不会自动重试。'
  } finally {
    if (state.sequence === token) state.pending = ''
  }
}
