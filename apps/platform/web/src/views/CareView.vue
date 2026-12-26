<script setup>
import { computed, ref, watch } from 'vue'
import { deliveries, pages, permitted, receivedTicket, status, tabsFor } from '../care'
import CareCustomer from './CareCustomer.vue'
import CareKnowledge from './CareKnowledge.vue'
import CareControls from './CareControls.vue'
import CareReturns from './CareReturns.vue'
import CareTicket from './CareTicket.vue'

const props = defineProps({ book:{type:Object, required:true}, busy:Boolean })
const emit = defineEmits(['act'])
const tab = ref('')
const selected = ref(null)
const repeated = ref(false)
const tabs = computed(()=>tabsFor(props.book))
const scope = computed(()=>JSON.stringify([props.book.shop,props.book.demo,props.book.actor,props.book.username,props.book.roles]))
const tickets = computed(()=>props.book.state.tickets || [])
const urgent = computed(()=>tickets.value.filter(t=>t.urgent && !t.reviewed))
const queue = computed(()=>tickets.value.filter(t=>tab.value!=='safety' || t.urgent).slice().reverse())
const active = computed(()=>queue.value.find(t=>t.id===selected.value))
const messages = computed(()=>new Map((props.book.state.messages || []).map(m=>[m.ticket_id,m])))

function visit(page) {
  repeated.value=false
  tab.value=page
  if (page==='safety' && urgent.value.length) selected.value=urgent.value.at(-1).id
  else if (!active.value) selected.value=queue.value[0]?.id
}
watch(scope,()=>{
  selected.value=null
  visit(tabs.value[0])
},{immediate:true})
watch([()=>props.book.revision,scope,()=>tickets.value.map(t=>t.id)],([revision,current],[previous,prior,ids])=>{
  if (current!==prior || revision===previous) return
  const event = props.book.events.find(e=>e.revision===props.book.revision)
  if (event?.action==='receive' && event.username===props.book.username && tab.value==='customer') {
    const id=receivedTicket(ids,tickets.value)
    if (id===null) {
      repeated.value=true
      return
    }
    selected.value=id
    visit('tickets')
  } else if (!active.value) selected.value=queue.value[0]?.id
})
function send(action,data) {
  if (!props.busy && permitted(props.book,action)) emit('act',action,JSON.parse(JSON.stringify(data)))
}
</script>

<template>
  <div v-if="tabs.length" class="care workspace" :aria-busy="busy">
    <section class="surface">
      <div class="panel-header">
        <strong>{{ book.shop }} · 合成客服演练</strong>
        <span v-if="book.state.switches?.emergency" class="c-note">紧急停用中</span>
        <span v-else-if="book.state.switches && (!book.state.switches.global || !book.state.switches.shop)" class="c-note">自动回复已停用</span>
        <span v-if="urgent.length" class="c-note">紧急待复核 {{ urgent.length }} 项</span>
      </div>
      <nav aria-label="客服工作区">
        <button v-for="page in tabs" :key="page" :aria-current="tab===page ? 'page' : undefined"
                :disabled="busy" @click="visit(page)">{{ pages[page] }}</button>
      </nav>
      <p class="muted">仅使用合成工单和模拟回执。不会联系顾客、执行退款、变更库存或停售。请勿输入真实客户资料。</p>
      <p v-if="repeated" class="c-note" role="status">未新增工单，请到工单队列核对原来信与回执。</p>
      <label v-if="['tickets','returns','safety'].includes(tab) && queue.length">选择工单
        <select v-model="selected" :disabled="busy">
          <option v-for="t in queue" :key="t.id" :value="t.id">
            #{{ t.id }} · {{ t.order }} / {{ t.sku }} · {{ t.urgent ? '紧急' : '普通' }} · {{ status[t.status] }} ·
            {{ deliveries[messages.get(t.id)?.status] }} · {{ t.owner }}
          </option>
        </select>
      </label>
    </section>
    <div class="workspace" :key="JSON.stringify([scope,book.revision,tab,selected])">
      <CareCustomer v-if="tab==='customer'" :book="book" :busy="busy" @act="send" />
      <CareKnowledge v-else-if="tab==='knowledge'" :book="book" :busy="busy" @act="send" />
      <CareControls v-else-if="tab==='controls'" :book="book" :busy="busy" @act="send" />
      <CareReturns v-else-if="tab==='returns'" :book="book" :busy="busy" :ticket="active" @act="send" />
      <CareTicket v-else-if="active && messages.get(active.id)" :book="book" :busy="busy"
                  :ticket="active" :message="messages.get(active.id)" :safety="tab==='safety'" @act="send" />
      <div v-else class="surface empty">{{ tab==='safety' ? '暂无安全事项。' : '暂无工单，请先在模拟客户窗口发起来信。' }}</div>
    </div>
  </div>
  <p v-else class="surface">仅已授权的演示岗位可使用合成客服演练。</p>
</template>

<style>
.care { margin:14px 0; font-size:14px; line-height:1.65; overflow-wrap:anywhere; }
.care .workspace { min-width:0; }
.care nav,.care .c-line,.care .m-line { display:flex; gap:10px; flex-wrap:wrap; align-items:center; margin:12px 0; }
.care nav { border-bottom:1px solid var(--rule); gap:4px; }
.care nav button { color:var(--muted); border:0; border-bottom:3px solid transparent; border-radius:0; }
.care nav [aria-current] { color:var(--el-color-primary); border-color:currentColor; font-weight:bold; }
.care h3,.care p { margin:10px 0; }
.care h3 { font-size:15px; }
.care fieldset { min-width:0; border:0; margin:0; padding:0; }
.care label { display:grid; gap:4px; font-size:13px; color:var(--muted); min-width:0; max-width:100%; }
.care .c-line label { display:flex; gap:4px; align-items:center; flex-wrap:wrap; }
.care :is(input,select,textarea,button) {
  min-width:0; max-width:100%; font:inherit; color:var(--ink); background:white; box-sizing:border-box;
  padding:7px 9px; border-radius:6px; border:1px solid #b9cbd0;
}
.care input[type=checkbox] { accent-color:var(--el-color-primary); }
.care button,.care summary { color:var(--el-color-primary); cursor:pointer; }
.care button:not(:disabled):hover { background:#eaf5f3; }
.care .primary { background:var(--el-color-primary); color:white; border-color:transparent; }
.care .primary:not(:disabled):hover { background:#07554f; }
.care :disabled { cursor:not-allowed; opacity:.65; }
.care .c-grid,.care .c-stats { display:grid; grid-template-columns:repeat(auto-fit,minmax(min(165px,100%),1fr)); gap:12px; margin:12px 0; }
.care .c-stats { background:#eef7f6; color:#155853; border-radius:8px; padding:14px; font-size:13px; }
.care .c-stats b { display:block; font-size:18px; }
.care .c-note,.care .m-note { background:#fff2e4; color:#893509; padding:8px 12px; border-radius:8px; }
.care .c-rule { border-top:1px solid var(--rule); margin:12px 0; padding-top:10px; }
.care .c-scroll { overflow:auto; margin:10px 0; }
.care table { border-collapse:collapse; width:100%; font-size:13px; font-variant-numeric:tabular-nums; }
.care td,.care th { text-align:left; padding:10px; border-bottom:1px solid var(--rule); min-width:4em; }
.care th { color:var(--muted); background:#f6f9fa; white-space:nowrap; }
.care summary { font-weight:600; }
.care pre { white-space:pre-wrap; background:#f6f9fa; padding:10px; font-size:13px; }
</style>
