<script setup>
import { computed, ref, watch } from 'vue'
import { can } from '../market'
import { mayDecide, mayRecord, stages } from '../campaign'
import CampaignInput from './CampaignInput.vue'
import CampaignMetrics from './CampaignMetrics.vue'
import CampaignProposal from './CampaignProposal.vue'
import CampaignReview from './CampaignReview.vue'

const props = defineProps({ book:Object, busy:Boolean })
const emit = defineEmits(['act'])
const operator = computed(() => can(props.book,'operator'))
const reports = computed(() => props.book.state.reports || [])
const proposals = computed(() => props.book.state.proposals || [])
const scope = computed(() => JSON.stringify([props.book.shop,props.book.actor,props.book.username,
  props.book.demo,props.book.roles]))
const tab = ref('')
const reportId = ref(null)
const groupId = ref(null)
const proposalId = ref(null)
const report = computed(() => reports.value.find(r => r.id===reportId.value))
const group = computed(() => report.value?.groups.find(g => g.id===groupId.value))
const proposal = computed(() => proposals.value.find(p => p.id===proposalId.value))

function selectReport(id) {
  reportId.value=id
  groupId.value=report.value?.groups[0]?.id
}
function openReport(item) {
  reportId.value=item.report_id
  groupId.value=item.group_id
  tab.value='metrics'
}
function send(action,data) {
  if (!props.busy) emit('act',action,data)
}

watch(scope, () => {
  selectReport(reports.value.at(-1)?.id)
  proposalId.value=proposals.value.at(-1)?.id
  tab.value=!operator.value && proposals.value.length ? 'review' : report.value ? 'metrics' : operator.value ? 'input' : 'metrics'
}, {immediate:true})
watch(() => props.book.revision, revision => {
  const e = props.book.events.find(row => row.revision===revision)
  if (!e || e.actor!==props.book.actor || e.username!==props.book.username) return
  if (e.action==='report') {
    selectReport(reports.value.at(-1)?.id)
    tab.value='metrics'
  }
  if (e.action==='propose') {
    proposalId.value=proposals.value.at(-1)?.id
    tab.value='review'
  }
})
</script>

<template>
  <div class="campaign workspace" :aria-busy="busy">
    <section class="surface">
      <nav class="m-line" aria-label="广告经营">
        <button v-if="operator" :aria-current="tab==='input' ? 'page' : undefined" :disabled="busy" @click="tab='input'">导入报表</button>
        <button :aria-current="tab==='metrics' ? 'page' : undefined" :disabled="busy" @click="tab='metrics'">指标分析 · {{ reports.length }}</button>
        <button :aria-current="tab==='review' ? 'page' : undefined" :disabled="busy" @click="tab='review'">建议与复盘 · {{ proposals.length }}</button>
      </nav>
      <span class="muted">{{ book.shop }} · {{ book.demo ? '合成演练' : '本地记录' }} · 仅供人工核对，不写入广告账户。</span>
    </section>
    <div class="workspace" :key="JSON.stringify([scope,book.revision])">
      <CampaignInput v-if="operator" v-show="tab==='input'" :book="book" :busy="busy" @save="send('report',$event)" />
      <template v-if="tab==='metrics'">
        <section v-if="report" class="surface">
          <div class="m-line">
            <label>广告报表<select :value="reportId" :disabled="busy" @change="selectReport(Number($event.target.value))">
              <option v-for="r in [...reports].reverse()" :key="r.id" :value="r.id">
                #{{ r.id }} · {{ r.source }} · {{ r.start }} 至 {{ r.end }}
              </option>
            </select></label>
            <label v-if="group">活动与口径<select v-model="groupId" :disabled="busy">
              <option v-for="g in report.groups" :key="g.id" :value="g.id">
                {{ g.campaign }} · {{ g.currency }} · {{ g.window }} 天窗
              </option>
            </select></label>
          </div>
          <p>截点 {{ report.cutoff }} · {{ report.site }} · {{ report.timezone }} · {{ report.username }} · {{ report.time }}</p>
          <CampaignMetrics :key="[report.id,groupId].join('-')" :report="report" :group="group" :links="book.links" />
        </section>
        <p v-else class="surface empty">暂无报表，需由运营先导入广告明细。</p>
        <CampaignProposal v-if="operator && group" :key="[report.id,group.id].join(':')" :book="book"
                          :report="report" :group="group" :busy="busy" @propose="send('propose',$event)" />
      </template>
      <template v-if="tab==='review'">
        <section v-if="proposal" class="surface">
          <label>选择建议<select v-model="proposalId" :disabled="busy">
            <option v-for="p in [...proposals].reverse()" :key="p.id" :value="p.id">
              #{{ p.id }} · {{ p.campaign }} · {{ p.start }} 至 {{ p.end }} ·
              {{ book.state.experiments?.some(e => e.proposal_id===p.id) ? '已复盘' : stages[p.status] }}
            </option>
          </select></label>
        </section>
        <p v-else class="surface empty">暂无建议，运营可选取已成熟的活动提交单变量建议。</p>
        <CampaignReview v-if="proposal" :key="proposal.id" :book="book" :busy="busy" :item="proposal"
                        :can-decide="mayDecide(book,proposal)" :can-record="mayRecord(book,proposal)"
                        @act="send" @open="openReport" @import="tab='input'" />
      </template>
    </div>
  </div>
</template>

<style>
.campaign { font-size:14px; line-height:1.6; overflow-wrap:anywhere; }
.campaign .m-line { display:flex; flex-wrap:wrap; gap:12px; align-items:center; margin:10px 0; }
.campaign nav.m-line { border-bottom:1px solid var(--rule); margin-top:0; gap:4px; }
.campaign nav button { border:none; border-bottom:3px solid transparent; border-radius:0; color:var(--muted); }
.campaign nav [aria-current] { color:var(--el-color-primary); border-color:currentColor; font-weight:bold; }
.campaign fieldset { border:none; padding:0; margin:0; min-width:0; }
.campaign h3 { font-size:16px; margin:12px 0; }
.campaign h3:first-child { margin-top:0; }
.campaign p { margin:8px 0; }
.campaign label { display:grid; gap:4px; color:var(--muted); font-size:13px; min-width:0; max-width:100%; }
.campaign input, .campaign select, .campaign textarea, .campaign button {
  font:inherit; color:var(--ink); background:white; min-width:0; max-width:100%; box-sizing:border-box;
  border:1px solid #b9cbd0; padding:7px 9px; border-radius:6px;
}
.campaign textarea { resize:vertical; margin-bottom:10px; }
.campaign summary, .campaign button { cursor:pointer; color:var(--el-color-primary); }
.campaign button:hover:not(:disabled), .campaign button[aria-pressed=true] { background:#eaf5f3; }
.campaign button.primary { background:var(--el-color-primary); color:white; border-color:transparent; }
.campaign button.primary:hover:not(:disabled) { background:#07554f; }
.campaign :disabled { opacity:.62; cursor:not-allowed; }
.campaign .c-grid { display:grid; grid-template-columns:repeat(auto-fit,minmax(min(154px,100%),1fr)); gap:12px; margin:12px 0; }
.campaign .c-row { border-top:1px solid var(--rule); padding:8px 0; }
.campaign .c-stats { font-size:13px; border-radius:8px; background:#eef7f6; color:#155853; padding:14px; }
.campaign .c-stats b { display:block; font-size:19px; }
.campaign .m-note { background:#fff6e4; color:#82480b; padding:10px 14px; border-radius:8px; }
.campaign .c-scroll { overflow:auto; margin:10px 0; }
.campaign table { border-collapse:collapse; width:100%; font-size:13px; }
.campaign th, .campaign td { padding:10px; text-align:left; border-bottom:1px solid var(--rule); min-width:5em; }
.campaign th { white-space:nowrap; color:var(--muted); background:#f6f9fa; }
.campaign .c-path { min-width:14em; }
.campaign summary { font-weight:600; }
.campaign pre { white-space:pre-wrap; background:#f6f9fa; font-size:12px; padding:10px; }
</style>
