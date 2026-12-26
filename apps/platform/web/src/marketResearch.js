import { can, decode } from './market.js'

export const datasets = { competitors:'竞品', trend:'趋势', reviews:'评论', keywords:'关键词', quotes:'供应商报价', expenses:'费用与目标' }
export const fields = { product:'商品', variant:'变体', spec:'规格', price:'价格', currency:'币种' }
export const methods = { manual:'人工录入', file:'授权文件', api:'API 回放', page:'静态页回放' }
export const scenarios = { five:'五件商品', full:'完整评分', down:'趋势下滑', custom:'授权数据' }
export const sections = {
  competitors:{ asin:'ASIN', title:'标题', brand:'品牌', price:'单价 USD', rating:'评分', review_count:'评论数', period:'统计期', bsr:'销售排名' },
  trend:{ month:'完整月份', value:'趋势值' },
  reviews:{ asin:'ASIN', rating:'星级', sentiment:'倾向', text:'评论' },
  quotes:{ supplier_id:'供应商编号', name:'名称', platform:'平台', price:'报价', currency:'币种', spec:'规格',
    min_order_qty:'起订量', unit:'单位', store_rating:'店铺评分', total_revenue:'营业额' },
  expenses:{ price:'假设售价', cost:'采购成本', shipping_fee:'运费', tax_rate:'税率（小数）', storage_fee:'仓储费',
    category:'类目', size_tier:'尺寸分段', fulfillment_fee:'配送费', fee_version:'费表版本', effective_from:'生效日',
    effective_to:'截止日', target_price:'目标采购价', quantity:'数量' },
}
export const numbers = ['review_count','bsr','value','min_order_qty','quantity']
export function numeric(group, key) {
  return numbers.includes(key) || (key==='rating' && group==='reviews')
}
export function datasetRow(group) {
  if (group==='keywords') return ''
  return Object.fromEntries(Object.keys(sections[group]).map(k=>[k,numeric(group,k) ? null : '']))
}
export function blankProject() {
  return { keyword:'',market:'US',as_of:'',product:'',variant:'',spec:'',focus:'',scenario:'custom',site:'',rating:'',reason:'',dataset:{} }
}

function datasetValid(value) {
  if (!value || typeof value!=='object' || Array.isArray(value)) return false
  return Object.entries(value).every(([group,items])=>{
    if (!Object.hasOwn(datasets,group)) return false
    const rows = group==='expenses' ? [items] : items
    return Array.isArray(rows) && rows.every(row=>{
      if (group==='keywords') return typeof row==='string'
      return row && typeof row==='object' && !Array.isArray(row) && Object.entries(row).every(([k,v])=>
        Object.hasOwn(sections[group],k) && (v===null || (numeric(group,k) ? Number.isSafeInteger(v) : typeof v==='string')))
    })
  })
}
export function readProject(text) {
  return decode({ ...blankProject(), market:v=>v==='US', scenario:v=>v==='custom', dataset:datasetValid },text)
}
export function projectPayload(book, form) {
  const { keyword, market, as_of, product, variant, spec, focus, scenario, site, rating, reason } = form
  if (!can(book,'operator') || !Object.hasOwn(scenarios,scenario) || (scenario!=='custom' && !book.demo)) {
    throw new Error('未授权调研项目')
  }
  const data = { keyword,market,as_of,product,variant,spec,focus,scenario }
  if (scenario!=='custom') return data
  const dataset = {}
  for (const [key,rows] of Object.entries(form.dataset)) {
    if (key==='expenses') dataset.expenses = Object.fromEntries(Object.entries(rows).filter(([,v])=>v!=='' && v!==null))
    else if (rows.length) dataset[key]=rows
  }
  return { ...data,site,rating,reason,dataset }
}

export function newPermit() {
  return { market:'US',site:'',purpose:'选品调研',retention:'仅标准字段',evidence:'',expires:'',
    interval:null,timeout:null,retries:null,terms:false,robots:false,enabled:false,methods:[],fields:[] }
}
export function readPermit(text) {
  return decode({ ...newPermit(),market:v=>v==='US',methods:[''],fields:[''],interval:0,timeout:0,retries:0 },text)
}
export function newCollect() {
  return { market:'US',method:'manual',site:'',keyword:'',observed:'',origin:'',url:'',rating:'',reason:'',
    responses:[{ status:200,body:JSON.stringify([{ product:'',variant:'',spec:'',price:'',currency:'' }]) }] }
}
export function readCollect(text) {
  return decode({ ...newCollect(),market:v=>v==='US',method:v=>Object.hasOwn(methods,v),
    responses:[r=>r && Number.isSafeInteger(r.status) && Object.keys(r).every(k=>
      ['status','retry_after','delay'].includes(k) ? Number.isSafeInteger(r[k]) :
      ['body','location'].includes(k) && typeof r[k]==='string')] },text)
}
export function productRows(body) {
  try {
    const raw=JSON.parse(body)
    const rows=Array.isArray(raw) ? raw : [raw]
    return rows.every(row=>row && typeof row==='object' && !Array.isArray(row) &&
      Object.entries(row).every(([k,v])=>Object.hasOwn(fields,k) && typeof v==='string')) ? rows : null
  } catch { return null }
}
export function eligibleChoices(records, conflict) {
  return records.filter(r=>conflict.refs.includes(r.id) && !r.pending)
}
