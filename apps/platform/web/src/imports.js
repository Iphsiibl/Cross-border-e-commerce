export const kinds = { orders: '订单行', fees: '逐项费用', rates: '历史汇率', expected: '订单预期', actual: '实际结算' }
export const statuses = { new: '新增', duplicate: '重复', conflict: '冲突', incomplete: '待补', error: '错误' }
export const historyStatuses = { new: '新增', incomplete: '待补', linked: '已关联' }
export const moneyFields = ['sales', 'discount', 'refund', 'received', 'amount', 'expected_amount']

export function access(identity) {
  const roles = identity?.roles
  if (!Array.isArray(roles)) return ''
  return roles.includes('finance') ? 'write' : roles.includes('viewer') ? 'read' : ''
}

export function isSampleShop(identity, shop) {
  return identity.workspace?.kind === 'demo' && identity.workspace.code === 'DEMO' && shop === 'US-01'
}

const count = n => Number.isSafeInteger(n) && n >= 0
const positive = n => count(n) && n > 0
const hasText = text => typeof text === 'string' && text.trim().length > 0
class ImportError extends Error {}

export async function payload(form, shop) {
  const { source, kind, period, file, sheet, mapping, units } = form
  if (!hasText(source) || !period || !file) throw new ImportError('请填写来源、选择账期和文件。')
  const fmt = file.name.split('.').pop().toLowerCase()
  if (!['csv', 'json', 'xlsx'].includes(fmt)) throw new ImportError('只支持 CSV、JSON 或 XLSX 文件。')
  if (fmt === 'xlsx' && !hasText(sheet)) throw new ImportError('请填写要读取的工作表名。')
  const pairs = mapping.map(({ from, to }) => [from.trim(), to])
  if (pairs.some(([from, to]) => !from || to === '') || new Set(pairs.map(([from]) => from)).size !== pairs.length) {
    throw new ImportError('请补全映射，每个原列名只能出现一次。')
  }
  const bytes = new Uint8Array(await file.arrayBuffer())
  let binary = ''
  for (let i = 0; i < bytes.length; i += 16384) {
    binary += String.fromCharCode(...bytes.subarray(i, i + 16384))
  }
  return {
    shop, source: source.trim(), kind, period, fmt, filename: file.name, content: btoa(binary),
    sheet: fmt === 'xlsx' ? sheet : null, mapping: Object.fromEntries(pairs), units: { ...units },
  }
}

function emptyFile() {
  return { file: null, sheet: '', units: {}, mapping: [] }
}

export function importState(demo = false) {
  return {
    form: { kind: 'orders', period: demo ? '2026-11' : '', source: demo ? '合成样例 A' : '', ...emptyFile() },
    history: null, filters: {}, pending: '', error: '', preview: null, links: [], reason: '', receipt: null,
  }
}

export function queryForExport(state) {
  const params = { ...state.filters }
  if (!params.batch_id) params.version = state.history.version
  return params
}

const isMap = value => value && typeof value === 'object' && !Array.isArray(value)

function validPreview(data, source) {
  return typeof data?.blocked === 'boolean' && count(data.version) && Array.isArray(data.rows) &&
    data.rows.length > 0 && Object.keys(statuses).every(key => count(data.counts?.[key])) &&
    data.rows.every(row => {
      if (!positive(row.line) || !Object.hasOwn(statuses, row.status) || !isMap(row.raw) ||
          !isMap(row.values) || !Array.isArray(row.errors) || !Array.isArray(row.missing) ||
          !Array.isArray(row.matches) || !row.matches.every(m => hasText(m.source) && isMap(m.values))) return false
      if (data.blocked || row.status !== 'conflict') return true
      if (row.matches.length !== 1) return false
      return row.resolution === (row.matches[0].source === source ? 'correct' : 'link')
    })
}

export function canConfirm({ preview, pending, links, reason }) {
  if (pending || !preview || preview.blocked || !hasText(preview.token) || preview.counts.error) return false
  return preview.rows.every(row => {
    if (row.status === 'error' || row.errors.length || row.resolution === 'review') return false
    if (row.status !== 'conflict') return true
    if (row.matches.length !== 1) return false
    return row.resolution === 'link' ? links.includes(row.line) : row.resolution === 'correct' && hasText(reason)
  })
}

export function canReview({ preview, pending }, form, line) {
  if (pending || !preview?.blocked || !hasText(preview.token) || form.kind !== 'fees') return false
  const row = preview.rows.find(item => item.line === line)
  if (row?.status !== 'conflict' || row.resolution !== 'review' || row.errors.length ||
      row.missing.length || row.matches.length !== 1) return false
  const other = row.matches[0]
  return (other.source !== form.source.trim() || row.manual_conflict === true) && hasText(row.values.currency) &&
    row.values.currency === other.values.currency && hasText(row.values.amount) && hasText(other.values.amount)
}

// 清单只含行号和诊断。按 CSV 规则转义，避免表头等输入被表格程序当成公式执行。
export function errorCsv(rows) {
  function quote(cell) {
    const text = String(cell)
    const safe = /^[\s\u0000-\u001f]*[=+\-@＝＋－＠]/u.test(text) ? "'" + text : text
    return '"' + safe.replaceAll('"', '""') + '"'
  }
  const lines = [['行号', '状态', '问题说明']]
  for (const row of rows) {
    for (const issue of [...row.errors, row.reason].filter(Boolean)) {
      lines.push([row.line, statuses[row.status], issue])
    }
  }
  return '\ufeff' + lines.map(line => line.map(quote).join(',')).join('\r\n')
}

export function importActions(state, api, identity, shop) {
  let sequence = 0
  let snapshot = null

  function cancel() {
    sequence++
    snapshot = null
    Object.assign(state, { preview: null, links: [], reason: '', pending: '', error: '', receipt: null })
  }

  // 原生文件框销毁时同步丢弃原文件及列设置，重新进入时只认新选择的文件。
  function clearFile() {
    cancel()
    Object.assign(state.form, emptyFile())
  }

  function start() {
    clearFile()
    if (!state.history) return browse()
  }

  async function perform(action, request, accept) {
    if (!shop || !access(identity) || (action !== 'browse' && access(identity) !== 'write')) return
    const token = ++sequence
    state.error = ''
    state.pending = action
    try {
      const response = await request(() => sequence === token)
      if (sequence !== token) return
      const { status, data, ok } = response
      if ([401, 403].includes(status)) {
        clearFile()
        state.filters = {}
        state.history = null
        state.error = '会话或店铺权限已变更，请返回工作台重新核对。'
        return
      }
      if (!ok) {
        if (status === 409) throw new ImportError('数据已变更或预览失效，请重新预检后再确认。')
        throw new ImportError(hasText(data?.detail) ? data.detail : '请求被拒绝，请检查后重试。')
      }
      return accept(data, status)
    } catch (error) {
      if (sequence !== token) return
      if (action === 'confirm' || action === 'review') cancel()
      state.error = error instanceof ImportError ? error.message : '未收到有效结果，请核对批次记录后重试。'
    } finally {
      if (sequence === token) state.pending = ''
    }
  }

  function browse(filters = {}) {
    clearFile()
    state.history = null
    const params = { ...filters, shop }
    return perform('browse', () => api.imports(params), data => {
      if (!count(data.version) || !Array.isArray(data.items) || !Array.isArray(data.batches) || !data.fields) {
        throw new Error()
      }
      state.history = data
      state.filters = params
    })
  }

  function preview(form) {
    cancel()
    return perform('preview', async active => {
      const body = await payload(form, shop)
      if (!active()) return
      snapshot = JSON.stringify(body)
      return api.previewImport(body)
    }, data => {
      if (!validPreview(data, form.source.trim())) throw new Error()
      state.preview = data
    })
  }

  function submit(action, form, fields, send, accept) {
    const { token } = state.preview
    return perform(action, async active => {
      const body = await payload(form, shop)
      if (!active()) return
      if (snapshot !== JSON.stringify(body)) throw new ImportError('文件或映射已变化，请重新预检。')
      return send({ ...body, token, ...fields })
    }, accept)
  }

  function review(form, line) {
    if (!canReview(state, form, line)) return
    return submit('review', form, { line }, api.reviewQuality, (data, status) => {
      if (status !== 200 || data?.ok !== true) throw new Error()
      cancel()
      return true
    })
  }

  function confirm(form) {
    if (!canConfirm(state)) return
    const links = state.preview.rows.filter(row => row.resolution === 'link').map(row => row.line)
    const reason = state.reason.trim()
    return submit('confirm', form, { links, reason }, api.confirmImport, (data, status) => {
      if (![200, 201].includes(status) || !positive(data?.batch_id) || !positive(data.version) ||
          !count(data.count) || !count(data.duplicates) || data.count + data.duplicates === 0) throw new Error()
      cancel()
      state.receipt = data
    })
  }

  function download(type, kind, fmt, save) {
    if (state.pending || (type === 'sample' && !isSampleShop(identity, shop))) return
    if (type === 'export' && !state.history) return
    const params = type === 'export' ? queryForExport(state) : { shop, kind }
    if (type === 'sample') params.fmt = fmt
    return perform(type, () => api.importFile(type, params), blob => {
      if (!(blob instanceof Blob) || !blob.size) throw new Error()
      save(blob, type === 'export' ? 'records.csv' : kind + '-' + type + '.' + (type === 'sample' ? fmt : 'csv'))
    })
  }

  return { browse, start, preview, confirm, review, download, cancel, clearFile }
}
