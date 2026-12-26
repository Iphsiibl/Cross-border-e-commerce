<script setup>
import { reactive, computed } from 'vue'
import MarketInput from './MarketInput.vue'
import { decode } from '../market'
import { scenarios } from '../marketResearch'
const props = defineProps({ book:Object, report:Object, busy:Boolean })
const emit = defineEmits(['act'])
const decision = reactive({ decision:'', reason:'' })
const launch = reactive({ sku:'',date:'',source:'' })
const actual = reactive({ observed:'',sales:null,price:'',currency:'USD',source:'',notes:'' })
const conflicts = computed(() => (props.book.state.conflicts || []).filter(c =>
  c.refs.some(id=>props.report.refs.includes(id))))
const blocked = computed(() => props.report.pending || conflicts.value.some(c =>
  c.status==='pending' || c.id>props.report.conflict_id))
function decodeActual(text) {
  return decode({ ...actual, sales:0, currency:v=>v==='USD' }, text)
}
function fill(form, sample) {
  for (const key of Object.keys(form)) form[key]=sample[key]
}
function save(action,form) {
  if (!props.busy) emit('act',action,{ ...form,report_id:props.report.id })
}
</script>

<template>
  <section class="surface">
    <h2>#{{ report.id }} · {{ report.keyword }} · {{ scenarios[report.scenario] }}</h2>
    <p class="muted">{{ report.product }} / {{ report.variant }} / {{ report.spec }} · {{ report.as_of }} · {{ report.site }} ·
      {{ report.rating || '未评级' }} · {{ report.reason || '缺评级依据' }} · 重点 {{ report.focus || '综合' }}</p>
    <div class="m-stats">
      <div>综合分<b>{{ report.score ?? '不评分' }}</b></div><div>等级<b>{{ report.grade || '—' }}</b></div>
      <div>假设售价 · USD<b>{{ report.price ?? '—' }}</b></div>
      <div>假设成本 · USD<b>{{ report.cost ?? '—' }}</b></div>
      <div>测算利润率<b>{{ report.profit_margin==null ? '—' : report.profit_margin+'%' }}</b></div>
    </div>
    <div v-if="report.missing.length" class="m-note">
      <div v-for="(reason,i) in report.missing" :key="i">{{ reason }}</div>
    </div>
    <p>独立价格证据 {{ report.evidence_count }} 份 · 引用记录 {{ report.refs.join('、') || '无' }} ·
      {{ report.pending ? '来源待核' : '按生成时证据保留' }} · {{ report.actor }} · {{ report.time }}</p>
    <h3>九阶段执行记录</h3>
    <div class="m-scroll"><table>
      <thead><tr><th>阶段</th><th>状态</th><th>数据日期</th><th>依据与停止原因</th></tr></thead>
      <tbody><tr v-for="(s,i) in report.stages" :key="s.key">
        <td>{{ i+1 }} · {{ s.label }}</td><td>{{ s.status }}</td><td>{{ s.observed || '—' }}</td>
        <td>{{ s.reason }} {{ s.notes?.join('、') }}</td>
      </tr></tbody>
    </table></div>
    <h3>五维依据 · {{ report.score_version }}</h3>
    <div v-if="Object.keys(report.dimensions).length" class="m-scroll"><table>
      <thead><tr><th>维度</th><th>原值</th><th>分值</th><th>权重</th><th>加权分</th><th>缺项</th></tr></thead>
      <tbody><tr v-for="d in report.dimensions" :key="d.label">
        <td>{{ d.label }}</td><td>{{ d.raw_value ?? '—' }}</td><td>{{ d.score ?? '—' }}</td><td>{{ d.weight }}</td>
        <td>{{ d.weighted_score ?? '—' }}</td><td>{{ d.missing_reason || '—' }}</td>
      </tr></tbody>
    </table></div>
    <p v-else>调研已提前终止，未进入评分阶段。</p>
    <details><summary>完整调研报告与风险说明</summary><pre>{{ report.report }}</pre></details>
    <details v-if="report.dataset"><summary>查看本次原始调研资料</summary><pre>{{ JSON.stringify(report.dataset,null,2) }}</pre></details>
  </section>
  <section class="surface">
    <h2>人工评审与上市跟踪</h2>
    <p class="muted">结论记录在当前报告中，不触发采购或投放。</p>
    <form v-if="!report.decision" @submit.prevent="save('decide',decision)">
      <p v-if="blocked" class="m-note">证据待核或已变更，请先复核并生成新报告后再采纳。</p>
      <div class="m-grid">
        <label>评审结论<select v-model="decision.decision" required>
          <option value="" disabled>请选择</option><option :disabled="blocked">采纳</option><option>搁置</option><option>补证</option>
        </select></label>
        <label>评审理由<input v-model.trim="decision.reason" required></label>
      </div>
      <button class="primary" :disabled="busy || !decision.reason || !decision.decision">保存人工结论</button>
    </form>
    <p v-else>{{ report.decision.decision }} · {{ report.decision.reason }} · {{ report.decision.actor }} · {{ report.decision.time }}</p>
    <form v-if="report.decision?.decision==='采纳' && !report.launch" @submit.prevent="save('launch',launch)">
      <MarketInput :book="book" :busy="busy" :samples="{launch:'载入上市样例'}" @load="fill(launch,$event)">
        <div class="m-grid">
          <label>上市 SKU<input v-model.trim="launch.sku" required></label>
          <label>上市日<input type="date" :min="report.as_of" v-model="launch.date" required></label>
          <label>上市依据<input v-model.trim="launch.source" required></label>
        </div>
        <button class="primary">登记上市</button>
      </MarketInput>
    </form>
    <p v-if="report.launch">上市 SKU {{ report.launch.sku }} · {{ report.launch.date }} · {{ report.launch.source }} · {{ report.launch.actor }}</p>
    <form v-if="report.launch && !report.retrospect" @submit.prevent="save('retrospect',actual)">
      <MarketInput :book="book" :busy="busy" :samples="{retrospect:'载入复盘样例'}" @load="fill(actual,$event)"
                   :parse="text=>decodeActual(text)" :template-data="actual">
        <div class="m-grid">
          <label>实绩日<input type="date" :min="report.launch.date" v-model="actual.observed" required></label>
          <label>销量<input type="number" min="0" v-model.number="actual.sales" required></label>
          <label>实际售价 USD<input v-model.trim="actual.price" required></label>
          <label>实绩来源<input v-model.trim="actual.source" required></label>
          <label>复盘说明<input v-model.trim="actual.notes" required></label>
        </div>
        <button class="primary">保存上市复盘</button>
      </MarketInput>
    </form>
    <template v-if="report.retrospect">
      <h3>上市后实绩 · {{ report.retrospect.observed }}</h3>
      <p>销量 {{ report.retrospect.sales }} · 实际售价 {{ report.retrospect.price }} USD · 与假设价之差 {{ report.retrospect.price_difference ?? '不可比' }}</p>
      <p>{{ report.retrospect.notes }} · {{ report.retrospect.source }} · {{ report.retrospect.actor }}</p>
    </template>
  </section>
</template>
