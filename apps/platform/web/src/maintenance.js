export function canMaintain(identity) {
  return Array.isArray(identity?.actions) && identity.actions.includes('maintain')
}

function nonemptyText(value) {
  return typeof value === 'string' && value.trim().length > 0
}

export function maintenanceState() {
  return { summary: null, pending: '', error: '', message: '', report: null, preview: false, confirmed: false }
}

function validReport(data, id) {
  return nonemptyText(id) && data?.id === id && data.valid === true &&
    ['app', 'database', 'spec'].every(k => nonemptyText(data.versions?.[k])) &&
    ['records', 'grants', 'events'].every(k => Number.isSafeInteger(data.counts?.[k]) && data.counts[k] >= 0) &&
    Array.isArray(data.checks) && data.checks.length > 0 &&
    data.checks.every(check => nonemptyText(check?.name) && check.ok === true)
}

export function maintenance(state, api, onRestored) {
  // 预览凭据仅在当前页面内存中保存。切换操作、离开页面或提交一次后立即丢弃。
  let approval = null
  let disposed = false

  function cancel() {
    approval = null
    Object.assign(state, { report: null, confirmed: false, preview: false })
  }

  function dispose() {
    disposed = true
    cancel()
    Object.assign(state, maintenanceState())
  }

  async function run(operation, request, accept) {
    if (disposed || state.pending) return
    cancel()
    Object.assign(state, { pending: operation, error: '', message: '' })
    try {
      const response = await request()
      if (disposed) return
      if (response.ok) return await accept(response.data, response.status)
      if ([401, 403].includes(response.status)) {
        state.summary = null
        state.error = '当前会话无维护权限，请返回工作台重新登录或核对身份。'
      } else {
        state.error = ([400, 409, 503].includes(response.status) && response.data?.detail) ||
          '操作未完成，请刷新后查看维护事件。'
      }
    } catch {
      if (!disposed) state.error = '无法确认操作结果，请刷新并核对维护事件后再决定是否重试。'
    } finally {
      state.pending = ''
    }
  }

  function refresh() {
    return run('refresh', api.maintenance, data => {
      if (!data?.versions || !Array.isArray(data.items) || !Array.isArray(data.events)) throw new Error()
      state.summary = data
    })
  }

  async function backup() {
    if (!state.summary) return
    const created = await run('backup', api.backup, (data, status) => {
      if (status !== 201 || !nonemptyText(data?.id)) throw new Error()
      return data.id
    })
    if (created && !disposed) {
      await refresh()
      if (state.summary && !state.error) state.message = '已创建备份 ' + created
    }
  }

  function inspect(id, preview) {
    if (!state.summary?.items.some(item => item.id === id)) return
    return run(preview ? 'preview' : 'verify',
      () => preview ? api.previewRestore(id) : api.verify(id), data => {
        if (!validReport(data, id) || (preview && !nonemptyText(data.token))) {
          state.error = '无法确认备份完整性或版本，请检查备份后重新校验。'
          return
        }
        const { versions, counts, checks } = data
        state.report = { id, versions, counts, checks }
        state.preview = preview
        if (preview) approval = { id, token: data.token }
      })
  }

  function restore() {
    if (!approval || !state.confirmed || !state.preview || approval.id !== state.report?.id) return
    const { id, token } = approval
    return run('restore', () => api.restore(id, token), data => {
      if (!nonemptyText(data?.previous_id)) throw new Error()
      dispose()
      onRestored()
    })
  }

  return {
    refresh, backup, verify: id => inspect(id, false), preview: id => inspect(id, true),
    restore, cancel, dispose,
  }
}
