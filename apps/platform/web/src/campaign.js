import { can, decode } from './market.js'

export function newRow(shop) {
  return { shop,campaign:'',group:'',keyword:'',term:'',sku:'',date:'',currency:'',window:null,
    impressions:null,clicks:null,orders:null,spend:'',sales:'',total_sales:null }
}

export function newReport(shop) {
  return { source:'',start:'',end:'',cutoff:'',rows:[newRow(shop)] }
}

export function readReport(shop, json) {
  const shape = newReport(shop)
  const count = value => value === null || Number.isSafeInteger(value)
  Object.assign(shape.rows[0], {
    shop:value=>value===shop, window:value=>value===null || Number.isSafeInteger(value),
    total_sales:value=>value===null || typeof value==='string',
    impressions:count, clicks:count, orders:count,
  })
  return decode(shape,json)
}

export function references(links,group,report) {
  const month = report?.start.slice(0,7)
  const monthEnd = month && new Date(Date.UTC(+month.slice(0,4), +month.slice(5), 0)).toISOString().slice(0,10)
  return {
    profits:(links?.profits || []).filter(p => group.sku && p.sku===group.sku && p.currency===group.currency &&
      (!report || report.start===month+'-01' && report.end===monthEnd && p.period===month)),
    inventory:(links?.inventory || []).filter(s => group.sku && s.sku===group.sku &&
      (!report || s.as_of===report.end)),
  }
}

export function mayDecide(book, proposal) {
  const me = [book.username, book.actor]
  return can(book,'ads_lead') && proposal.status==='pending' && me.every(Boolean) &&
    [proposal.actor,proposal.username].every(who=>who && !me.includes(who))
}

export function mayRecord(book, proposal) {
  return can(book,'operator') && proposal.status==='approved' &&
    !book.state.experiments?.some(e=>e.proposal_id===proposal.id)
}

export const variables = { bid:'竞价', budget:'预算', negative_keyword:'否定词' }
export const stages = { pending:'待独立审批', approved:'已批准待外部执行', rejected:'已驳回' }
export const levels = { group:'广告组', keyword:'关键词', term:'搜索词', sku:'SKU' }
