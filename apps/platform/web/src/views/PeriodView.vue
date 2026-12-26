<script setup>
import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { api } from '../api'
import { access } from '../imports'
import { canRun, periodActions, periodState } from '../period'
import QualityIssues from './QualityIssues.vue'
import PeriodProfit from './PeriodProfit.vue'
import PeriodSettlement from './PeriodSettlement.vue'
import PeriodSources from './PeriodSources.vue'
import PeriodReview from './PeriodReview.vue'

const props = defineProps({ shop: String, identity: Object })
defineEmits(['close'])
const period = ref(props.identity.workspace.kind === 'demo' ? '2026-11' : '')
const writer = access(props.identity) === 'write'
const state = reactive(periodState())
const actions = periodActions(state, api, props.identity, props.shop)
const overview = computed(() => state.overview)
const snapshot = computed(() => state.snapshot)
const versionTime = computed(() => overview.value?.versions.find(item => item.version === state.version)?.time)
const tabs = ['订单利润', '结算明细', '原文件行', '复核与锁定', '退款与分摊', '历史与导出']
const tab = ref(tabs[0])
const busy = computed(() => !!state.pending)
const batches = computed(() => new Set(snapshot.value.rows.map(row => row.batch_id)).size)
watch(period, actions.clear, { flush: 'sync' })
watch(snapshot, () => { tab.value = tabs[0] })
function denied(message) {
  actions.clear()
  state.error = message
}
onMounted(() => { if (period.value) actions.load(period.value) })
onBeforeUnmount(actions.clear)
</script>

<template>
  <section class="workspace period" :aria-busy="busy">
    <div class="panel-header">
      <h2>账期工作台 · {{ shop }}</h2>
      <div class="tools">
        <label>账期 <input type="month" v-model="period" :disabled="busy"></label>
        <el-button :disabled="busy || !period" :loading="state.pending === 'load'"
          @click="actions.load(period)">刷新范围</el-button>
        <el-button @click="$emit('close')">返回工作台</el-button>
      </div>
    </div>
    <el-alert v-if="state.error" type="error" :closable="false" :title="state.error" show-icon />
    <div v-if="!overview && !busy && !state.error" class="surface empty">选择账期后点击「刷新范围」查看版本与快照。</div>
    <section v-if="overview" class="surface">
      <div class="panel-header">
        <h2>{{ overview.period }} · {{ overview.site }} · {{ overview.currency }}</h2>
        <span class="muted">店铺时区 {{ overview.timezone }}</span>
      </div>
      <template v-if="writer && overview.versions.length">
        <div class="fields">
          <label>数据集版本
            <select :disabled="busy" :value="state.version" @change="actions.select(Number($event.target.value),state.cutoff)">
              <option v-for="v in overview.versions" :key="v.version" :value="v.version">V{{ v.version }}</option>
            </select>
          </label>
          <label>观察截点（含时区）
            <input type="text" :value="state.cutoff" :disabled="busy" @input="actions.select(state.version,$event.target.value)">
          </label>
          <el-button :disabled="busy" @click="actions.select(state.version,overview.cutoff)">使用服务端截点</el-button>
          <el-button type="primary" :loading="state.pending === 'run'" :disabled="!canRun(state, identity)"
            @click="actions.run">运行快照</el-button>
        </div>
        <p class="muted">版本落库 {{ versionTime }} · 服务端截点 {{ overview.cutoff }}</p>
        <p v-if="!busy && !canRun(state, identity)" class="warning">请填写含时区的 ISO 时间，范围从版本落库时刻到本次刷新时刻。</p>
      </template>
      <p v-else-if="writer" class="muted">暂无可运行的数据版本，请先导入账期明细。</p>
      <p v-else class="muted">查看者可回查当前店铺的历史快照。</p>
      <label v-if="overview.snapshots.length">历史快照
        <select aria-label="历史快照" :disabled="busy" :value="snapshot?.id || ''"
          @change="actions.open(Number($event.target.value))">
          <option value="" disabled>选择已保存的快照</option>
          <option v-for="item in overview.snapshots" :key="item.id" :value="item.id">
            快照 #{{ item.id }} · V{{ item.version }} · {{ item.cutoff }} · {{ item.actor }}
          </option>
        </select>
      </label>
      <span v-else class="muted">暂无历史快照</span>
    </section>
    <template v-if="snapshot">
      <section class="surface">
        <div class="panel-header">
          <h2>快照 #{{ snapshot.id }} · 数据集 V{{ snapshot.version }}</h2>
          <span role="status">{{ state.message }}</span>
        </div>
        <p>截点 {{ snapshot.cutoff }} · 规则 {{ snapshot.rule_version }} · {{ batches }} 个批次 · {{ snapshot.rows.length }} 行</p>
        <p class="muted">经办人 {{ snapshot.actor }} · {{ snapshot.time }}</p>
        <QualityIssues :issues="snapshot.issues" />
      </section>
      <nav class="tools" aria-label="账期明细">
        <el-button v-for="title in tabs" :key="title" :type="tab === title ? 'primary' : 'default'"
          :aria-pressed="tab === title" @click="tab = title">{{ title }}</el-button>
      </nav>
      <PeriodProfit v-if="tab === tabs[0]" :snapshot="snapshot" />
      <PeriodSettlement v-else-if="tab === tabs[1]" :snapshot="snapshot" />
      <section v-else-if="tab === tabs[2]" class="surface">
        <h2>原文件行 · {{ snapshot.rows.length }} 条</h2>
        <PeriodSources :rows="snapshot.rows" />
      </section>
      <PeriodReview v-else :key="snapshot.id" :identity="identity" :snapshot="snapshot"
        :history="overview.snapshots" :tab="tab" @denied="denied" />
    </template>
  </section>
</template>

<style scoped>
.period { font-size: 14px; line-height: 1.55; overflow-wrap: anywhere; font-variant-numeric: tabular-nums; }
.tools { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; }
.tools .el-button, .fields .el-button { margin: 0; }
.fields { display: grid; grid-template-columns: 1fr 3fr auto auto; align-items: end; gap: 10px; margin-top: 12px; }
.surface label { display: grid; gap: 4px; font-size: 13px; color: var(--muted); }
input, select { min-width: 0; max-width: 100%; padding: 6px; border: 1px solid #b3c4c9;
  background: white; color: var(--ink); border-radius: 5px; box-sizing: border-box; font: inherit; }
.warning { color: #a23a17; }
@media (max-width: 780px) { .fields { grid-template-columns: minmax(0, 1fr); } }
</style>
