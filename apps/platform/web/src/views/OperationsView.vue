<script setup>
import { computed, onBeforeUnmount, onMounted, reactive, ref } from 'vue'
import { api } from '../api'
import OperationsSummary from './OperationsSummary.vue'
import {
  clearOperations, refreshOperations, filterTraces, initialFilters, jaegerTarget, linkedLogs,
  logNames, operations, operationsState, stepNames,
} from '../operations'

const props = defineProps({ identity: { type: Object, required: true } })
const state = reactive(operationsState())
const filters = reactive(initialFilters(window.location.hash))
const query = ref('')
const submitted = ref('')
const selected = ref('')
const logPanel = ref(null)
const metrics = { cpu: 'CPU', memory: '内存', disk: '磁盘', database: '数据库连接' }
const data = computed(() => state.data)
const rows = computed(() => data.value ? filterTraces(data.value, filters) : [])
const current = computed(() => rows.value.find(row => row.trace_id === selected.value) || rows.value[0])
const longest = computed(() => Math.max(0, ...current.value.steps.map(step => step.duration_ms)))
const logs = computed(() => {
  if (current.value) return linkedLogs(data.value, current.value.trace_id)
  if (filters.record || filters.failure !== 'all') return []
  return data.value?.logs || []
})

function localTime(time) {
  return time ? new Date(time).toLocaleString('zh-CN', { hour12: false }) : '时间未知'
}

function search(id) {
  history.replaceState(null, '', window.location.pathname)
  Object.assign(filters, initialFilters(''))
  selected.value = ''
  submitted.value = query.value = id
  return refresh()
}

function refresh() {
  return refreshOperations(state, api, props.identity, submitted.value)
}

function jumpToLogs() {
  logPanel.value.focus()
  logPanel.value.scrollIntoView({ block: 'center' })
}

function clearPage() {
  clearOperations(state)
}

function onReturn(event) {
  if (event.persisted) window.location.reload()
}

onMounted(() => {
  window.addEventListener('pagehide', clearPage)
  window.addEventListener('pageshow', onReturn)
  refresh()
})
onBeforeUnmount(() => {
  window.removeEventListener('pagehide', clearPage)
  window.removeEventListener('pageshow', onReturn)
  clearPage()
})
</script>

<template>
  <section class="workspace operations" :aria-busy="state.pending">
    <div class="panel-header workspace-top">
      <h1>运维首页</h1>
      <div class="toolbar">
        <el-button tag="a" href="/">返回工作台</el-button>
        <el-button :loading="state.pending" @click="refresh">刷新</el-button>
      </div>
    </div>
    <section v-if="data" class="surface health">
      <div class="panel-header">
        <h2 class="health-title" :class="{ warning: data.degraded }">{{ data.degraded ? '监控降级' : '监控正常' }}</h2>
        <small class="muted">{{ identity.workspace.display_name }} · 仅显示当前授权范围</small>
      </div>
      <p v-if="data.degraded" class="muted">追踪关闭或采集不可用时，仍可查询本地脱敏日志。</p>
      <el-alert v-for="(alert, index) in data.alerts" :key="index" type="warning"
        :title="alert" show-icon :closable="false" />
      <dl class="metrics" aria-label="本机资源">
        <div v-for="(label, key) in metrics" :key="key">
          <dt>{{ label }}</dt>
          <dd>{{ data.metrics[key] }}</dd>
        </div>
      </dl>
    </section>
    <OperationsSummary v-if="data && state.summary" :summary="state.summary" />
    <el-alert v-else-if="data && state.summaryError" :title="state.summaryError" type="warning" :closable="false" />
    <section class="surface">
      <div class="panel-header">
        <h2>复算链路</h2>
        <span class="muted">{{ submitted ? '精确查询' : '最近 50 条内筛选' }}</span>
      </div>
      <form class="search" role="search" aria-label="复算链路" @submit.prevent="search(query)">
        <el-input v-model.trim="query" aria-label="追踪编号" placeholder="输入 32 位追踪编号" clearable />
        <el-button native-type="submit" type="primary">查询</el-button>
        <el-button @click="search('')">重置</el-button>
      </form>
      <p v-if="state.pending" role="status" class="empty">正在读取运维数据…</p>
      <el-alert v-if="state.error" type="error" :title="state.error" :closable="false" />
      <template v-if="data">
        <div class="filters" v-if="!submitted">
          <el-input v-model.trim="filters.record" aria-label="记录号" placeholder="按记录号筛选"
            inputmode="numeric" clearable />
          <el-select v-model="filters.failure" aria-label="失败原因">
            <el-option value="all" label="全部链路" />
            <el-option value="failed" label="全部失败" />
            <el-option value="missing_rate" label="缺少历史汇率来源" />
          </el-select>
          <span class="muted" role="status">匹配 {{ rows.length }} 条</span>
        </div>
        <p v-if="!current" class="empty">当前范围内没有匹配的链路，可重置筛选或使用完整追踪编号查询。</p>
        <div v-else class="split">
          <div class="results" role="group" aria-label="匹配的链路">
            <button v-for="row in rows" :key="row.trace_id" class="board-row"
              :aria-pressed="row === current" @click="selected = row.trace_id">
              <strong>{{ operations[row.operation] || '复算' }} {{ row.record_id ? '#' + row.record_id : '' }}</strong>
              <span v-if="row.failed_at" class="warning">{{ stepNames[row.failed_at] }}失败</span>
              <small class="muted">{{ localTime(row.time) }} · {{ row.trace_id.slice(0, 8) }}…</small>
            </button>
          </div>
          <article>
            <div class="panel-header">
              <strong>{{ operations[current.operation] || '复算' }}步骤</strong>
              <a v-if="jaegerTarget(current)" :href="jaegerTarget(current)" target="_blank"
                rel="noopener noreferrer">在 Jaeger 查看</a>
              <small v-else class="muted">未导出到 Jaeger</small>
            </div>
            <p><code>{{ current.trace_id }}</code></p>
            <div class="panel-header">
              <span>最慢步骤　{{ stepNames[current.slowest] || '暂无' }}</span>
              <span :class="{ warning: current.failed_at }">失败位置　{{ stepNames[current.failed_at] || '无' }}</span>
            </div>
            <p v-if="!current.steps.length" class="empty">暂无步骤明细</p>
            <ol>
              <li v-for="step in current.steps" :key="step.name" :class="{ warning: step.failed }">
                <span>{{ stepNames[step.name] }} <code>{{ step.name }}</code> {{ step.failed ? '失败' : '' }}</span>
                <meter :max="longest || 1" :value="step.duration_ms" :aria-label="stepNames[step.name]" />
                <strong>{{ step.duration_ms }} ms</strong>
              </li>
            </ol>
            <el-button type="primary" plain @click="jumpToLogs">跳转关联日志</el-button>
          </article>
        </div>
      </template>
    </section>
    <section v-if="data" ref="logPanel" tabindex="-1" class="surface">
      <div class="panel-header">
        <h2>本地脱敏日志</h2>
        <span v-if="current" class="muted">已关联所选链路</span>
      </div>
      <p v-if="!logs.length" class="empty">没有匹配的日志</p>
      <div v-for="(log, index) in logs" :key="index" class="board-row">
        <time>{{ localTime(log.time) }}</time>
        <strong :class="{ warning: log.code !== 'ok' }">{{ logNames[log.code] || '未知状态' }}</strong>
        <code>{{ log.trace_id }}</code>
      </div>
    </section>
  </section>
</template>

<style scoped>
.operations { overflow-wrap: anywhere; font-size: 14px; font-variant-numeric: tabular-nums; }
.toolbar { display: flex; gap: 8px; flex-wrap: wrap; }
.toolbar .el-button, .search .el-button { margin: 0; }
.health-title { display: flex; align-items: center; gap: 10px; color: #087356; }
.health-title::before { content: ''; width: 9px; height: 9px; border-radius: 50%; background: currentColor; }
.warning { color: #a43b13; }
.health .el-alert { margin-top: 8px; }
.metrics { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 16px; margin: 14px 0 0; }
.metrics > div { padding-left: 14px; border-left: 2px solid #d5e2ff; }
dt { color: var(--muted); font-size: 13px; }
dd { margin: 6px 0 0; font-weight: 600; font-size: 15px; line-height: 1.5; }
a:not(.el-button) { color: var(--el-color-primary); text-underline-offset: 4px; }
.search, .filters { display: flex; align-items: center; gap: 10px; margin: 14px 0; }
.search .el-input { flex: 1; min-width: 0; }
.filters { flex-wrap: wrap; }
.filters > :is(.el-input, .el-select) { width: min(195px, 100%); }
.split { display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 2fr); gap: 24px; margin-top: 20px; }
.results { max-height: 375px; overflow-y: auto; }
.results button { padding: 14px; }
.results small { width: 100%; }
.results button[aria-pressed=true] { background: #eef4ff; box-shadow: inset 3px 0 var(--el-color-primary); }
.results button:focus-visible { outline: 2px solid var(--el-color-primary); outline-offset: -2px; }
code { font-family: Consolas, monospace; font-size: 13px; }
ol { padding: 0; }
li { display: grid; grid-template-columns: minmax(0, 180px) minmax(0, 1fr) auto; gap: 12px; align-items: center; padding: 10px 0; border-top: 1px solid var(--rule); }
meter { width: 100%; min-width: 0; }
@media (max-width: 760px) {
  .metrics { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .split { grid-template-columns: minmax(0, 1fr); }
  .results { max-height: 180px; }
  li { grid-template-columns: minmax(0, 1fr) minmax(0, auto); gap: 4px 10px; }
  meter { grid-row: 2; grid-column: 1 / -1; }
}
@media (max-width: 520px) {
  .metrics > div { padding-left: 8px; }
  .search { flex-wrap: wrap; }
  .search .el-input { flex-basis: 100%; }
  .filters > :is(.el-input, .el-select) { width: 100%; }
  .el-button { min-height: 40px; }
}
</style>
