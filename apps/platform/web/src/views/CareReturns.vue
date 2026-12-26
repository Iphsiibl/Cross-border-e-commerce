<script setup>
import { computed, ref } from 'vue'
import { decode } from '../market'
import { outstanding, permitted, reasons, returnData, returnSteps, stages, trendRows } from '../care'
import MarketInput from './MarketInput.vue'

const props = defineProps({book:Object,busy:Boolean,ticket:Object})
const emit = defineEmits(['act'])
const indicators = { return_requests:'申请数',received_returns:'实收件数',refund_amount:'退款金额',closed_tickets:'关闭工单数' }
const rows = computed(()=>props.ticket ? returnSteps(props.ticket) : [])
const trends = computed(()=>trendRows(props.book))
const blank = ()=>({ qty:null,amount:'',evidence:'',reason:'unknown',batch:'',supplier:'' })
const stage = ref(rows.value[0] || '')
const form = ref(blank())
const samples = computed(()=>{
  const names={}
  if (rows.value.includes('request')) names.apply_return='载入两件申请'
  if (rows.value.includes('receive')) names.receive_one='载入一件实收'
  return names
})
function fill(data) {
  stage.value=data.stage
  const values=blank()
  for (const key of Object.keys(values)) values[key]=data[key] ?? values[key]
  form.value=values
}
function read(text) {
  const record=decode({ id:v=>v===props.ticket.id,stage:v=>rows.value.includes(v),qty:v=>v===null || Number.isSafeInteger(v),
    amount:'',currency:'',reason:v=>Object.hasOwn(reasons,v),batch:'',supplier:'',evidence:'' },text)
  const fields=returnData(props.ticket,record.stage,record)
  if (['qty','amount','currency'].some(k=>fields[k]!==record[k])) throw new Error('数量、退款金额或币种与所选环节不匹配')
  return record
}
function submit() {
  if (rows.value.includes(stage.value) && !props.busy) emit('act','return_stage',returnData(props.ticket,stage.value,form.value))
}
</script>

<template>
  <section class="surface">
    <div class="panel-header"><h2>本店退货指标</h2><b>数量退货率 · {{ book.state.rate ?? '未知' }}</b></div>
    <p class="muted">申请按单、实收按件，退款以资金凭证为准。履约分母缺失时退货率未知，不根据关联记录推断供应商责任。</p>
    <div class="c-scroll"><table>
      <thead><tr><th>指标</th><th>数值</th><th>事实来源</th><th>不代表</th><th>说明</th></tr></thead>
      <tbody><tr v-for="(name,key) in indicators" :key="key">
        <td>{{ name }}</td><td><b>{{ book.state.metrics[key]?.value ?? '未知' }} {{ book.state.metrics[key]?.currency }}</b></td>
        <td>{{ book.state.metrics[key]?.source_fact }}</td><td>{{ book.state.metrics[key]?.not_representing }}</td>
        <td>{{ book.state.metrics[key]?.note }}</td>
      </tr></tbody>
    </table></div>
  </section>
  <section v-if="ticket" class="surface">
    <h2>退货记录 · 工单 #{{ ticket.id }} · {{ ticket.order }} / {{ ticket.sku }}</h2>
    <p v-if="outstanding(ticket)!=null">尚未实收 {{ outstanding(ticket) }} 件</p>
    <div v-if="ticket.returns.length" class="c-scroll"><table>
      <thead><tr><th>环节</th><th>件数</th><th>退款凭证</th><th>原因</th><th>关联事实</th><th>登记时间</th></tr></thead>
      <tbody><tr v-for="(r,i) in ticket.returns" :key="i">
        <td>{{ stages[r.stage] }}</td><td>{{ r.qty ?? '—' }}</td><td>{{ r.amount || '—' }} {{ r.currency }}</td>
        <td>{{ reasons[r.reason] }}</td><td>{{ r.batch_linked ? '有批次' : '无批次' }} · {{ r.supplier_linked ? '有供应商' : '无供应商' }}</td><td>{{ r.time }}</td>
      </tr></tbody>
    </table></div>
    <p v-else class="muted">尚无退货申请。</p>
    <form v-if="rows.length && permitted(book,'return_stage')" @submit.prevent="submit">
      <MarketInput :book="book" :busy="busy" :parse="read" :samples="samples"
                   :template-data="returnData(ticket,stage,blank())" @load="fill">
        <div class="c-grid">
          <label>退货环节<select v-model="stage" @change="form=blank()">
            <option v-for="k in rows" :key="k" :value="k">{{ stages[k] }}</option>
          </select></label>
          <label v-if="['request','receive'].includes(stage)">本次件数
            <input v-model.number="form.qty" type="number" min="1" :max="stage==='receive' ? outstanding(ticket) : undefined" required>
          </label>
          <label v-if="stage==='refund'">已退款金额 USD<input v-model.trim="form.amount" inputmode="decimal" required></label>
          <label>原因<select v-model="form.reason"><option v-for="(v,k) in reasons" :key="k" :value="k">{{ v }}</option></select></label>
          <label>合成凭证<input v-model.trim="form.evidence" required></label>
          <label>相关批次（选填）<input v-model.trim="form.batch"></label>
          <label>相关供应商（选填）<input v-model.trim="form.supplier"></label>
        </div>
        <button class="primary" :disabled="!form.evidence">登记{{ stages[stage] }}</button>
      </MarketInput>
    </form>
  </section>
  <p v-else class="surface empty">请先在模拟客户窗口建立工单。</p>
  <section v-if="trends.length" class="surface">
    <h2>按月查看退货申请</h2>
    <p class="muted">按 SKU 和原因汇总。批次与供应商仅展示本次查询的临时编号，缺失凭证时不关联。关联不等于责任认定。</p>
    <div class="c-scroll"><table>
      <thead><tr><th>月份</th><th>SKU</th><th>原因</th><th>批次</th><th>供应商</th><th>申请数</th></tr></thead>
      <tbody><tr v-for="(r,i) in trends" :key="i">
        <td>{{ r.month }}</td><td>{{ r.sku }}</td><td>{{ reasons[r.reason] || '未知' }}</td>
        <td>{{ r.batch_id ? '#'+r.batch_id : '未关联' }}</td>
        <td>{{ r.supplier_id ? '#'+r.supplier_id : '未关联' }}</td><td>{{ r.requests }}</td>
      </tr></tbody>
    </table></div>
  </section>
</template>
