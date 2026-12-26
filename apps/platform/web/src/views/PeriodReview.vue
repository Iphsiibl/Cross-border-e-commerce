<script setup>
import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { api } from '../api'
import { access } from '../imports'
import { signed, sourceRows } from '../period'
import { labels, refundsFor, reviewActions, reviewState, sheets, states, validAmount } from '../periodReview'
import PeriodSources from './PeriodSources.vue'
import PeriodInvestigation from './PeriodInvestigation.vue'

const props = defineProps({ snapshot: Object, history: Array, identity: Object, tab: String })
const emit = defineEmits(['denied'])
const writer = access(props.identity) === 'write'
const state = reactive(reviewState())
const actions = reviewActions(state, api, props.identity, props.snapshot)
const data = computed(() => state.data)
const busy = computed(() => !!state.pending)
const confirmed = ref(false)
const drafts = ref({})
const adjustments = ref({})
const month = ref('orders')
const refunds = computed(() => refundsFor(data.value, month.value))
const sheet = ref('summary')
const corrections = computed(() => props.history.filter(row => row.id !== props.snapshot.id))
const differences = computed(() => new Map(props.snapshot.settlement.differences.map(row => [row.refs[1],row])))
const panel = ref(null)

function reset() {
  confirmed.value = false
  drafts.value = Object.fromEntries((data.value?.items || []).map(item => [item.ref, {
    ref: item.ref, evidence: '', reason: '', correction_id: item.correction_id,
  }]))
  adjustments.value = Object.fromEntries((data.value?.analysis.fees || []).map(fee => [fee.ref, {
    ref: fee.ref, amount: '', rule: '', reason: '',
  }]))
}

watch(data, reset, { flush: 'sync' })
watch(() => props.tab, reset)
watch(() => state.denied, denied => { if (denied) emit('denied', state.error) })
onMounted(actions.load)
onBeforeUnmount(actions.clear)

async function post(action, fields) {
  await actions.post(action, fields)
  panel.value?.scrollIntoView()
}

function save(blob, name) {
  const link = document.createElement('a')
  link.href = URL.createObjectURL(blob)
  link.download = name
  link.click()
  setTimeout(() => URL.revokeObjectURL(link.href), 1000)
}
</script>

<template>
  <div class="workspace" ref="panel" :aria-busy="busy">
    <div class="panel-header">
      <h2>{{ tab }} · 快照 #{{ snapshot.id }}</h2>
      <span v-if="data">{{ data.locked ? '已锁定' : '未锁定' }} · 复核版本 {{ data.revision }}</span>
      <el-button :loading="state.pending === 'load'" :disabled="busy" @click="actions.load">刷新复核记录</el-button>
    </div>
    <el-alert v-if="state.error" :title="state.error" type="error" :closable="false" show-icon />
    <el-alert v-if="state.message" :title="state.message" type="success" :closable="false" show-icon />
    <template v-if="data">
      <template v-if="tab === '复核与锁定'">
        <section class="surface">
          <h2>差异复核</h2>
          <p class="muted">凭证和复核意见独立留存。关闭差异需关联已经锁定、核平的更正快照，原始差额保持不变。</p>
          <p v-if="!data.items.length" class="empty">此快照暂无差异事项</p>
          <article v-for="item in data.items" :key="item.ref">
            <div class="panel-header">
              <strong v-if="differences.has(item.ref)">
                {{ differences.get(item.ref).order_record_id }} / {{ differences.get(item.ref).settlement_record_id }}
                · 差额 {{ signed(differences.get(item.ref).difference) }} {{ differences.get(item.ref).currency }}
              </strong>
              <span>明细 #{{ item.ref }} · {{ states[item.state] }} · {{ item.owner || '尚未认领' }}</span>
            </div>
            <p v-if="item.evidence">已有凭证 · {{ item.evidence }}</p>
            <p v-if="item.correction_id">关联更正快照 #{{ item.correction_id }}</p>
            <p v-if="item.reason">复核记录 · {{ item.reason }}</p>
            <PeriodInvestigation v-if="writer" :snapshot="snapshot" :identity="identity" :entry="item.ref"
              @denied="emit('denied',$event)" />
            <div v-if="writer && item.state !== 'closed'" class="steps">
              <el-button v-if="item.state === 'open'" type="primary" :disabled="busy"
                @click="post('claim',{ref:item.ref})">认领</el-button>
              <div v-if="['claimed','documented'].includes(item.state)" class="controls">
                <label>更正凭证
                  <input v-model="drafts[item.ref].evidence" placeholder="填写凭证编号和核对依据" :disabled="busy">
                </label>
                <el-button :disabled="busy || !drafts[item.ref].evidence.trim()" type="primary"
                  @click="post('evidence',{ref:item.ref,reason:drafts[item.ref].evidence})">保存凭证</el-button>
              </div>
              <div v-if="['documented','reviewed'].includes(item.state)" class="controls">
                <label v-if="item.state === 'documented'">更正快照
                  <select v-model="drafts[item.ref].correction_id" :disabled="busy">
                    <option :value="null" disabled>选择已锁定的更正快照</option>
                    <option v-for="other in corrections" :key="other.id" :value="other.id">
                      #{{ other.id }} · V{{ other.version }} · {{ other.cutoff }}
                    </option>
                  </select>
                </label>
                <label>{{ item.state === 'reviewed' ? '关闭说明' : '复核意见' }}
                  <input v-model="drafts[item.ref].reason" :disabled="busy" placeholder="填写核对结论">
                </label>
                <el-button type="primary" :disabled="busy || !drafts[item.ref].reason.trim() || !drafts[item.ref].correction_id"
                  @click="post(item.state === 'reviewed' ? 'close' : 'review',drafts[item.ref])">
                  {{ item.state === 'reviewed' ? '关闭差异' : '提交复核' }}
                </el-button>
              </div>
              <span v-if="item.state === 'documented' && !corrections.length" class="muted">
                尚无其他快照。生成并锁定更正版本后，请从历史快照回到原差异。
              </span>
            </div>
          </article>
        </section>
        <section class="surface">
          <h2>锁定账期</h2>
          <p>{{ snapshot.shop }} · {{ snapshot.period }} · V{{ snapshot.version }} · 规则 {{ snapshot.rule_version }}
            · {{ data.previous_id ? '关联上一锁定快照 #' + data.previous_id : '无上一锁定版本' }}</p>
          <p class="muted">锁定后不能再调整该快照的费用分摊。后续更正须创建关联快照并重新确认，原差异仍可补证复核。</p>
          <div class="controls" v-if="writer && !data.locked">
            <label><input type="checkbox" v-model="confirmed" :disabled="busy"> 我已核对账期、截点、规则与分摊，确认锁定此快照</label>
            <el-button :disabled="!confirmed || busy" type="primary"
              @click="post('lock',{confirm:confirmed,previous_id:data.previous_id})">确认锁定</el-button>
          </div>
        </section>
      </template>
      <template v-else-if="tab === '退款与分摊'">
        <section class="surface">
          <div class="panel-header">
            <h2>退款明细 · {{ refunds.length }} 条</h2>
            <div class="controls">
              <el-button v-for="(title,key) in {orders:'订单归属月',settlements:'退款发生月'}" :key="key"
                :aria-pressed="key === month" :type="key === month ? 'primary' : 'default'" @click="month = key">{{ title }}</el-button>
            </div>
          </div>
          <p class="muted">两种口径各自统计同一笔结算退款，不能相加。金额保留实际收扣方向。</p>
          <div v-for="row in refunds" :key="row.ref" class="board-row">
            <div><strong>{{ row.month || '归属待核对' }} · {{ row.order_no }} · #{{ row.ref }}</strong>
              <div class="muted">原交易月 {{ row.original_period || '未知' }} · 结算月 {{ row.settlement_period || '未知' }}</div>
            </div>
            <strong>{{ row.amount ?? '不可用' }} {{ row.currency }}</strong>
          </div>
        </section>
        <section class="surface">
          <h2>费用分摊</h2>
          <p class="muted">按币种核对原额与已分配、未分配金额。只记录有依据的手工分摊，不改变订单利润输入。</p>
          <div v-for="total in data.analysis.totals" :key="total.currency" class="totals">
            <strong>{{ total.currency }}</strong>
            <span>原额 {{ total.original ?? '未知' }}</span>
            <span>已分配 {{ total.allocated ?? '未知' }}</span>
            <span>未分配 {{ total.unallocated ?? '未知' }}</span>
          </div>
          <p v-if="!data.analysis.fees.length" class="empty">此快照暂无费用明细</p>
          <article v-for="fee in data.analysis.fees" :key="fee.ref">
            <div class="panel-header">
              <strong>{{ fee.fee_type }} · #{{ fee.ref }} · {{ fee.currency }}</strong>
              <span>原额 {{ fee.original ?? '未知' }} · 已分配 {{ fee.allocated ?? '未知' }} · 未分配 {{ fee.unallocated ?? '未知' }}</span>
            </div>
            <p>规则 {{ fee.rule || '未提供' }} · {{ fee.reason || '暂无说明' }}</p>
            <details>
              <summary>费用来源</summary>
              <PeriodSources :rows="sourceRows(snapshot,[fee.ref])" />
            </details>
            <div v-if="writer && !data.locked && fee.adjustable === true" class="controls">
              <label>分摊金额<input v-model="adjustments[fee.ref].amount" inputmode="decimal" placeholder="主单位" :disabled="busy"></label>
              <label>分摊依据<input v-model="adjustments[fee.ref].rule" :disabled="busy"></label>
              <label>调整理由<input v-model="adjustments[fee.ref].reason" :disabled="busy"></label>
              <el-button type="primary" :disabled="busy || !validAmount(adjustments[fee.ref].amount) ||
                !adjustments[fee.ref].rule.trim() || !adjustments[fee.ref].reason.trim()"
                @click="post('allocate',adjustments[fee.ref])">保存分摊</el-button>
            </div>
          </article>
        </section>
      </template>
      <template v-else>
        <section class="surface" v-if="writer">
          <h2>导出当前快照</h2>
          <p>{{ snapshot.shop }} · {{ snapshot.period }} · {{ snapshot.currency }} · 数据集 V{{ snapshot.version }} · 截点 {{ snapshot.cutoff }}</p>
          <div class="controls">
            <label>CSV 报表
              <select v-model="sheet" :disabled="busy">
                <option v-for="(label,key) in sheets" :key="key" :value="key">{{ label }}</option>
              </select>
            </label>
            <el-button :disabled="busy" @click="actions.download('csv',sheet,save)">下载 CSV</el-button>
            <el-button type="primary" :disabled="busy" @click="actions.download('xlsx',null,save)">下载 Excel</el-button>
            <span class="muted">Excel 工作簿含全部五张报表。</span>
          </div>
        </section>
        <section class="surface">
          <h2>操作历史</h2>
          <div v-for="(event,i) in data.events" :key="i" class="board-row">
            <div>
              <strong>{{ labels[event.action] || event.action }} · {{ event.actor }}</strong>
              <span v-if="event.ref"> · 明细 #{{ event.ref }}</span>
              <div v-if="event.action === 'allocate'">
                分摊金额 {{ event.amount ?? '未提供' }} {{ data.analysis.fees.find(fee => fee.ref === event.ref)?.currency }}
                · 规则 {{ event.rule || '未提供' }}
              </div>
              <div>{{ event.reason }}</div>
            </div>
            <time class="muted">{{ event.time }}</time>
          </div>
          <p v-if="!data.events.length" class="empty">暂无操作记录</p>
        </section>
      </template>
    </template>
  </div>
</template>

<style scoped>
article { padding: 14px 0; border-top: 1px solid var(--rule); }
.controls, .totals { display: flex; flex-wrap: wrap; align-items: center; gap: 10px; }
article .controls, .steps, .totals { margin-top: 12px; }
.controls .el-button { margin: 0; }
.totals { padding: 12px; border-radius: 8px; background: #edf7f5; justify-content: space-between; }
label { max-width: 100%; font-size: 13px; color: var(--muted); }
input, select { padding: 7px; border: 1px solid #b3c4c9; color: var(--ink); background: white;
  font: inherit; border-radius: 5px; box-sizing: border-box; max-width: 100%; }
summary { color: var(--el-color-primary); cursor: pointer; }
</style>
