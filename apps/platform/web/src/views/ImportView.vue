<script setup>
import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { api } from '../api'
import ValueList from './ImportValues.vue'
import QualityIssues from './QualityIssues.vue'
import {
  access, canConfirm, canReview, errorCsv, historyStatuses, importActions, importState, isSampleShop,
  kinds, moneyFields, statuses,
} from '../imports'

const props = defineProps({ identity: { type: Object, required: true }, shop: { type: String, required: true } })
const emit = defineEmits(['close', 'reviewed'])
const writer = access(props.identity) === 'write'
const demo = isSampleShop(props.identity, props.shop)
const state = reactive(importState(demo))
const actions = importActions(state, api, props.identity, props.shop)
const historyMode = ref(!writer)
const sampleFormat = ref('csv')
const form = state.form
const fields = computed(() => state.history?.fields[form.kind] || {})
const money = computed(() => moneyFields.filter(key => key in fields.value))
const needsReason = computed(() => state.preview?.rows.some(row => row.resolution === 'correct'))
const filters = ref({ kind: '', status: '' })
const fileInput = ref(null)
const panel = ref(null)
const review = ref(null)
const busy = computed(() => !!state.pending)
const labels = { source: '来源', sku: 'SKU', order_no: '订单号', date: '日期', period: '账期', version: '数据集版本', batch_id: '批次号' }

function clearMapping() {
  form.units = {}
  form.mapping = []
}
watch(() => form.kind, () => {
  actions.clearFile()
  if (fileInput.value) fileInput.value.value = ''
}, { flush: 'sync' })
watch(form, () => actions.cancel(), { flush: 'sync' })

function chooseFile(event) {
  clearMapping()
  form.file = event.target.files[0] || null
  form.sheet = form.kind
}

function save(blob, name) {
  const link = document.createElement('a')
  link.href = URL.createObjectURL(blob)
  link.download = name
  link.click()
  setTimeout(() => URL.revokeObjectURL(link.href), 1000)
}

function download(type) {
  actions.download(type, form.kind, sampleFormat.value, save)
}

function issues() {
  const rows = state.preview?.rows || [{ line: '文件', status: 'error', reason: state.error, errors: [] }]
  save(new Blob([errorCsv(rows)], { type: 'text/csv;charset=utf-8' }), 'import-errors.csv')
}

function browse(query = {}) {
  filters.value = { kind: '', status: '', ...query }
  historyMode.value = true
  actions.browse(query)
  panel.value.scrollIntoView()
}

function start() {
  historyMode.value = false
  actions.start()
  panel.value.scrollIntoView()
}

async function preview() {
  await actions.preview(form)
  if (state.preview) review.value?.scrollIntoView()
}

async function confirm() {
  await actions.confirm(form)
  if (!state.preview) panel.value?.scrollIntoView()
}

async function sendForReview(line) {
  if (await actions.review(form, line)) emit('reviewed', form.period)
  else panel.value?.scrollIntoView()
}

onMounted(() => actions.browse())
onBeforeUnmount(actions.clearFile)
</script>

<template>
  <section class="workspace imports" ref="panel" :aria-busy="busy">
    <div class="panel-header">
      <h2>{{ historyMode ? '导入历史' : '数据导入' }} · {{ shop }}</h2>
      <div>
        <el-button v-if="writer" :disabled="busy" @click="historyMode ? start() : browse()">
          {{ historyMode ? '新建导入' : '导入历史' }}
        </el-button>
        <el-button :disabled="['confirm','review'].includes(state.pending)" @click="$emit('close')">返回工作台</el-button>
      </div>
    </div>
    <div v-if="state.error" class="surface panel-header" role="alert">
      <strong class="warning">{{ state.error }}</strong>
      <el-button v-if="writer && state.history && !historyMode" @click="issues">下载错误清单</el-button>
    </div>
    <div v-if="state.receipt" class="surface success" role="status">
      <div class="panel-header">
        <strong>{{ state.receipt.count ? '导入完成' : '重复提交，未新增明细' }} · 批次 #{{ state.receipt.batch_id }}</strong>
        <el-button @click="browse({batch_id: String(state.receipt.batch_id)})">查看本批明细</el-button>
      </div>
      数据集 V{{ state.receipt.version }} · 新增 {{ state.receipt.count }} 行 · 重复 {{ state.receipt.duplicates }} 行
    </div>
    <div v-if="!state.history" class="surface empty" role="status">
      <span v-if="busy">正在读取导入记录…</span>
      <el-button v-else @click="historyMode ? browse() : start()">重新读取</el-button>
    </div>
    <template v-else-if="writer && !historyMode">
      <section class="surface">
        <div class="panel-header">
          <h2>1　来源与文件</h2>
          <div class="tools">
            <el-button :disabled="busy" @click="download('template')">下载 CSV 模板</el-button>
            <template v-if="demo">
              <select v-model="sampleFormat" aria-label="样例格式" :disabled="busy">
                <option v-for="fmt in ['csv','xlsx','json']" :key="fmt" :value="fmt">{{ fmt.toUpperCase() }}</option>
              </select>
              <el-button :disabled="busy" @click="download('sample')">下载合成样例 A</el-button>
            </template>
          </div>
        </div>
        <fieldset :disabled="busy" class="grid">
          <label>来源<input v-model="form.source" placeholder="填写文件来源"></label>
          <label>导入对象<select v-model="form.kind">
            <option v-for="(name, kind) in kinds" :key="kind" :value="kind">{{ name }}</option>
          </select></label>
          <label>账期<input v-model="form.period" type="month" placeholder="YYYY-MM"></label>
          <label>文件<input ref="fileInput" type="file" accept=".csv,.xlsx,.json" @change="chooseFile"></label>
          <label v-if="/\.xlsx$/i.test(form.file?.name)">工作表名<input v-model="form.sheet"></label>
        </fieldset>
        <div class="muted">支持 UTF-8 CSV、XLSX 和 JSON 记录数组。更正时请沿用原来源、对象和来源记录号，上传改正后的文件。</div>
      </section>
      <section class="surface">
        <div class="panel-header">
          <h2>2　字段映射与金额单位</h2>
          <el-button :disabled="busy" @click="form.mapping.push({from:'',to:''})">添加映射</el-button>
        </div>
        <p class="muted">同名列自动匹配。请按原表头填写改名列，额外列可选「忽略此列」。金额默认主单位，分币须为整数。</p>
        <fieldset :disabled="busy">
          <div v-for="(pair, i) in form.mapping" :key="i" class="mapping">
            <input v-model="pair.from" aria-label="原列名" placeholder="原列名">
            <select v-model="pair.to" aria-label="目标字段">
              <option disabled value="">选择标准字段</option>
              <option :value="null">忽略此列</option>
              <option v-for="(desc, field) in fields" :key="field" :value="field">{{ field }} · {{ desc }}</option>
            </select>
            <el-button :disabled="busy" @click="form.mapping.splice(i,1)">移除</el-button>
          </div>
          <div v-if="money.length" class="grid">
            <label v-for="field in money" :key="field">{{ field }}
              <select :value="form.units[field] || 'major'" @change="form.units[field] = $event.target.value">
                <option value="major">主单位</option>
                <option value="cents">整数分币</option>
              </select>
            </label>
          </div>
        </fieldset>
        <details>
          <summary>标准字段说明</summary>
          <div v-for="(desc, field) in fields" :key="field" class="board-row"><code>{{ field }}</code>{{ desc }}</div>
        </details>
        <div class="tools">
          <el-button type="primary" :disabled="busy" :loading="state.pending === 'preview'" @click="preview">
            {{ state.preview ? '重新预检' : '预检文件' }}
          </el-button>
          <span class="muted">预览不写入业务数据</span>
        </div>
      </section>
      <section v-if="state.preview" ref="review" class="surface">
        <div class="panel-header">
          <h2>3　核对明细 · 数据集 V{{ state.preview.version }}</h2>
          <el-button v-if="state.preview.blocked" @click="issues">下载错误清单</el-button>
        </div>
        <div class="summary">
          <span v-for="(label, status) in statuses" :key="status">{{ label }} <strong>{{ state.preview.counts[status] }}</strong></span>
        </div>
        <QualityIssues v-if="state.preview.issues" :issues="state.preview.issues" />
        <p class="muted">核对店铺时区、日期、币种和收扣方向。空缺标为「未提供」，显式零保留。</p>
        <article v-for="row in state.preview.rows" :key="row.line">
          <div class="panel-header">
            <strong>第 {{ row.line }} 行 · {{ row.values.record_id }} · {{ statuses[row.status] }}</strong>
            <span v-if="row.reason" class="warning">{{ row.reason }}</span>
          </div>
          <p v-for="issue in row.errors" :key="issue" class="warning">{{ issue }}</p>
          <p v-if="row.missing.length">待补字段 · {{ row.missing.join('、') }}</p>
          <details :open="['error','conflict'].includes(row.status)">
            <summary>查看原值与标准值</summary>
            <div class="columns">
              <ValueList title="原值" :values="row.raw" />
              <ValueList title="标准值" :values="row.values" />
              <ValueList v-for="(match,i) in row.matches" :key="i" :title="'已有 · ' + match.source" :values="match.values" />
            </div>
          </details>
          <label v-if="row.resolution === 'link' && !state.preview.blocked" class="accept">
            <input type="checkbox" v-model="state.links" :value="row.line" :disabled="busy">
            我已核对第 {{ row.line }} 行与已有记录属于同一明细，确认关联
          </label>
          <div v-if="row.resolution === 'review'" class="tools">
            <el-button type="primary" :disabled="!canReview(state, form, row.line)"
              @click="sendForReview(row.line)">送交复核</el-button>
            <span class="muted">仅提交本行候选值到质量中心，原值保持不变。其余行需另行预检。</span>
          </div>
        </article>
        <p v-if="state.preview.blocked" role="alert" class="warning">整批暂不可提交。可送交复核的费用冲突请逐行处理，其他错误请修正后重新预检。</p>
        <label v-else-if="needsReason">更正原因
          <input v-model="state.reason" :disabled="busy" placeholder="填写更正依据，原版仍可回查">
        </label>
        <div class="tools">
          <el-button type="primary" :disabled="!canConfirm(state)" :loading="state.pending === 'confirm'" @click="confirm">
            {{ needsReason ? '确认更正并导入' : '确认导入' }}
          </el-button>
          <el-button :disabled="busy" @click="actions.cancel">取消预览</el-button>
        </div>
      </section>
    </template>
    <template v-else>
      <section class="surface">
        <div class="panel-header">
          <h2>筛选明细 · 数据集 V{{ state.history.version }}</h2>
          <el-button v-if="writer" :disabled="busy" @click="download('export')">导出当前结果 CSV</el-button>
        </div>
        <form @submit.prevent="browse(filters)">
          <fieldset :disabled="busy" class="grid">
            <label v-for="(label,key) in labels" :key="key">{{ label }}
              <input v-model.trim="filters[key]" :type="key === 'date' ? 'date' : key === 'period' ? 'month' : 'text'">
            </label>
            <label>导入对象<select v-model="filters.kind">
              <option value="">全部对象</option>
              <option v-for="(name,key) in kinds" :key="key" :value="key">{{ name }}</option>
            </select></label>
            <label>状态<select v-model="filters.status">
              <option value="">全部状态</option>
              <option v-for="(name,key) in historyStatuses" :key="key" :value="key">{{ name }}</option>
            </select></label>
          </fieldset>
          <div class="tools">
            <el-button native-type="submit" type="primary" :disabled="busy">查询</el-button>
            <el-button :disabled="busy" @click="browse()">重置</el-button>
            <span class="muted">默认查看当前有效明细。按批次号回查该批原版，按数据集版本查询历史快照。</span>
          </div>
        </form>
      </section>
      <section class="surface">
        <details>
          <summary>批次记录 · {{ state.history.batches.length }} 批</summary>
          <div v-for="batch in state.history.batches" :key="batch.id" class="board-row">
            <span>#{{ batch.id }} · {{ batch.source }} · {{ kinds[batch.kind] }} · {{ batch.period }} · {{ batch.count }} 行
              <br><small>{{ batch.time }} · {{ batch.actor }} · {{ batch.file_id }}</small>
            </span>
            <div>
              <el-button :disabled="busy" @click="browse({batch_id:String(batch.id)})">查看本批</el-button>
              <el-button :disabled="busy" @click="browse({version:String(batch.version)})">查看 V{{ batch.version }}</el-button>
            </div>
          </div>
        </details>
        <h2>明细 · {{ state.history.items.length }} 行</h2>
        <p v-if="!state.history.items.length" class="empty">暂无符合条件的明细</p>
        <article v-for="item in state.history.items" :key="item.id">
          <div class="panel-header">
            <strong>{{ item.record_id }} · {{ kinds[item.kind] }} · {{ item.period }}</strong>
            <span>{{ historyStatuses[item.status] }} · 批次 #{{ item.batch_id }} · V{{ item.version }}</span>
          </div>
          <div>{{ item.source }} · 第 {{ item.line }} 行 · 明细 #{{ item.id }}</div>
          <div v-if="item.candidate_source">采纳来源 · {{ item.candidate_source }} · {{ item.candidate_record_id }}
            · {{ item.decided_by }} · {{ item.decided_at }}</div>
          <details>
            <summary>标准值与来源</summary>
            <p>文件 {{ item.file_id }} · 模板 {{ item.template_version }}</p>
            <p>观察时间 {{ item.observed_at }} · 导入时间 {{ item.time }} · 操作者 {{ item.actor }}</p>
            <p v-if="item.manual_id">关联手录记录 #{{ item.manual_id }}</p>
            <p v-if="item.previous_id">前版明细 #{{ item.previous_id }} · 更正原因 {{ item.reason }}</p>
            <ValueList title="标准值" :values="item.values" />
          </details>
        </article>
      </section>
    </template>
  </section>
</template>

<style scoped>
.imports { font-size: 14px; overflow-wrap: anywhere; line-height: 1.6; }
.success, .summary { background: #e0f1ee; }
.warning { color: #a23a17; }
fieldset { padding: 0; border: 0; margin: 0; min-width: 0; }
.grid, .columns { display: grid; gap: 14px; grid-template-columns: repeat(auto-fit, minmax(min(100%,195px),1fr)); margin: 14px 0; }
label { display: grid; gap: 4px; font-size: 13px; color: var(--muted); }
input, select { max-width: 100%; min-width: 0; border: 1px solid #b3c4c9; border-radius: 5px; padding: 6px; color: var(--ink); background: white; font: inherit; box-sizing: border-box; }
.mapping { display: grid; grid-template-columns: 1fr 2fr auto; gap: 8px; margin: 8px 0; }
.tools, .summary, .accept { display: flex; flex-wrap: wrap; gap: 10px; align-items: center; }
.tools { margin: 12px 0 0; }
.tools .el-button { margin: 0; }
.accept { color: var(--ink); cursor: pointer; }
.summary { padding: 12px; border-radius: 6px; margin-top: 12px; justify-content: space-around; }
.summary strong { margin-left: 6px; font-size: 18px; }
article { padding: 14px 0; border-top: 1px solid var(--rule); }
summary { cursor: pointer; padding: 8px 0; color: var(--el-color-primary); }
@media (max-width: 600px) {
  .mapping { grid-template-columns: 1fr; }
}
</style>
