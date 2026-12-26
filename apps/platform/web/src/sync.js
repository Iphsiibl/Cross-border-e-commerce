export const sources = { replay: '本地回放', erp: '模拟 ERP 只读' }
export const scenarios = {
  normal: '正常分页', repeat: '重复页', refund: '延迟退款', renamed: '字段改名', rate: '限流', drift: '覆盖量变化',
}
export const categories = { normal: '正常', refund: '退货退款', cancelled: '取消', exception: '异常', other: '其他边界' }
export const labels = {
  queued: '排队中', running: '执行中', paused: '已暂停', cancelled: '已取消',
  failed: '失败', completed: '已完成', incomplete: '未完成',
}
export const controls = { pause: '暂停', cancel: '取消', resume: '续跑', retry: '重试' }
const allowed = {
  pause: ['queued', 'running'], cancel: ['queued', 'running', 'paused', 'failed', 'incomplete'],
  resume: ['paused'], retry: ['failed'],
}

export function canSync(identity) {
  return Array.isArray(identity?.roles) && identity.roles.includes('admin')
}

export function jobActions(job) {
  if (!Array.isArray(job.actions)) return []
  return job.actions.filter(action => typeof action === 'string' && Object.hasOwn(allowed, action) &&
    allowed[action].includes(job.state))
}

export function uncovered(coverage) {
  return Object.keys(categories).filter(key => coverage[key] === 0).map(key => categories[key])
}

export function syncState() {
  return {
    shops: [], jobs: [], selected: null, preview: null, pending: '', error: '', loaded: false, stopped: false,
  }
}

export function activeJob(state) {
  return state.jobs.find(job => job.id === state.selected) || state.jobs[0]
}

export function canPoll(state) {
  return state.loaded && !state.pending && !state.stopped
}

export function scopeKey({ source, shop, warehouse }) {
  return JSON.stringify([source, shop, warehouse])
}

const text = value => typeof value === 'string' && value.trim().length > 0
const count = value => Number.isSafeInteger(value) && value >= 0
const hasCoverage = data => count(data?.total) && Object.keys(categories).every(key => count(data.coverage?.[key]))
const validScope = s => text(s?.shop) && text(s.warehouse) && text(s.source) && Object.hasOwn(sources, s.source)
const validJob = job => validScope(job) && count(job.id) && job.id > 0 && text(job.state) &&
  Object.hasOwn(labels, job.state) && hasCoverage(job) && [job.checkpoint, job.attempts, job.processed].every(count)

function requestBody(shops, { shop, warehouse, source, scenario, start, end, scheduled_at }) {
  const scope = shops.find(s => scopeKey(s) === scopeKey({ shop, warehouse, source }))
  if (!scope || !text(start) || !text(end) || end < start || !Object.hasOwn(scenarios, scenario) ||
      (source === 'erp' && scenario !== 'normal')) return null
  return { source, shop, warehouse, start, end, scenario, scheduled_at }
}

export function syncActions(state, api, identity) {
  let sequence = 0
  let snapshot = null

  function invalidate() {
    if (state.pending === 'preview') {
      sequence++
      state.pending = ''
    }
    snapshot = null
    state.preview = null
  }

  function clear() {
    invalidate()
    Object.assign(state, { shops: [], jobs: [], selected: null, loaded: false })
  }

  function stop() {
    sequence++
    clear()
    state.stopped = true
    state.pending = ''
  }

  async function perform(action, request, accept, silent = false) {
    if (state.stopped || state.pending || !canSync(identity)) return
    const token = ++sequence
    state.pending = action
    if (!silent) state.error = ''
    try {
      const { ok, status, data } = await request()
      if (sequence !== token) return
      if ([401, 403].includes(status)) {
        stop()
        state.error = '会话或店仓授权已失效，已停止读取。请返回工作台核对权限。'
        return
      }
      if (!ok) {
        if (action === 'refresh') clear()
        invalidate()
        state.error = text(data?.detail) ? data.detail : '请求未完成，请检查当前范围与任务状态。'
        return
      }
      accept(data, status)
    } catch {
      if (sequence !== token) return
      if (action === 'refresh') clear()
      invalidate()
      state.error = '未收到有效的任务结果，请刷新任务中心核对。'
    } finally {
      if (sequence === token) state.pending = ''
    }
  }

  function refresh(silent = false) {
    return perform('refresh', () => api.syncJobs(), data => {
      if (!Array.isArray(data.shops) || !data.shops.every(validScope) ||
          !Array.isArray(data.jobs) || !data.jobs.every(validJob)) throw new Error()
      if (snapshot && !data.shops.some(s => scopeKey(s) === scopeKey(snapshot))) invalidate()
      state.shops = data.shops
      state.jobs = data.jobs
      state.loaded = true
    }, silent)
  }

  function preview(inputs) {
    if (state.stopped || state.pending) return
    invalidate()
    const body = requestBody(state.shops, inputs)
    if (!body) {
      state.error = '请选择已授权店仓、有效日期范围和适用的同步场景。'
      return
    }
    return perform('preview', () => api.syncPreview(body), data => {
      if (!hasCoverage(data) || data.source !== body.source || !text(data.token)) throw new Error()
      snapshot = body
      state.preview = data
    })
  }

  function update(job) {
    state.jobs = [job, ...state.jobs.filter(row => row.id !== job.id)]
    state.selected = job.id
  }

  function submit(inputs) {
    if (!snapshot || state.pending || state.stopped) return
    const body = requestBody(state.shops, inputs)
    if (JSON.stringify(body) !== JSON.stringify(snapshot)) {
      invalidate()
      state.error = '同步范围或计划已变化，请重新预览。'
      return
    }
    const token = state.preview.token
    invalidate()
    return perform('submit', () => api.syncSubmit({ ...body, token }), (job, status) => {
      if (status !== 201 || !validJob(job) || scopeKey(job) !== scopeKey(body) ||
          job.start !== body.start || job.end !== body.end || job.scenario !== body.scenario) throw new Error()
      update(job)
    })
  }

  function control(id, action) {
    const job = state.jobs.find(row => row.id === id)
    if (!job || !jobActions(job).includes(action)) return
    return perform(action, () => api.syncAction(id, action), (current, status) => {
      if (status !== 200 || !validJob(current) || current.id !== id ||
          scopeKey(current) !== scopeKey(job)) throw new Error()
      update(current)
    })
  }

  return { refresh, preview, submit, control, invalidate, stop }
}
