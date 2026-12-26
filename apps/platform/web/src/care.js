import { can, decode } from './market.js'

export const pages = { customer:'模拟客户', tickets:'工单队列', returns:'退货与质量', safety:'安全队列',
  knowledge:'知识库', controls:'渠道与规则' }
const rights = {
  service:['receive','assign','dispatch','verify','candidate','takeover','evidence','submit_review','close','return_stage'],
  safety:['acknowledge','safety_review'],
  knowledge:['article','publish','withdraw'],
  care_admin:['switch','tighten'],
}
export function permitted(book, action) {
  return book.demo===true && Object.entries(rights).some(([role,actions])=>can(book,role) && actions.includes(action))
}
export function tabsFor(book) {
  const items=[]
  if (book.demo!==true) return items
  if (can(book,'service')) items.push('customer')
  if (can(book,'service') || can(book,'care_admin')) items.push('tickets','returns')
  if (can(book,'safety')) items.push('safety')
  if (can(book,'knowledge')) items.push('knowledge')
  if (can(book,'care_admin')) items.push('controls')
  return items
}

export const channels = { manual:'手工模拟',file:'文件导入',erp:'模拟 ERP' }
export const outcomes = { delivered:'模拟送达', unknown:'回执未知', failed:'明确未送达',
  unsafe:'不支持安全重试', queued:'先排队' }
export const switches = { global:'全局自动回复',shop:'本店自动回复',return:'退货咨询',other:'其他咨询',emergency:'紧急停用' }
export const stages = { request:'申请',authorize:'授权',receive:'实收',inspect:'检验',dispose:'处置',refund:'退款凭证' }
export const reasons = { quality:'质量',size:'尺码',other:'其他',unknown:'未知' }
export const status = { open:'处理中',review:'待复核',closed:'已关闭' }
export const deliveries = { queued:'排队中',retry:'等待退避',unknown:'回执未知',delivered:'已模拟送达',manual:'转人工',purged:'已清理' }
export const actions = { assign:'分派',dispatch:'处理队列',verify:'查证回执',takeover:'人工接手',candidate:'提取脱敏候选',
  evidence:'补充证据',submit_review:'提交复核',close:'关闭工单',acknowledge:'接收紧急事项',
  safety_review:'完成安全复核',receive:'收到来信',return_stage:'退货登记' }

export function incoming() {
  return { channel:'manual',conversation:'',event:'',order:'',sku:'',category:'通用',text:'',attachment:'',
    vector:true,primary:true,backup:true,template:true,outcome:'delivered' }
}
export function receivedTicket(previousIds,tickets) {
  const previous = new Set(previousIds)
  const added = tickets.filter(t=>!previous.has(t.id))
  return added.length===1 ? added[0].id : null
}
export function readIncoming(book,text) {
  const item=decode({ ...incoming(),channel:v=>Object.hasOwn(channels,v),outcome:v=>Object.hasOwn(outcomes,v) },text)
  if (!permitted(book,'receive') || !book.orders.some(o=>o.order===item.order && o.sku===item.sku)) {
    throw new Error('来信订单和 SKU 不属于当前可用的演练范围')
  }
  return item
}
export function draftArticle() {
  return { title:'',source:'',section:'',site:'US',category:'通用',valid_from:'',valid_to:'',body:'',kind:'document' }
}
export function readArticle(text) {
  return decode({ ...draftArticle(), kind:v=>v==='document' },text)
}

export function ticketActions(book,ticket,message,now) {
  const result=[]
  if (!ticket || ticket.status==='closed' || !message) return result
  if (permitted(book,'receive')) {
    const state=message.status
    if (state==='queued' || (state==='retry' && Date.parse(message.next_at)<=now)) result.push('dispatch')
    if (state==='unknown') result.push('verify')
    if (['queued','retry','unknown'].includes(state)) result.push('takeover')
    result.push('assign','evidence')
    if (ticket.status==='open' && ['manual','delivered','purged'].includes(state)) result.push('submit_review')
    if (ticket.status==='review' && (!ticket.urgent || (ticket.reviewed && ticket.safety_status==='reviewed'))) result.push('close')
    if (state!=='purged' && message.citations?.length) result.push('candidate')
  }
  if (ticket.urgent && permitted(book,'acknowledge')) {
    if (ticket.safety_status==='pending') result.push('acknowledge')
    if (ticket.safety_status==='acknowledged') result.push('safety_review')
  }
  return result
}

export function outstanding(ticket) {
  const request=ticket.returns.find(row=>row.stage==='request')
  if (!request) return null
  return request.qty-ticket.returns.filter(row=>row.stage==='receive').reduce((sum,r)=>sum+r.qty,0)
}
export function returnSteps(ticket) {
  if (ticket.status==='closed') return []
  const left=outstanding(ticket)
  if (left===null) return ['request']
  return Object.keys(stages).filter(k=>k==='receive' ? left>0 : !ticket.returns.some(r=>r.stage===k))
}
export function returnData(ticket,stage,form) {
  const { evidence,reason,batch,supplier }=form
  return { id:ticket.id,stage,evidence,reason,batch,supplier,
    qty:['request','receive'].includes(stage) ? form.qty : null,
    amount:stage==='refund' ? form.amount : '', currency:stage==='refund' ? 'USD' : '' }
}

export function trendRows(book) {
  if (!tabsFor(book).includes('returns')) return []
  const anonymous = id => id===null || (Number.isSafeInteger(id) && id>0)
  return (book.state.trends || []).filter(row=>anonymous(row.batch_id) && anonymous(row.supplier_id))
    .map(({month,sku,requests,batch_id,supplier_id,reason})=>({month,sku,requests,batch_id,supplier_id,reason}))
}
