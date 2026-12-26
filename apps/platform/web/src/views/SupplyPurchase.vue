<script setup>
import { computed, reactive, ref } from 'vue'
import { actions, depots, labels, purchaseStates, receiptData, roles } from '../supply'

const props = defineProps({ book:Object, busy:Boolean, po:Object, receiving:Boolean })
const emit = defineEmits(['act', 'next'])
const allowed = computed(() => actions(props.book, props.po))
const risk = { low:'低', medium:'中', high:'高' }
const scenario = ref('normal')
const reason = ref('')
const revision = reactive({ qty:null, reason:'' })
const progress = computed(() => allowed.value.filter(a =>
  ['ship','receive','inspect','stock','exception','close'].includes(a)))
const step = ref('')
const empty = () => ({ shipment:'', qty:null, eta:'', reason:'', evidence:'', confirm:false })
const form = ref(empty())
const selected = computed(() => props.po.shipments.find(s=>s.shipment === form.value.shipment))
const remaining = computed(() => {
  const s = selected.value
  if (step.value === 'ship') return props.po.qty - props.po.shipped
  if (!s) return null
  return { receive:s.qty-s.received, inspect:s.received-s.inspected, stock:s.inspected-s.stocked }[step.value]
})
function open(action) {
  step.value = action
  form.value = empty()
  if (action !== 'ship' && props.po.shipments.length === 1) form.value.shipment = props.po.shipments[0].shipment
}
function sample() {
  const data = props.book.sample[step.value]
  const entries = props.po.events.filter(e => e.action === step.value && e.shipment === data.shipment)
  form.value = { ...empty(), ...data, confirm:false }
  if (entries.length) {
    form.value.evidence = data.evidence + '-' + (entries.length+1)
    if (remaining.value != null) form.value.qty = remaining.value
  }
}
function send(action, data = {}) {
  if (!props.busy && allowed.value.includes(action)) emit('act', action, { ...data, id:props.po.id })
}
</script>

<template>
  <section class="surface">
    <div class="panel-header">
      <h2>#{{ po.id }} · {{ po.sku }} · {{ purchaseStates[po.status] }}</h2>
      <button v-if="!receiving && ['confirmed','closed'].includes(po.status)" type="button" @click="emit('next')">查看货件到货 →</button>
    </div>
    <p class="muted">计划 #{{ po.plan_id }} · 观察日 {{ po.as_of }} · {{ depots[po.warehouse] }} · {{ po.supplier }} · 采购键 {{ po.key }}</p>
    <div class="s-stats">
      <div>订购 · {{ po.unit }}<b>{{ po.qty }}</b></div>
      <template v-if="receiving">
        <div>发运<b>{{ po.shipped }}</b></div><div>实收<b>{{ po.received }}</b></div>
        <div>未收<b>{{ po.outstanding }}</b></div><div>待检<b>{{ po.pending }}</b></div>
        <div>已检<b>{{ po.inspected }}</b></div><div>已入库<b>{{ po.stocked }}</b></div>
      </template>
      <template v-else>
        <div>单价<b>{{ po.unit_cost }}</b></div><div>货值 · {{ po.currency }}<b>{{ po.amount }}</b></div>
        <div>风险<b>{{ risk[po.risk] }}</b></div><div>审批版次<b>{{ po.revision }}</b></div>
      </template>
    </div>
    <template v-if="!receiving">
      <p>发起人 {{ po.initiator }} / {{ po.initiator_username }} · 审批号 {{ po.approval_id }} · 策略 {{ po.policy_version }}</p>
      <p>审批链 · {{ po.chain.map(n=>roles[n]).join(' → ') }} <b v-if="po.next_node"> · 等待{{ roles[po.next_node] }}</b></p>
      <p class="muted">所有采购单均需审批。发起人不能自审，审批人不能兼任本版其他节点。请使用独立授权账号。</p>
      <p v-if="po.quote">报价有效至 {{ po.quote.expires }} · 起订 {{ po.quote.moq }} · 每箱 {{ po.quote.carton }} · {{ po.quote.evidence }}</p>
      <fieldset :disabled="busy">
        <button class="primary" v-if="allowed.includes('submit')" @click="send('submit')">提交审批</button>
        <div class="s-card" v-if="allowed.includes('reject')">
          <p><label>审批意见<input v-model.trim="reason" placeholder="说明核对结果或驳回原因"></label></p>
          <div class="s-row">
            <button v-if="allowed.includes('approve')" class="primary" :disabled="!reason" @click="send('approve',{reason})">批准</button>
            <button :disabled="!reason" @click="send('reject',{reason})">驳回</button>
          </div>
        </div>
        <details v-if="allowed.includes('revise')" class="s-card">
          <summary>修改数量并重新审批</summary>
          <p class="s-note">修改将退回草稿，原审批失效。请重新提交。</p>
          <form @submit.prevent="send('revise',revision)">
            <div class="s-fields">
              <label>新数量<input type="number" min="1" v-model.number="revision.qty" required></label>
              <label>变更原因<input v-model.trim="revision.reason" required></label>
            </div>
            <button :disabled="!revision.reason || revision.qty===po.qty">确认修改</button>
          </form>
        </details>
        <div v-if="allowed.includes('execute')" class="s-row s-card">
          <label v-if="book.demo">演练结果<select v-model="scenario">
            <option value="normal">正常回执</option><option value="timeout">超时后查证</option>
            <option value="unknown">未知结果</option><option value="reject">模拟拒绝</option>
          </select></label>
          <button class="primary" @click="send('execute',{scenario})">{{ book.demo ? '执行模拟采购' : '登记本地采购' }}</button>
        </div>
        <p v-if="po.status==='checking'" class="s-note">回执未确认，只能按原键查证，结果仍未知时不得重发。</p>
        <button class="primary" v-if="allowed.includes('verify')" @click="send('verify')">按原键查证</button>
      </fieldset>
      <p v-if="po.receipt">模拟回执 · {{ po.receipt }}</p>
      <p v-if="po.status==='rejected'">驳回后原单终止。可复核计划，使用新键创建草稿。</p>
    </template>
    <template v-else>
      <p class="s-note">按货件分别登记收货、质检和入库凭据。预计到货不计可售，国内入库不增加 FBA 可售量。业务区不认定真实库存，不关闭异常。</p>
      <div v-if="po.shipments.length" class="s-scroll"><table>
        <thead><tr><th>货件 / 发运凭据</th><th>预计到货</th><th>发运</th><th>收货</th><th>质检</th><th>入库</th><th>登记时预警</th></tr></thead>
        <tbody><tr v-for="s in po.shipments" :key="s.shipment">
          <td>{{ s.shipment }} · {{ s.evidence }}</td><td>{{ s.eta }}</td><td>{{ s.qty }}</td>
          <td>{{ s.received }}</td><td>{{ s.inspected }}</td><td>{{ s.stocked }}</td><td>{{ s.alerts.join('、') || '—' }}</td>
        </tr></tbody>
      </table></div>
      <p v-else class="muted">{{ po.status==='confirmed' ? '暂无发运记录。' : '采购登记完成后才能关联货件。' }}</p>
      <fieldset v-if="progress.length" :disabled="busy">
        <div class="s-row"><button v-for="a in progress" :key="a" :class="{primary:step===a}" @click="open(a)">{{ labels[a] }}</button></div>
        <form v-if="step" class="s-card" @submit.prevent="send(step,receiptData(step,po,form))">
          <div class="panel-header"><b>登记{{ labels[step] }} · {{ depots[po.warehouse] }}</b>
            <button type="button" v-if="book.demo && po.qty===100 && book.sample?.[step]" @click="sample">载入演练凭据</button>
          </div>
          <div class="s-fields">
            <template v-if="step!=='close'">
              <label v-if="step==='ship'">新货件号<input v-model.trim="form.shipment" required></label>
              <label v-else>关联货件<select v-model="form.shipment" required>
                <option disabled value="">请选择</option>
                <option v-for="s in po.shipments" :key="s.shipment">{{ s.shipment }}</option>
              </select></label>
              <label v-if="step==='ship'">预计到货日<input type="date" v-model="form.eta" required></label>
              <label v-if="step!=='exception'">本次数量 {{ remaining!=null ? '· 可登记 '+remaining : '' }}
                <input type="number" min="1" :max="remaining" v-model.number="form.qty" required>
              </label>
              <label>独立凭据<input v-model.trim="form.evidence" required></label>
            </template>
            <label v-if="step==='close' || step==='exception'">核对说明<input v-model.trim="form.reason" required></label>
          </div>
          <p v-if="step==='close'"><label class="s-row"><input type="checkbox" v-model="form.confirm" required>已逐批核对全部数量和凭据，确认关闭演练单</label></p>
          <button class="primary" :disabled="step==='close' ? !form.confirm || !form.reason : !form.shipment || !form.evidence">
            确认{{ labels[step] }}
          </button>
        </form>
      </fieldset>
    </template>
  </section>
  <section class="surface">
    <h2>采购与到货台账</h2>
    <div class="s-scroll"><table>
      <thead><tr><th>版次 / 节点</th><th>动作 / 结果</th><th>操作者 / 身份</th><th>时间</th><th>数量</th><th>货件 / 凭据</th><th>说明</th></tr></thead>
      <tbody><tr v-for="(e,i) in [...po.events].reverse()" :key="i">
        <td>{{ e.revision }} {{ roles[e.node] }}</td><td>{{ labels[e.action] || e.action }} · {{ purchaseStates[e.outcome] || e.outcome }}</td>
        <td>{{ e.actor }} / {{ e.username }}</td><td>{{ e.time }}</td><td>{{ e.qty }}</td>
        <td>{{ e.shipment }} {{ e.evidence }} {{ e.receipt }}</td><td>{{ e.reason }} {{ e.alerts?.join('、') }}</td>
      </tr></tbody>
    </table></div>
  </section>
</template>
