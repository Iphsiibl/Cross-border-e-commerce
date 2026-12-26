<script setup>
import { computed, onBeforeUnmount, onMounted, ref, reactive, watch } from 'vue'
import { api } from '../api'
import { access, isSampleShop } from '../imports'
import { decisions, fields, qualityActions, qualityState, scanLabels } from '../quality'
import QualityIssues from './QualityIssues.vue'
import DomainLinks from './DomainLinks.vue'

const props = defineProps({
  identity: { type: Object, required: true },
  shop: { type: String, required: true },
  initialPeriod: String,
})
defineEmits(['close', 'market-quality'])
const demo = isSampleShop(props.identity, props.shop)
const writer = access(props.identity) === 'write'
const period = ref(props.initialPeriod || (demo ? '2026-11' : ''))
const state = reactive(qualityState())
const actions = qualityActions(state, api, props.identity, props.shop)
const busy = computed(() => !!state.pending)
const panel = ref(null)
const field = ref('fees.amount')
const source = ref('')
const when = ref('')
const evidence = ref({})
const activeRule = computed(() => state.data?.rules.find(rule => rule.field === field.value))

function clearDrafts() {
  source.value = ''
  when.value = ''
  evidence.value = {}
}

function check() {
  clearDrafts()
  actions.load(period.value)
}

async function save(action) {
  await action
  if (!state.data || state.message) clearDrafts()
  panel.value?.scrollIntoView()
}

watch(period, () => {
  clearDrafts()
  actions.clear()
}, { flush: 'sync' })
watch(field, () => { source.value = '' })
onMounted(() => { if (period.value) check() })
onBeforeUnmount(actions.clear)
</script>

<template>
  <section class="workspace quality" ref="panel" :aria-busy="busy">
    <div class="panel-header">
      <h2>质量中心 · {{ shop }}</h2>
      <div class="tools">
        <DomainLinks :shop="shop" quality @open="$emit('market-quality')" />
        <label>账期 <input type="month" v-model="period" :disabled="busy"></label>
        <el-button type="primary" :loading="state.pending === 'load'" :disabled="busy || !period" @click="check">
          使用前检查
        </el-button>
        <el-button @click="$emit('close')">返回工作台</el-button>
      </div>
    </div>
    <div v-if="demo" class="muted">演示工作区 · 数据来自本地记录。来源名称仅用于标识文件，不代表已连接 ERP。</div>
    <el-alert v-if="state.error" :title="state.error" type="error" :closable="false" show-icon />
    <el-alert v-if="state.message" :title="state.message" type="success" :closable="false" show-icon />
    <div v-if="!period" class="surface empty">选择账期并点击「使用前检查」，查看当前店铺的质量提示和复核记录。</div>
    <template v-if="state.data">
      <section class="surface">
        <div class="panel-header">
          <h2>使用前检查 · {{ state.period }}</h2>
          <span class="muted">数据集 V{{ state.data.version }}</span>
        </div>
        <QualityIssues :issues="state.data.issues" />
      </section>
      <section class="surface">
        <div class="panel-header">
          <h2>费用冲突复核</h2>
          <span class="muted">候选值单独保存，复核前沿用原值</span>
        </div>
        <div v-if="!state.data.cases.length" class="empty">本账期暂无费用冲突</div>
        <article v-for="item in state.data.cases" :key="item.id">
          <div class="panel-header">
            <strong>复核 #{{ item.id }} · {{ item.record_id }} · {{ fields[item.field] || item.field }}</strong>
            <strong :class="{ warning: item.state === 'pending' }">{{ decisions[item.state] }}</strong>
          </div>
          <div class="comparison">
            <div>
              <span>原值 · {{ item.original_source }}</span>
              <strong>{{ item.original }} {{ item.currency }}</strong>
            </div>
            <div>
              <span>候选值 · {{ item.candidate_source }}</span>
              <strong>{{ item.candidate }} {{ item.currency }}</strong>
            </div>
          </div>
          <p class="muted">
            数据集 V{{ item.version }} · {{ item.rule_version ? '来源规则 V' + item.rule_version : '当时未配置权威来源' }}
          </p>
          <p v-if="item.candidate_record_id" class="muted">候选记录 {{ item.candidate_record_id }} · 第 {{ item.line }} 行
            · 文件 {{ item.candidate_file_id }}</p>
          <p v-if="item.decided_by">复核人 {{ item.decided_by }} · {{ item.decided_at }}</p>
          <template v-if="item.state === 'pending' && writer">
            <label class="reason">复核依据
              <input v-model="evidence[item.id]" :disabled="busy" placeholder="填写原始单据编号及核对结论">
            </label>
            <div class="tools">
              <el-button type="primary" :disabled="busy || !evidence[item.id]?.trim()"
                @click="save(actions.resolve(item.id,'adopt',evidence[item.id]))">采纳候选值</el-button>
              <el-button :disabled="busy || !evidence[item.id]?.trim()"
                @click="save(actions.resolve(item.id,'keep',evidence[item.id]))">保留原值</el-button>
              <span class="muted">采纳后生成新版本，历史数据仍可回查。</span>
            </div>
          </template>
          <p v-else-if="item.reason">复核依据 · {{ item.reason }}</p>
        </article>
      </section>
      <div class="board-grid">
        <section class="surface">
          <h2>权威来源</h2>
          <p class="muted">按字段记录来源规则。设置来源不会自动覆盖已有金额。</p>
          <form v-if="writer" class="tools" @submit.prevent="save(actions.rule(field, source))">
            <label>字段
              <select v-model="field" :disabled="busy">
                <option v-for="(name,key) in fields" :key="key" :value="key">{{ name }}</option>
              </select>
            </label>
            <label>来源名称
              <input v-model="source" :disabled="busy" :placeholder="activeRule?.source || '输入来源名称'">
            </label>
            <el-button native-type="submit" :disabled="busy || !source.trim()">保存来源</el-button>
          </form>
          <p v-if="!state.data.rules.length" class="empty">暂无来源规则</p>
          <div v-for="rule in state.data.rules" :key="rule.field" class="board-row">
            <span>{{ fields[rule.field] }} · V{{ rule.version }}</span>
            <strong>{{ rule.source }}</strong>
          </div>
        </section>
        <section class="surface">
          <h2>定时检查</h2>
          <p class="muted">按本机时间安排检查。执行后点击「使用前检查」刷新结果。</p>
          <form v-if="writer" class="tools" @submit.prevent="save(actions.schedule(when))">
            <label>执行时间 <input type="datetime-local" v-model="when" :disabled="busy" required></label>
            <el-button native-type="submit" :disabled="busy || !when">安排检查</el-button>
          </form>
          <p v-if="!state.data.scans.length" class="empty">暂无定时检查</p>
          <article v-for="scan in state.data.scans" :key="scan.id">
            <div class="panel-header">
              <strong>#{{ scan.id }} · {{ scanLabels[scan.state] }}</strong>
              <time>{{ new Date(scan.scheduled_at).toLocaleString('zh-CN') }}</time>
            </div>
            <template v-if="scan.state === 'completed'">
              <span class="muted">数据集 V{{ scan.version }}</span>
              <QualityIssues :issues="scan.issues" />
            </template>
          </article>
        </section>
      </div>
    </template>
  </section>
</template>

<style scoped>
.quality { font-size: 14px; line-height: 1.6; overflow-wrap: anywhere; font-variant-numeric: tabular-nums; }
.tools { display: flex; align-items: end; flex-wrap: wrap; gap: 10px; }
.tools .el-button { margin: 0; }
form { margin-bottom: 16px; }
form label, .reason { display: grid; gap: 4px; min-width: 0; }
input, select { min-width: 0; max-width: 100%; background: white; border-radius: 5px; padding: 6px;
  border: 1px solid #b3c4c9; box-sizing: border-box; font: inherit; color: var(--ink); }
article { padding: 14px 0; border-top: 1px solid var(--rule); }
.warning { color: #a23a17; }
.reason { margin-bottom: 10px; }
.comparison { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 10px; margin-top: 12px; }
.comparison div { display: grid; background: #f3f6f7; border-radius: 8px; padding: 12px; }
.comparison div + div { background: #edf7f5; }
.comparison strong { font-size: 18px; }
</style>
