<script setup>
import { computed, ref } from 'vue'
import { pageRows, signed, sourceRows } from '../period'
import PeriodSources from './PeriodSources.vue'

const props = defineProps({ snapshot: Object })
const data = computed(() => props.snapshot.settlement)
const tabs = { differences: '非零差异', matched: '已匹配', unmatched: '未匹配' }
const tab = ref(data.value.differences.length ? 'differences' : data.value.unmatched.length ? 'unmatched' : 'matched')
const page = ref(1)
const rows = computed(() => data.value[tab.value])
const sides = { order: '预期', expected: '预期', settlement: '实际', actual: '实际' }

function change(next) {
  tab.value = next
  page.value = 1
}
</script>

<template>
  <section class="surface">
    <div class="panel-header">
      <h2>结算明细 · {{ data.status }}</h2>
      <span class="muted">收为正，扣为负。差额为实际净额减预期净额。</span>
    </div>
    <div v-for="total in data.totals" :key="total.currency" class="totals">
      <strong>{{ total.currency || '币种缺失' }}</strong>
      <span>预期净额 <b>{{ total.expected ?? '不可用' }}</b></span>
      <span>实际净额 <b>{{ total.actual ?? '不可用' }}</b></span>
      <span>差额 <b>{{ signed(total.difference) }}</b></span>
    </div>
    <p v-if="data.expanded.length" class="warning">多行订单 · {{ data.expanded.join('、') }}。请按共同明细号核对，避免重复计入。</p>
    <div class="tabs">
      <el-button v-for="(label,key) in tabs" :key="key" :type="tab === key ? 'primary' : 'default'"
        :aria-pressed="tab === key" plain @click="change(key)">{{ label }} {{ data[key].length }}</el-button>
    </div>
    <div v-if="!rows.length" class="empty">暂无{{ tabs[tab] }}明细</div>
    <article v-for="(row,i) in pageRows(rows,page)" :key="tab + '-' + page + '-' + i">
      <div class="panel-header">
        <strong>{{ row.order_no || '缺少订单号' }} · {{ row.detail_id || '缺少共同明细号' }} · {{ row.currency || '币种缺失' }}</strong>
        <span v-if="tab !== 'unmatched'">{{ row.transaction_type }} · {{ row.period }}</span>
      </div>
      <p v-if="tab === 'unmatched'" class="warning">
        {{ sides[row.side] || row.side }} · {{ row.record_id }} · {{ row.reason }}
      </p>
      <template v-else>
        <p>预期 {{ row.order_record_id }}　{{ row.expected ?? '不可用' }} · 实际 {{ row.settlement_record_id }}　{{ row.actual ?? '不可用' }}
          · 差额 <strong>{{ signed(row.difference) }}</strong></p>
        <p>预期费率版本 {{ row.order_rate_version || '缺失' }} · 实际费率版本 {{ row.settlement_rate_version || '缺失' }}
          · 适用版本 {{ row.rate_version || '待核对' }}</p>
        <p v-if="row.pending_review" class="warning">费率或依据待核对，暂不认定原因。</p>
        <template v-if="tab === 'differences'">
          <p>待验证假设　{{ row.hypothesis || '暂无' }}</p>
          <p>下一步取证　{{ row.next_step || '待补证' }}</p>
        </template>
      </template>
      <p v-if="row.original_period || row.settlement_period" class="muted">
        原交易周期 {{ row.original_period || '未提供' }} · 结算周期 {{ row.settlement_period || '未提供' }}
      </p>
      <details>
        <summary>追溯原文件行 · {{ row.refs.length }} 条</summary>
        <PeriodSources :rows="sourceRows(snapshot,row.refs)" />
      </details>
    </article>
    <el-pagination v-if="rows.length > 10" v-model:current-page="page" :total="rows.length" :page-size="10"
      layout="prev, pager, next" :pager-count="5" />
  </section>
</template>

<style scoped>
.tabs, .totals { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; margin: 14px 0; }
.tabs .el-button { margin: 0; }
.totals { justify-content: space-between; background: #edf7f5; border-radius: 8px; padding: 14px; }
.totals b { font-size: 18px; margin-left: 6px; }
.warning { color: #a23a17; }
article { border-top: 1px solid var(--rule); padding: 14px 0; }
p { margin: 8px 0; }
summary { color: var(--el-color-primary); cursor: pointer; }
.el-pagination { overflow-x: auto; }
</style>
