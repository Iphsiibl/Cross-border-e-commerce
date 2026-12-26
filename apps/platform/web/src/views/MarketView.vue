<script setup>
import { computed, nextTick, ref, watch } from 'vue'
import { can } from '../market'
import { eligibleChoices, methods, scenarios } from '../marketResearch'
import MarketProject from './MarketProject.vue'
import MarketSources from './MarketSources.vue'
import MarketReport from './MarketReport.vue'

const props = defineProps({ book:{type:Object,required:true}, busy:Boolean, quality:Boolean })
const emit = defineEmits(['act'])
const tabs = ['新建调研','报告与复盘','来源与回放']
const tab = ref(0)
const selected = ref(null)
const panel = ref(null)
const decisions = ref({})
const state = computed(()=>props.book.state)
const reports = computed(()=>state.value.reports || [])
const records = computed(()=>state.value.records || [])
const conflicts = computed(()=>state.value.conflicts || [])
const pending = computed(()=>conflicts.value.filter(c=>c.status==='pending').length)
const sites = computed(()=>Array.from(new Map((state.value.permits || []).map(p=>[p.site,p])).values())
  .filter(p=>p.terms && p.robots && p.enabled))
const scope = computed(()=>JSON.stringify([props.book.shop,props.book.actor,props.book.username,props.book.demo,props.book.roles]))
const report = computed(()=>reports.value.find(r=>r.id===selected.value))
watch(scope,()=>{
  tab.value=reports.value.length ? 1 : 0
  selected.value=reports.value.at(-1)?.id
},{immediate:true})
watch([scope,()=>props.book.revision],()=>{
  decisions.value=Object.fromEntries(conflicts.value.map(c=>[c.id,{record_id:null,reason:''}]))
  if (tab.value===0 && reports.value.length && props.book.events.some(e=>
    e.revision===props.book.revision && e.action==='run' && e.actor===props.book.actor)) {
    tab.value=1
    selected.value=reports.value.at(-1).id
  }
},{immediate:true})
watch(()=>props.quality, async value=>{
  if (!value) return
  await nextTick()
  panel.value?.scrollIntoView({ block:'start' })
},{immediate:true})
function send(action,data) {
  if (!props.busy && can(props.book,'operator')) emit('act',action,JSON.parse(JSON.stringify(data)))
}
</script>

<template>
  <div v-if="can(book,'operator')" class="market workspace" :aria-busy="busy">
    <section class="surface">
      <nav aria-label="选品流程">
        <button v-for="(label,i) in tabs" :key="i" :aria-current="tab===i ? 'page' : undefined"
                :disabled="busy" @click="tab=i">{{ label }}</button>
        <button @click="panel.open=true;panel.scrollIntoView({block:'start'})">证据复核 · {{ pending }} 待核</button>
      </nav>
      <div class="m-line" v-if="reports.length">
        <label>调研历史<select v-model="selected" :disabled="busy" @change="tab=1">
          <option v-for="r in [...reports].reverse()" :key="r.id" :value="r.id">
            #{{ r.id }} · {{ r.keyword }} · {{ r.as_of }} · {{ scenarios[r.scenario] }} · {{ r.score ?? '无综合分' }}
          </option>
        </select></label>
        <button :disabled="busy" @click="tab=1">查看此版</button>
      </div>
      <p class="muted">{{ book.shop }} · 美国站 · {{ book.demo ? '合成演练' : '授权静态资料' }} · 规则评审，未联网采集</p>
    </section>
    <div :key="scope+book.revision" class="workspace">
      <MarketProject v-if="tab===0" :book="book" :busy="busy" :sites="sites" @act="send" />
      <MarketSources v-else-if="tab===2" :book="book" :busy="busy" :sites="sites" @act="send" />
      <MarketReport v-else-if="report" :key="report.id" :book="book" :busy="busy" :report="report" @act="send" />
      <p v-else class="surface empty">暂无报告，请先新建调研。</p>
    </div>
    <details id="market-quality" ref="panel" class="surface" :open="quality || pending>0">
      <summary>证据与价格冲突复核 · {{ pending }} 待核</summary>
      <p class="muted">按商品、变体、规格、市场、币种与观察日核对。转载沿用原始出处，每个独立出处只算一份。复核后请生成新报告，既有报告不回写。</p>
      <div v-if="records.length" class="m-scroll"><table>
        <thead><tr><th>编号 / 许可</th><th>商品 / 变体 / 规格</th><th>价格</th><th>关键词 / 观察日</th><th>出处 / 方式</th><th>评级与依据</th><th>链接 / 解析版本 / 采集时间</th></tr></thead>
        <tbody><tr v-for="r in [...records].reverse()" :key="r.id">
          <td>#{{ r.id }} / #{{ r.permit_id }}</td><td>{{ r.product }} · {{ r.variant }} · {{ r.spec }}</td>
          <td>{{ r.price }} {{ r.currency }}</td><td>{{ r.keyword }} · {{ r.observed }}</td>
          <td>{{ r.origin }} · {{ methods[r.method] }}</td><td>{{ r.rating }} {{ r.reason }} {{ r.pending ? '待核' : '' }}</td>
          <td>{{ r.url }} · {{ r.parser }} · {{ r.time }}</td>
        </tr></tbody>
      </table></div>
      <p v-else>暂无价格记录，可先登记许可并录入证据。</p>
      <section v-for="c in [...conflicts].reverse()" :key="c.id" class="m-rule">
        <h3>冲突 #{{ c.id }} · 记录 {{ c.refs.join('、') }}</h3>
        <form v-if="c.status==='pending' && decisions[c.id]" @submit.prevent="send('resolve',{conflict_id:c.id,...decisions[c.id]})">
          <div class="m-grid">
            <label>采信原值<select v-model="decisions[c.id].record_id" required>
              <option :value="null" disabled>请选择有评级依据的原始记录</option>
              <option v-for="r in eligibleChoices(records,c)" :key="r.id" :value="r.id">
                #{{ r.id }} · {{ r.origin }} · {{ r.price }} {{ r.currency }}
              </option>
            </select></label>
            <label>复核理由<input v-model.trim="decisions[c.id].reason" required></label>
          </div>
          <button class="primary" :disabled="busy || !decisions[c.id].record_id || !decisions[c.id].reason">确认采信原值</button>
        </form>
        <p v-else>采信 #{{ c.record_id }} · {{ c.reason }} · {{ c.actor }} · {{ c.time }}</p>
      </section>
    </details>
  </div>
  <p v-else class="surface">当前身份没有运营权限。</p>
</template>

<style>
.market { margin:14px 0; font-size:14px; line-height:1.6; overflow-wrap:anywhere; }
.market .workspace { min-width:0; }
.market nav,.market .m-line { display:flex; gap:10px; flex-wrap:wrap; align-items:center; margin:10px 0; }
.market nav { border-bottom:1px solid var(--rule); gap:4px; margin:0; }
.market nav button { color:var(--muted); border:0; border-bottom:3px solid transparent; border-radius:0; }
.market nav [aria-current] { color:var(--el-color-primary); border-color:currentColor; font-weight:bold; }
.market h3,.market p { margin:10px 0; }
.market h3 { font-size:15px; }
.market fieldset { min-width:0; border:0; margin:0; padding:0; }
.market label { display:grid; gap:4px; font-size:13px; color:var(--muted); min-width:0; max-width:100%; }
.market .m-line label { display:flex; gap:4px; align-items:center; flex-wrap:wrap; }
.market :is(input,select,textarea,button) {
  min-width:0; max-width:100%; font:inherit; color:var(--ink); background:white; box-sizing:border-box;
  padding:7px 9px; border-radius:6px; border:1px solid #b9cbd0;
}
.market input[type=checkbox] { accent-color:var(--el-color-primary); }
.market button,.market summary { color:var(--el-color-primary); cursor:pointer; }
.market button:not(:disabled):hover { background:#eaf5f3; }
.market .primary { background:var(--el-color-primary); color:white; border-color:transparent; }
.market .primary:not(:disabled):hover { background:#07554f; }
.market :disabled { cursor:not-allowed; opacity:.65; }
.market .m-grid,.market .m-stats { display:grid; grid-template-columns:repeat(auto-fit,minmax(min(155px,100%),1fr)); gap:12px; margin:12px 0; }
.market .m-stats { background:#eef7f6; color:#155853; border-radius:8px; padding:14px; font-size:13px; }
.market .m-stats b { display:block; font-size:19px; }
.market .m-note { background:#fff6e4; color:#82480b; padding:10px 14px; border-radius:8px; }
.market .m-rule { border-top:1px solid var(--rule); margin:12px 0; padding-top:10px; }
.market .m-scroll { overflow:auto; margin:10px 0; }
.market table { border-collapse:collapse; width:100%; font-size:13px; font-variant-numeric:tabular-nums; }
.market td,.market th { text-align:left; padding:10px; border-bottom:1px solid var(--rule); min-width:4em; }
.market th { color:var(--muted); background:#f6f9fa; white-space:nowrap; }
.market summary { font-weight:600; }
.market pre { white-space:pre-wrap; background:#f6f9fa; padding:10px; font-size:12px; }
</style>
