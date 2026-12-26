<script setup>
import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { api } from '../api'
import {
  activeJob, canPoll, categories, controls, jobActions, labels, scenarios, scopeKey, sources,
  syncActions, syncState, uncovered,
} from '../sync'

const props = defineProps({ identity: { type: Object, required: true }, center: Boolean })
defineEmits(['close'])
const state = reactive(syncState())
const actions = syncActions(state, api, props.identity)
const current = computed(() => activeJob(state))
const scope = computed(() => state.shops.find(item => scopeKey(item) === form.key))
const form = reactive({ key: '', start: '', end: '', scenario: 'normal', scheduled: false, date: '' })
const busy = computed(() => !!state.pending)
const centerOnly = ref(props.center)
const panel = ref(null)
let timer

watch(() => state.shops, shops => {
  if (!shops.some(item => scopeKey(item) === form.key)) {
    form.key = shops.length === 1 ? scopeKey(shops[0]) : ''
  }
})
watch(() => form.key, () => {
  form.start = form.end = scope.value?.source === 'replay' ? '2026-11-10' : ''
  form.scenario = 'normal'
  form.scheduled = false
  form.date = ''
})
watch(form, actions.invalidate, { flush: 'sync' })

function inputs() {
  return {
    ...scope.value, start: form.start, end: form.end, scenario: form.scenario,
    scheduled_at: form.scheduled ? new Date(form.date).toISOString() : '',
  }
}

async function submit() {
  await actions.submit(inputs())
  if (!state.error) panel.value?.scrollIntoView()
}

function localTime(date) {
  return date ? new Date(date).toLocaleString('zh-CN', { hour12: false }) : '手动提交'
}

function toggleCenter() {
  actions.invalidate()
  centerOnly.value = !centerOnly.value
}

onMounted(() => {
  actions.refresh()
  timer = setInterval(() => {
    if (canPoll(state) && !document.hidden) actions.refresh(true)
  }, 4000)
})
onBeforeUnmount(() => {
  clearInterval(timer)
  actions.stop()
})
</script>

<template>
  <section class="workspace sync" :aria-busy="busy">
    <div class="panel-header">
      <h2>订单同步 · {{ identity.workspace.display_name }}</h2>
      <div class="buttons">
        <el-button v-if="!state.stopped" :disabled="busy" @click="toggleCenter">
          {{ centerOnly ? '新建同步' : '任务中心' }}
        </el-button>
        <el-button v-if="!state.stopped" :disabled="busy" @click="actions.refresh()">刷新任务</el-button>
        <el-button @click="$emit('close')">返回工作台</el-button>
      </div>
    </div>
    <el-alert v-if="state.error" :title="state.error" type="error" :closable="false" show-icon />
    <div v-if="!state.loaded && busy" class="empty surface" role="status">正在读取店仓权限和任务…</div>
    <template v-if="state.loaded">
      <section v-if="!centerOnly" class="surface">
        <div class="panel-header">
          <h2>同步范围</h2>
          <span class="muted">只读订单 · 仅列出双方授权的店仓组合</span>
        </div>
        <p v-if="!state.shops.length" class="empty">当前工作区没有可同步的店仓，请核对来源配置及双方授权。</p>
        <form v-else @submit.prevent="actions.preview(inputs())">
          <fieldset class="fields" :disabled="busy">
            <label>来源与店仓
              <select v-model="form.key" required>
                <option disabled value="">选择已授权范围</option>
                <option v-for="item in state.shops" :key="scopeKey(item)" :value="scopeKey(item)">
                  {{ sources[item.source] }} · {{ item.shop }} / {{ item.warehouse }}
                </option>
              </select>
            </label>
            <label>开始日期<input v-model="form.start" type="date" required></label>
            <label>结束日期<input v-model="form.end" type="date" :min="form.start" required></label>
            <label v-if="scope?.source === 'replay'">回放场景
              <select v-model="form.scenario">
                <option v-for="(title,key) in scenarios" :key="key" :value="key">{{ title }}</option>
              </select>
            </label>
            <label>执行方式
              <select v-model="form.scheduled">
                <option :value="false">手动提交</option>
                <option :value="true">定时执行</option>
              </select>
            </label>
            <label v-if="form.scheduled">执行时间（本机时区）<input v-model="form.date" type="datetime-local" required></label>
          </fieldset>
          <p v-if="scope?.source === 'replay'" class="muted">本地合成回放仅覆盖 2026-11-10，不连接 ERP。</p>
          <p v-else-if="scope" class="muted">按订单日期只读查询模拟 ERP。抽样目标为 200 个不同订单，完整账期需另行核验。</p>
          <el-button native-type="submit" type="primary" :loading="state.pending === 'preview'"
            :disabled="busy || !scope">预览范围</el-button>
        </form>
        <div v-if="state.preview" class="preview">
          <div class="panel-header">
            <strong>{{ sources[state.preview.source] }} · {{ scope.shop }} / {{ scope.warehouse }} · 订单共 {{ state.preview.total }} 条</strong>
            <span>{{ form.start }} 至 {{ form.end }}</span>
          </div>
          <p>{{ state.preview.detail }}</p>
          <div class="muted">预览覆盖仅统计第一页，不能据此判断完整账期。</div>
          <div class="categories">
            <span v-for="(name,key) in categories" :key="key">{{ name }} <b>{{ state.preview.coverage[key] }}</b></span>
          </div>
          <p v-if="uncovered(state.preview.coverage).length">首页未覆盖 · {{ uncovered(state.preview.coverage).join('、') }}</p>
          <div class="buttons">
            <el-button type="primary" :disabled="busy" @click="submit">提交任务</el-button>
            <el-button :disabled="busy" @click="actions.invalidate">取消预览</el-button>
          </div>
        </div>
      </section>
      <section class="surface" ref="panel">
        <div class="panel-header">
          <h2>任务中心</h2>
          <span class="muted">页面可见时每 4 秒刷新 · 完成后查看工作台通知</span>
        </div>
        <p v-if="!current" class="empty">当前授权范围内暂无同步任务</p>
        <div v-else class="split">
          <div class="list">
            <button v-for="job in state.jobs" :key="job.id" class="board-row" :aria-pressed="current.id === job.id"
              @click="state.selected = job.id">
              <strong>#{{ job.id }} · {{ sources[job.source] }}</strong>
              <span>{{ labels[job.state] }} · {{ job.processed }}/{{ job.total }}</span>
              <small class="muted">{{ job.shop }} / {{ job.warehouse }} · {{ job.start }} 至 {{ job.end }}</small>
            </button>
          </div>
          <article>
            <div class="panel-header">
              <strong>任务 #{{ current.id }} · {{ labels[current.state] }}</strong>
              <div class="buttons">
                <el-button v-for="action in jobActions(current)" :key="action"
                  :type="action === 'cancel' ? 'danger' : 'primary'" plain :disabled="busy"
                  @click="actions.control(current.id,action)">{{ controls[action] }}</el-button>
              </div>
            </div>
            <p>{{ sources[current.source] }} · {{ current.shop }} / {{ current.warehouse }}
              <span v-if="current.source === 'replay'"> · {{ scenarios[current.scenario] }}</span>
              <br>{{ current.start }} 至 {{ current.end }} · {{ localTime(current.scheduled_at) }}</p>
            <progress v-if="current.total > 0" :max="current.total" :value="current.processed" aria-label="任务进度" />
            <div class="panel-header">
              <span>已处理 {{ current.processed }} / {{ current.total }} 条</span>
              <span>检查点 {{ current.checkpoint }} · 尝试 {{ current.attempts }} 次</span>
            </div>
            <p v-if="current.reason" role="status" class="warning">{{ current.reason }}</p>
            <div class="categories">
              <span v-for="(name,key) in categories" :key="key">{{ name }} <b>{{ current.coverage[key] }}</b></span>
            </div>
            <p v-if="uncovered(current.coverage).length">未覆盖 · {{ uncovered(current.coverage).join('、') }}</p>
            <p class="muted">以上仅统计已处理订单。完成任务不代表完整账期已经核验。</p>
            <small v-if="current.trace_id">追踪编号 <code>{{ current.trace_id }}</code></small>
          </article>
        </div>
      </section>
    </template>
  </section>
</template>

<style scoped>
.sync { font-size: 14px; line-height: 1.6; overflow-wrap: anywhere; font-variant-numeric: tabular-nums; }
.buttons, .categories { display: flex; align-items: center; flex-wrap: wrap; gap: 8px; }
.buttons .el-button { margin: 0; }
.fields { margin: 14px 0; padding: 0; border: 0; min-width: 0; display: grid; gap: 12px;
  grid-template-columns: repeat(auto-fit, minmax(min(100%, 180px), 1fr)); }
label { display: grid; gap: 4px; font-size: 13px; color: var(--muted); }
input, select { box-sizing: border-box; font: inherit; min-width: 0; color: var(--ink); padding: 7px;
  background: white; border: 1px solid #b3c4c9; border-radius: 5px; }
.preview, .categories { margin-top: 16px; padding: 14px; background: #edf7f5; border-radius: 8px; }
.categories { justify-content: space-between; }
.preview .categories { background: white; }
.categories b { margin-left: 4px; font-size: 16px; }
.split { display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 2fr); gap: 22px; margin-top: 16px; }
.list { max-height: 400px; overflow-y: auto; }
.list small { width: 100%; }
.list button { padding: 12px; }
.list button[aria-pressed=true] { background: #eaf5f3; box-shadow: inset 3px 0 var(--el-color-primary); }
progress { width: 100%; accent-color: var(--el-color-primary); }
.warning { color: #a23a17; }
@media (max-width: 760px) {
  .split { grid-template-columns: minmax(0, 1fr); }
  .list { max-height: 180px; }
}
</style>
