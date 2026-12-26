<script setup>
import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { api } from '../api'
import { maintenance, maintenanceState } from '../maintenance'

defineProps({ identity: { type: Object, required: true } })
const emit = defineEmits(['restored'])
const state = reactive(maintenanceState())
const actions = maintenance(state, api, () => emit('restored'))
const info = computed(() => state.summary)
const last = computed(() => info.value?.last_success)
const report = computed(() => state.report)
const feedback = ref(null)
const triggers = {
  manual: '手工备份', before_restore: '恢复前副本', before_upgrade: '升级前备份', before_batch: '批量操作前备份',
}
const labels = { backup: '创建备份', restore: '恢复', verify: '校验', preview: '预览' }
const progress = {
  refresh: '正在读取维护信息…', backup: '正在创建备份…', verify: '正在校验备份…',
  preview: '正在核对恢复范围…', restore: '正在恢复本机实例，请勿离开页面或重复提交。',
}
const versions = [['app', '应用版本'], ['database', '数据库版本'], ['spec', '规格版本']]
const totals = [
  ['records', '复算记录'], ['imports', '导入明细'], ['jobs', '同步任务'],
  ['snapshots', '账期快照'], ['grants', '授权对象'], ['events', '审计事件'],
]

function time(value) {
  return value ? new Date(value).toLocaleString('zh-CN', { hour12: false }) : '—'
}

function clear() {
  actions.dispose()
}

function resume(event) {
  if (event.persisted) window.location.reload()
}

watch(() => state.error || state.message || state.report, shown => {
  if (shown) feedback.value?.focus()
}, { flush: 'post' })

onMounted(() => {
  window.addEventListener('pagehide', clear)
  window.addEventListener('pageshow', resume)
  actions.refresh()
})
onBeforeUnmount(() => {
  window.removeEventListener('pagehide', clear)
  window.removeEventListener('pageshow', resume)
  clear()
})
</script>

<template>
  <section class="workspace maintenance" :aria-busy="!!state.pending">
    <header class="panel-header workspace-top">
      <h1>本地维护</h1>
      <div>
        <el-button :disabled="!!state.pending" @click="actions.refresh">刷新</el-button>
        <el-button v-if="!state.pending" tag="a" href="/">返回工作台</el-button>
      </div>
    </header>
    <section v-if="info" class="surface">
      <div class="panel-header">
        <h2>本机实例 · {{ identity.username }}</h2>
        <el-button type="primary" :disabled="!!state.pending || !info.directory" @click="actions.backup">创建备份</el-button>
      </div>
      <p class="muted">备份与恢复涵盖本机所有工作区的业务数据、授权和审计。备份不含会话、口令摘要及外部密钥。</p>
      <dl class="locations">
        <dt>数据库位置</dt><dd>{{ info.database }}</dd>
        <dt>备份目录</dt><dd>{{ info.directory || '未配置' }}</dd>
      </dl>
      <dl class="metrics">
        <div v-for="[key, title] in versions" :key="key"><dt>{{ title }}</dt><dd>{{ info.versions[key] }}</dd></div>
      </dl>
      <el-alert v-if="!info.directory" type="warning" :closable="false" show-icon
        title="尚未配置独立备份目录。请在部署配置中设置 PLATFORM_BACKUP_DIR，指定仓库外的可写本地目录。"/>
    </section>

    <div id="backup" ref="feedback" class="feedback" tabindex="-1" aria-live="polite">
      <p v-if="state.pending" role="status">{{ progress[state.pending] }}</p>
      <el-alert v-if="state.error" type="error" :title="state.error" :closable="false" show-icon />
      <el-alert v-if="state.message" type="success" :title="state.message" :closable="false" show-icon />
      <section v-if="report" class="surface inspection">
        <div class="panel-header">
          <h2>{{ state.preview ? '恢复范围预览' : '备份校验通过' }}</h2>
          <el-button @click="actions.cancel">{{ state.preview ? '取消恢复' : '关闭校验' }}</el-button>
        </div>
        <p>备份编号 · {{ report.id }}</p>
        <div class="checks">
          <el-tag v-for="item in report.checks" :key="item.name" type="success">{{ item.name }} · 通过</el-tag>
        </div>
        <dl class="metrics">
          <div v-for="[key, title] in versions" :key="key"><dt>{{ title }}</dt><dd>{{ report.versions[key] }}</dd></div>
        </dl>
        <dl class="metrics totals">
          <div v-for="[key, title] in totals" :key="key"><dt>{{ title }}</dt><dd>{{ report.counts[key] ?? 0 }}</dd></div>
        </dl>
        <template v-if="state.preview">
          <el-alert type="warning" :closable="false" show-icon title="恢复将覆盖本机所有工作区，无法只恢复当前店铺。"
            description="系统会先校验备份、保留恢复前副本，随后切换数据库。成功后全部会话失效，需重新登录并核对权限。" />
          <div class="panel-header confirmation">
            <el-checkbox v-model="state.confirmed">我已核对备份编号和范围，确认覆盖整个本机实例</el-checkbox>
            <el-button type="danger" :disabled="!state.confirmed" @click="actions.restore">确认恢复</el-button>
          </div>
        </template>
      </section>
    </div>

    <section v-if="info" class="surface">
      <h2>备份与恢复</h2>
      <p v-if="last" class="last">
        上次成功备份 · {{ time(last.time) }} · {{ last.count }} 项 · {{ last.duration_ms }} 毫秒
        <br><span class="muted">{{ last.id }}</span>
      </p>
      <p v-else class="muted">暂无成功备份。</p>
      <p v-if="!info.items.length" class="empty">当前目录没有备份</p>
      <div v-for="item in info.items" :key="item.id" class="board-row">
        <div>
          <strong>{{ triggers[item.trigger] || item.trigger }} · {{ time(item.time) }}</strong>
          <div class="muted">{{ item.id }} · {{ item.count }} 项 · {{ item.duration_ms }} 毫秒</div>
        </div>
        <div>
          <el-button :disabled="!!state.pending" @click="actions.verify(item.id)">校验</el-button>
          <el-button :disabled="!!state.pending" @click="actions.preview(item.id)">预览恢复</el-button>
        </div>
      </div>
    </section>

    <section v-if="info" class="surface">
      <h2>维护事件</h2>
      <p v-if="!info.events.length" class="empty">暂无维护事件</p>
      <div v-for="(event, index) in info.events" :key="index" class="board-row">
        <div>
          <strong>{{ labels[event.action] || event.action }} · {{ event.actor }}</strong>
          <span class="muted"> · {{ time(event.time) }}</span>
          <div v-if="event.backup_id" class="muted">备份编号 · {{ event.backup_id }}</div>
          <div v-if="event.previous_id" class="muted">恢复前副本 · {{ event.previous_id }}</div>
        </div>
        <span :class="{ rejected: !event.success }">{{ event.success ? '成功' : '失败' }} · {{ event.reason }}</span>
      </div>
    </section>
  </section>
</template>

<style scoped>
.maintenance { font-size: 14px; line-height: 1.6; overflow-wrap: anywhere; font-variant-numeric: tabular-nums; }
.metrics { display: grid; grid-template-columns: repeat(3,minmax(0,1fr)); padding: 14px 18px; gap: 12px;
  border-radius: 8px; background: #eff6f5; }
dt { color: var(--muted); font-size: 13px; }
.totals { grid-template-columns: repeat(3,minmax(0,1fr)); }
dd { margin: 0; font-weight: 600; }
.locations { display: grid; grid-template-columns: max-content 1fr; gap: 6px 18px; }
.checks { display: flex; flex-wrap: wrap; gap: 8px; }
.feedback:empty { display: none; }
.feedback { scroll-margin: 20px; }
.inspection { border-color: #93bcb6; }
.last { margin-block: 12px 20px; }
.confirmation { margin-top: 12px; }
.confirmation .el-checkbox { white-space: normal; height: auto; padding-block: 8px; }
.rejected { color: #9a3826; }
@media (max-width: 600px) {
  .metrics { grid-template-columns: 1fr; }
  .metrics div { display: flex; justify-content: space-between; gap: 12px; }
}
</style>
