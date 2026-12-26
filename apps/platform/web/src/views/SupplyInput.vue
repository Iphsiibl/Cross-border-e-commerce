<script setup>
import { computed, onBeforeUnmount, ref } from 'vue'
import { depots, erpInput, fileReader, inputFor, offer, readInput, salesWindow, transit } from '../supply'

const props = defineProps({ book:Object, busy:Boolean, planId:Number })
const emit = defineEmits(['act'])
const type = props.planId ? 'quotes' : 'plan'
const blank = () => inputFor(type, props.book)
const form = ref(blank())
const error = ref('')
const origin = ref('')
const loading = ref(false)
const reader = fileReader()
onBeforeUnmount(reader.clear)
const stockFields = { available:'可用', locked:'锁定', pending:'待检', transit:'在途' }
const countFields = { lead_time_days:'交期（天）', safety_days:'安全天数', moq:'起订量', carton:'每箱件数' }
const moneyFields = { unit_cost:'单价（CNY）', budget:'预算（CNY）', season:'季节系数', promotion:'促销系数' }
const dimensions = { price:'价格', lead:'交期', quality:'质量', delivery:'履约率' }
const scoreFields = { price_score:'价格分', lead_score:'交期分', quality:'质量分', delivery:'履约分' }
const total = computed(() => Object.values(form.value.weights).reduce((a,b)=>a+Number(b),0))

function fill(text, name) {
  reader.clear()
  loading.value = false
  try {
    form.value = readInput(type, props.book, text, props.planId)
    origin.value = name
    error.value = ''
  } catch (e) {
    error.value = e instanceof SyntaxError ? '文件不是有效 JSON，请检查格式。' : e.message
  }
}
function sample(key) {
  const data = props.book.sample[key]
  fill(JSON.stringify(type === 'quotes' ? { ...data, plan_id:props.planId } : data), '合成演练 · ' + key)
}
async function load(event) {
  const file = event.target.files[0]
  if (!file) return
  event.target.value = ''
  loading.value = true
  try {
    const text = await reader.load(file)
    if (text !== null) fill(text, file.name)
  } catch (e) {
    loading.value = false
    error.value = e.message
  }
}
function submit() {
  if (props.busy || loading.value || error.value) return
  const data = JSON.parse(JSON.stringify(form.value))
  if (type === 'quotes') data.plan_id = props.planId
  emit('act', type, data)
}
</script>

<template>
  <form @submit.prevent="submit">
    <fieldset :disabled="busy">
      <p class="muted">可直接填写，或读取本机 JSON 后核对再提交。小数按文本填写，数量与评分用整数。</p>
      <div class="s-row">
        <input type="file" accept=".json,application/json" aria-label="读取 JSON 文件" @change="load">
        <button v-if="book.demo && book.sample?.[type]" type="button" @click="sample(type)">载入合成样例</button>
        <button v-if="book.demo && !planId && book.sample?.plan100" type="button" @click="sample('plan100')">载入 100 件演练</button>
        <button type="button" @click="fill(JSON.stringify(blank()),'')">清空表单</button>
      </div>
      <p v-if="loading" role="status">正在读取本机文件…</p>
      <p v-else-if="error" role="alert" class="s-note">{{ error }} 请重新读取或清空表单。</p>
      <p v-else-if="origin" role="status">已载入 {{ origin }}，请核对下方各项。</p>
      <details><summary>查看 JSON 结构 · 随表单更新</summary><pre>{{ JSON.stringify(form,null,2) }}</pre></details>
      <fieldset :disabled="loading || !!error">
        <template v-if="!planId">
          <div class="s-fields">
            <label>计划唯一键<input v-model.trim="form.key" placeholder="每次调整用新键" required></label>
            <label>SKU<input v-model.trim="form.sku" required></label>
            <label>观察日<input v-model="form.as_of" type="date" required></label>
            <label>单位<input v-model.trim="form.unit" placeholder="件" required></label>
            <label>采购入库仓<select v-model="form.warehouse" required>
              <option value="" disabled>请选择</option><option v-for="key in book.warehouses" :key="key" :value="key">{{ depots[key] }}</option>
            </select></label>
            <label>来源<input v-model.trim="form.source" placeholder="来源文件或凭据号" required></label>
          </div>
          <div class="s-scroll"><table>
            <thead><tr><th>仓别</th><th v-for="name in stockFields" :key="name">{{ name }}</th></tr></thead>
            <tbody><tr v-for="(row,key) in form.stock" :key="key"><td>{{ depots[key] }}</td>
              <td v-for="(name,field) in stockFields" :key="field">
                <input :aria-label="depots[key]+name" v-model.number="row[field]" type="number" min="0" required>
              </td>
            </tr></tbody>
          </table></div>
          <div class="panel-header"><h3>销售窗口</h3><button type="button" @click="form.sales.push(salesWindow(null))">添加窗口</button></div>
          <div class="s-fields" v-for="(row,i) in form.sales" :key="i">
            <label>天数<select v-model="row.window_days" required><option v-for="n in [30,14,7,3]" :key="n" :value="n">{{ n }}</option></select></label>
            <label>销量<input v-model.number="row.qty_sold" type="number" min="0" required></label>
            <label>取消量<input v-model.number="row.qty_cancelled" type="number" min="0" required></label>
            <label>含促销<input v-model="row.is_promo" type="checkbox"></label>
            <label>数据完整<input v-model="row.complete" type="checkbox"></label>
            <button type="button" @click="form.sales.splice(i,1)">移除窗口</button>
          </div>
          <div class="panel-header"><h3>在途抵扣凭据</h3><button type="button" @click="form.shipments.push(transit())">添加在途货件</button></div>
          <div class="s-fields" v-for="(row,i) in form.shipments" :key="i">
            <label>货件号<input v-model.trim="row.shipment_id" required></label>
            <label>数量<input v-model.number="row.qty" type="number" min="1" required></label>
            <label>预计可用日<input v-model="row.eta_available" type="date" required></label>
            <label>已确认<input v-model="row.confirmed" type="checkbox"></label>
            <button type="button" @click="form.shipments.splice(i,1)">移除货件</button>
          </div>
          <h3>补货参数</h3>
          <div class="s-fields">
            <label v-for="(label,k) in countFields" :key="k">{{ label }}<input v-model.number="form.rule[k]" type="number" min="0" required></label>
            <label v-for="(label,k) in moneyFields" :key="k">{{ label }}<input v-model.trim="form.rule[k]" inputmode="decimal" required></label>
          </div>
          <label class="s-row"><input type="checkbox" :checked="!!form.erp" @change="form.erp=$event.target.checked ? erpInput() : null">提供模拟 ERP 对照</label>
          <div v-if="form.erp" class="s-fields">
            <label>对照 SKU<input v-model.trim="form.erp.sku" required></label>
            <label>店铺<input v-model.trim="form.erp.store" required></label>
            <label>观察日<input v-model="form.erp.observation_date" type="date" required></label>
            <label>单位<input v-model.trim="form.erp.unit" required></label>
            <label>窗口天数<input v-model.number="form.erp.window_days" type="number" min="1" required></label>
            <label>建议数量<input v-model.number="form.erp.quantity_sug_purchase" type="number" min="0" required></label>
            <label>库存范围<input v-model.trim="form.erp.inventory_scope" required></label>
          </div>
        </template>
        <template v-else>
          <h3>评分权重 · 合计 {{ total }} / 100</h3>
          <div class="s-fields">
            <label v-for="(name,k) in dimensions" :key="k">{{ name }}<input v-model.number="form.weights[k]" type="number" min="0" max="100" required></label>
          </div>
          <section v-for="(row,i) in form.quotes" :key="i" class="s-card">
            <div class="panel-header"><b>供应商 {{ i+1 }}</b><button type="button" @click="form.quotes.splice(i,1)">移除报价</button></div>
            <div class="s-fields">
              <label>供应商<input v-model.trim="row.supplier" required></label>
              <label>币种<input v-model.trim="row.currency" placeholder="CNY" required></label>
              <label>报价单价<input v-model.trim="row.price" inputmode="decimal" required></label>
              <label>有效至<input v-model="row.expires" type="date" required></label>
              <label>起订量<input v-model.number="row.moq" type="number" min="0" required></label>
              <label>每箱件数<input v-model.number="row.carton" type="number" min="1" required></label>
              <label>交期（天）<input v-model.number="row.lead" type="number" min="0" required></label>
              <label v-for="(name,k) in scoreFields" :key="k">{{ name }}<input v-model.number="row[k]" type="number" min="0" max="100" required></label>
              <label>合规<input v-model="row.compliant" type="checkbox"></label>
            </div>
            <label>质检及评分依据<input v-model.trim="row.evidence" placeholder="缺少依据将列出淘汰原因"></label>
          </section>
          <button type="button" @click="form.quotes.push(offer())">添加报价</button>
        </template>
        <p><button class="primary" :disabled="!!planId && (total!==100 || !form.quotes.length)">
          {{ planId ? '比较报价' : '保存并复算补货' }}
        </button></p>
      </fieldset>
    </fieldset>
  </form>
</template>
