import { access } from './imports.js'

export const evidenceNames = { orders: '订单', rates: '汇率', settlements: '结算' }
const positive = n => Number.isSafeInteger(n) && n > 0
const text = value => typeof value === 'string' && value.trim().length > 0
const list = values => Array.isArray(values) && values.every(text)

export function investigationState() {
  return { data: null, pending: false, denied: false, error: '', sequence: 0 }
}

export function clearInvestigation(state) {
  Object.assign(state, investigationState(), { sequence: state.sequence + 1 })
}

function projection(data, snapshot, difference) {
  const { classification, hypotheses, missing, checklist, evidence } = data
  if (data.mode !== 'rules' || data.snapshot_id !== snapshot.id || data.ref !== difference.refs[1] ||
      !text(classification) || ![hypotheses, missing, checklist].every(list) ||
      !Array.isArray(evidence) || evidence.length !== 3) throw new Error()
  const entries = new Map(snapshot.rows.map(row => [row.id, row]))
  const tools = Object.keys(evidenceNames).map(tool => {
    const { refs, facts } = evidence.find(item => item.tool === tool)
    if (!list(facts) || !Array.isArray(refs) || !refs.every(positive)) throw new Error()
    if (tool === 'settlements') {
      if (refs.length !== 2 || refs.some((ref, i) =>
        ref !== difference.refs[i] || entries.get(ref)?.kind !== ['expected','actual'][i])) throw new Error()
    } else if (refs.some(ref => entries.get(ref)?.kind !== tool)) throw new Error()
    return { tool, refs, facts }
  })
  return { classification, hypotheses, missing, checklist, evidence: tools }
}

export async function investigate(state, api, identity, snapshot, ref) {
  clearInvestigation(state)
  const token = state.sequence
  if (access(identity) !== 'write' || !positive(snapshot?.id) || !text(snapshot.shop) || !positive(ref)) return
  const difference = snapshot.settlement.differences.find(row => row.refs[1] === ref)
  if (!difference) return
  state.pending = true
  try {
    const { ok, status, data } = await api.investigation(snapshot.id, snapshot.shop, ref)
    if (state.sequence !== token) return
    if ([401,403].includes(status)) {
      state.denied = true
      state.error = '当前会话无权调查此项，请返回工作台核对身份。'
    } else if (!ok || status !== 200) {
      throw new Error()
    } else {
      state.data = projection(data, snapshot, difference)
    }
  } catch {
    if (state.sequence === token) state.error = '调查数据不可用，请核对快照与明细后重试。'
  } finally {
    if (state.sequence === token) state.pending = false
  }
}
