<script setup>
import { computed, ref, watch } from 'vue'
import { hasRole, labels, planStates, purchaseStates } from '../supply'
import SupplyPlan from './SupplyPlan.vue'
import SupplyPurchase from './SupplyPurchase.vue'

const props = defineProps({ book:{ type:Object, required:true }, busy:Boolean })
const emit = defineEmits(['act'])
const tabs = ['库存补货', '报价复核', '采购审批', '货件到货']
const tab = ref(0)
const planId = ref(null)
const purchaseId = ref(null)
const plans = computed(() => props.book.state.plans || [])
const purchases = computed(() => props.book.state.purchases || [])
const selected = computed(() => tab.value < 2
  ? plans.value.find(p => p.id === planId.value)
  : purchases.value.find(p => p.id === purchaseId.value))
const scope = computed(() => JSON.stringify([props.book.shop, props.book.demo, props.book.username,
  props.book.actor, props.book.roles, props.book.warehouses]))

watch(scope, () => {
  tab.value = hasRole(props.book, 'planner') ? 0 : hasRole(props.book, 'buyer') ? 1 : 2
  planId.value = null
  purchaseId.value = null
}, { immediate:true })
watch([scope, plans, purchases], () => {
  for (const [items, id] of [[plans.value, planId], [purchases.value, purchaseId]]) {
    if (!items.some(item => item.id === id.value)) id.value = items.at(-1)?.id
  }
}, { immediate:true })
watch(() => props.book.revision, () => {
  const event = props.book.events.find(e => e.revision === props.book.revision)
  if (!event || event.actor !== props.book.actor || event.username !== props.book.username) return
  if (event.action === 'plan') {
    tab.value = 0
    planId.value = plans.value.at(-1)?.id
  }
  if (event.action === 'draft') {
    tab.value = 2
    purchaseId.value = purchases.value.at(-1)?.id
  }
})

function send(action, data) {
  if (!props.busy) emit('act', action, data)
}
</script>

<template>
  <div class="supply workspace" :aria-busy="busy">
    <section class="surface">
      <nav aria-label="供应链流程">
        <button v-for="(title,i) in tabs" :key="title" type="button"
                :aria-current="tab===i ? 'page' : undefined" :disabled="busy" @click="tab=i">{{ title }}</button>
      </nav>
      <div class="s-row">
        <label v-if="tab<2 && plans.length">补货计划
          <select v-model="planId" :disabled="busy">
            <option v-for="p in [...plans].reverse()" :key="p.id" :value="p.id">
              #{{ p.id }} · {{ p.sku }} · {{ p.as_of }} · {{ planStates[p.status] }}
            </option>
          </select>
        </label>
        <label v-if="tab>=2 && purchases.length">采购单
          <select v-model="purchaseId" :disabled="busy">
            <option v-for="p in [...purchases].reverse()" :key="p.id" :value="p.id">
              #{{ p.id }} · {{ p.sku }} · {{ p.supplier }} · {{ purchaseStates[p.status] }}
            </option>
          </select>
        </label>
        <span class="muted">{{ book.shop }} · {{ book.demo ? '合成演练，回执仅供模拟' : '仅本地台账' }} · 不写入 ERP、不付款、不联系供应商</span>
      </div>
    </section>
    <div :key="JSON.stringify([scope, book.revision, tab, selected?.id])" class="workspace">
      <SupplyPlan v-if="tab<2" :book="book" :busy="busy" :plan="selected" :pricing="tab===1"
                  @act="send" @open="planId=$event" @next="tab=1" />
      <SupplyPurchase v-else-if="selected" :book="book" :busy="busy" :po="selected"
                      :receiving="tab===3" @act="send" @next="tab=3" />
      <div v-else class="surface empty">还没有采购单。请先完成供应商确认与计划复核，再创建草稿。</div>
    </div>
    <details class="surface">
      <summary>操作历史 · {{ book.events.length }} 条</summary>
      <div class="s-scroll"><table>
        <thead><tr><th>版本</th><th>操作</th><th>操作者</th><th>当前身份</th><th>时间</th></tr></thead>
        <tbody><tr v-for="e in [...book.events].reverse()" :key="e.revision">
          <td>{{ e.revision }}</td><td>{{ labels[e.action] || e.action }}</td><td>{{ e.actor }}</td>
          <td>{{ e.username }}</td><td>{{ e.time }}</td>
        </tr></tbody>
      </table></div>
    </details>
  </div>
</template>

<style>
.supply { font-size:14px; line-height:1.6; overflow-wrap:anywhere; }
.supply nav, .supply .s-row { display:flex; gap:12px; align-items:center; flex-wrap:wrap; }
.supply nav { border-bottom:1px solid var(--rule); gap:4px; margin-bottom:14px; }
.supply nav button { padding:8px 14px; color:var(--muted); border:0; border-bottom:3px solid transparent; border-radius:0; }
.supply nav [aria-current] { color:var(--el-color-primary); border-color:currentColor; font-weight:bold; }
.supply h3, .supply p { margin:10px 0; }
.supply h3 { font-size:15px; }
.supply fieldset { border:none; min-width:0; margin:0; padding:0; }
.supply label { display:grid; gap:4px; font-size:13px; color:var(--muted); min-width:0; max-width:100%; }
.supply input, .supply select, .supply button {
  min-width:0; max-width:100%; font:inherit; color:var(--ink); background:white; box-sizing:border-box;
  padding:7px 9px; border-radius:6px; border:1px solid #b9cbd0;
}
.supply input[type=checkbox] { accent-color:var(--el-color-primary); }
.supply button, .supply summary { color:var(--el-color-primary); cursor:pointer; }
.supply button:not(:disabled):hover { background:#eaf5f3; }
.supply .primary { background:var(--el-color-primary); color:white; border-color:transparent; }
.supply .primary:not(:disabled):hover { background:#07554f; }
.supply :disabled { cursor:not-allowed; opacity:.62; }
.supply .s-fields, .supply .s-stats { display:grid; grid-template-columns:repeat(auto-fit,minmax(min(155px,100%),1fr)); gap:12px; margin:12px 0; }
.supply .s-stats { background:#eef7f6; color:#155853; border-radius:8px; padding:14px; font-size:13px; }
.supply .s-stats b { display:block; font-size:19px; }
.supply .s-note { background:#fff6e4; color:#82480b; padding:10px 14px; border-radius:8px; }
.supply .s-card { border-top:1px solid var(--rule); margin:12px 0; padding-top:10px; }
.supply .s-scroll { overflow:auto; margin:10px 0; }
.supply table { border-collapse:collapse; width:100%; font-size:13px; font-variant-numeric:tabular-nums; }
.supply td, .supply th { text-align:left; padding:10px; border-bottom:1px solid var(--rule); min-width:4em; }
.supply th { color:var(--muted); background:#f6f9fa; white-space:nowrap; }
.supply td input { width:100%; min-width:74px; }
.supply summary { font-weight:600; }
.supply pre { white-space:pre-wrap; background:#f6f9fa; padding:10px; font-size:12px; }
</style>
