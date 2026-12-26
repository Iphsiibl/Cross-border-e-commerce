export const roles = {
  planner: '计划员', buyer: '采购员', manager: '经理', controller: '财务主管', director: '总监',
}
export const depots = { CN: '国内仓', OVERSEAS: '海外仓', FBA: 'FBA' }
export const planStates = {
  stopped: '已停止', paused: '暂停核对', zero: '无需补货', calculated: '待报价',
  quoted: '待选供应商', selected: '待计划复核', ready: '已复核',
}
export const purchaseStates = {
  draft: '草稿', pending: '审批中', approved: '已批准', rejected: '已驳回', checking: '待查证',
  failed: '执行失败', confirmed: '已登记', closed: '已关闭',
}
export const labels = {
  plan: '复算补货', quotes: '比较报价', choose: '确认供应商', review_plan: '补货复核',
  draft: '创建草稿', revise: '修改数量', submit: '提交审批', approve: '批准', reject: '驳回',
  execute: '执行登记', verify: '按原键查证', ship: '发运', receive: '收货', inspect: '质检',
  stock: '入库', exception: '登记异常', close: '核对关闭',
}

export function hasRole(book, ...allowed) {
  return Array.isArray(book.roles) && allowed.some(role => book.roles.includes(role))
}

export function actions(book, po) {
  const result = []
  const { status } = po
  const self = [book.actor, book.username]
  const involved = (actor, username) => self.includes(actor) || self.includes(username)
  const author = book.actor === po.initiator && book.username === po.initiator_username
  if (hasRole(book, 'buyer', 'planner')) {
    if (author && ['draft','pending','approved'].includes(status)) result.push('revise')
    if (author && status === 'draft') result.push('submit')
    if (status === 'approved') result.push('execute')
    if (status === 'checking') result.push('verify')
  }
  if (self.every(Boolean) && po.initiator && po.initiator_username &&
      !involved(po.initiator, po.initiator_username)) {
    if (status === 'pending' && hasRole(book, po.next_node) &&
        !po.events.some(e => e.action === 'approve' && e.revision === po.revision && involved(e.actor, e.username))) {
      result.push('approve', 'reject')
    }
    if (['draft','approved'].includes(status) && hasRole(book, ...(po.chain || []))) result.push('reject')
  }
  if (status === 'confirmed' && hasRole(book, 'planner')) {
    if (po.shipped < po.qty) result.push('ship')
    if (po.received < po.shipped) result.push('receive')
    if (po.inspected < po.received) result.push('inspect')
    if (po.stocked < po.inspected) result.push('stock')
    if (po.shipped > 0) result.push('exception')
    if (book.demo === true && po.qty > 0 && po.outstanding === 0 && po.pending === 0 &&
        [po.shipped,po.received,po.inspected,po.stocked].every(n => n === po.qty)) result.push('close')
  }
  return result
}

export function receiptData(action, po, fields) {
  const { shipment, qty, eta, reason, evidence, confirm } = fields
  const id = po.id
  if (action === 'close' && confirm === true) return { id, reason, confirm }
  if (action === 'ship') return { id, shipment, qty, eta, evidence }
  if (action === 'exception') return { id, shipment, reason, evidence }
  if (['receive','inspect','stock'].includes(action)) return { id, shipment, qty, evidence }
  throw new Error('请明确核对后再关闭')
}

export const transit = () => ({ shipment_id:'', qty:null, eta_available:'', confirmed:false })
export const salesWindow = window_days => ({ window_days, qty_sold:null, qty_cancelled:null,
  is_promo:false, complete:false })
export const erpInput = () => ({ quantity_sug_purchase:null, inventory_scope:'', unit:'',
  window_days:null, sku:'', store:'', observation_date:'' })
export const offer = () => ({
  supplier:'', currency:'', price:'', expires:'', moq:null, carton:null, lead:null,
  price_score:null, lead_score:null, quality:null, delivery:null, compliant:false, evidence:'',
})

export function inputFor(type, book) {
  if (type === 'quotes') return { weights:{ price:null, lead:null, quality:null, delivery:null }, quotes:[offer()] }
  return {
    key:'', sku:'', as_of:'', unit:'', warehouse:'', source:'',
    stock:Object.fromEntries(book.warehouses.map(key => [
      key, { available:null, locked:null, pending:null, transit:null },
    ])),
    sales:[salesWindow(30)], shipments:[], erp:null,
    rule:{ lead_time_days:null, safety_days:null, moq:null, carton:null, unit_cost:'', budget:'',
      season:'', promotion:'' },
  }
}

// 只导入与手工表单相同的字段，禁止文件选择其他计划或携带执行指令。
function check(value, shape, path) {
  const bad = () => { throw new Error('请检查 JSON 字段或类型 · ' + path) }
  if (Array.isArray(shape)) {
    if (!Array.isArray(value)) bad()
    value.forEach((item, i) => check(item, shape[0], path + '[' + i + ']'))
  } else if (shape === null) {
    if (value !== null && !Number.isSafeInteger(value)) bad()
  } else if (typeof shape === 'object') {
    if (!value || typeof value !== 'object' || Array.isArray(value) ||
        Object.keys(value).length !== Object.keys(shape).length) bad()
    for (const key of Object.keys(shape)) check(value[key], shape[key], path + '.' + key)
  } else if (typeof value !== typeof shape) bad()
}

export function readInput(type, book, json, planId) {
  const data = JSON.parse(json)
  const shape = inputFor(type, book)
  if (type === 'plan') {
    shape.shipments = [transit()]
    if (data?.erp !== null) shape.erp = erpInput()
  } else if (data?.plan_id !== undefined) {
    if (data.plan_id !== planId) throw new Error('文件中的计划编号与当前计划不符')
    delete data.plan_id
  }
  check(data, shape, type)
  return data
}

export function fileReader() {
  let serial = 0
  return {
    clear() { serial++ },
    async load(file) {
      const ticket = ++serial
      try {
        const text = await file.text()
        return ticket === serial ? text : null
      } catch {
        if (ticket === serial) throw new Error('文件读取失败，请重选')
        return null
      }
    },
  }
}
