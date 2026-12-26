<script setup>
import { computed } from 'vue'
import { deductionTables } from '../records'

const props = defineProps({ result: { type: Object, required: true } })
const conversion = computed(() => props.result.cost_conversion)
const tables = computed(() => deductionTables(props.result))
const reasons = computed(() => [...new Set([
  ...props.result.stop_reasons || [], ...props.result.missing, ...props.result.required_items || [],
])])

function amount(value, currency) {
  return value == null ? '不可用' : [value, currency].filter(Boolean).join(' ')
}
</script>

<template>
  <section class="result" aria-label="复算结果">
    <p v-if="result.rule_version" class="muted">规则 {{ result.rule_version }} · {{ result.confidence }} · 仅供复核</p>
    <el-alert v-if="reasons.length" :title="reasons.join('、')" type="warning" :closable="false" show-icon />
    <dl class="figures">
      <div><dt>净销售</dt><dd>{{ amount(result.net_sales, result.currency || 'USD') }}</dd></div>
      <div><dt>贡献利润</dt><dd>{{ amount(result.contribution_profit, result.currency || 'USD') }}</dd></div>
      <div><dt>贡献率</dt><dd>{{ result.contribution_rate ?? '不可用' }}</dd></div>
    </dl>
    <p v-if="conversion">
      商品成本 {{ amount(conversion.original_amount, conversion.original_currency) }}
      <template v-if="!conversion.native_usd"> · 折算 {{ amount(conversion.usd_cost, 'USD') }}</template>
      <small v-if="conversion.metadata" class="muted">
        · 1 USD = {{ conversion.metadata.rate }} CNY · {{ conversion.metadata.source }} · {{ conversion.metadata.date }}
      </small>
    </p>
    <p v-for="note in result.notes" :key="note" class="muted">{{ note }}</p>
    <h3>四类口径</h3>
    <div v-for="scope in result.scopes" :key="scope.label" class="scope">
      <div><strong>{{ scope.label }}</strong><p>{{ amount(scope.value, scope.currency) }}</p></div>
      <div>
        {{ scope.formula }}
        <div class="muted">{{ scope.definition }}</div>
        <div v-if="scope.evidence_sources?.length" class="muted">依据 · {{ scope.evidence_sources.join('、') }}</div>
        <div v-if="scope.reasons.length" class="explanation">{{ scope.reasons.join('、') }}</div>
      </div>
    </div>
    <h3>扣费范围表</h3>
    <p v-if="!tables.length" class="muted">数据不足，暂无扣费范围表。</p>
    <details v-for="(table, i) in tables" :key="table.title" :open="i === 0">
      <summary>{{ table.title }}</summary>
      <table>
        <thead><tr><th>项目</th><th>状态</th><th>金额</th><th>依据及说明</th></tr></thead>
        <tbody>
          <tr v-for="item in table.items" :key="item.field">
            <td>{{ item.field }}</td><td>{{ item.status }}</td>
            <td>{{ amount(item.amount, item.currency) }}</td>
            <td>{{ [item.source, item.note].filter(Boolean).join(' · ') || '—' }}</td>
          </tr>
        </tbody>
      </table>
    </details>
    <p class="muted">{{ result.scope_note }}</p>
  </section>
</template>

<style scoped>
.result { font-size: 14px; line-height: 1.55; font-variant-numeric: tabular-nums; overflow-wrap: anywhere; }
.figures { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 190px), 1fr)); gap: 14px;
  background: #edf7f5; border-radius: 8px; padding: 18px; color: #14534f; }
dd { margin: 4px 0 0; font-size: 22px; font-weight: 600; }
.scope { display: grid; grid-template-columns: minmax(140px, 24%) 1fr; gap: 10px; padding: 12px 0; border-top: 1px solid var(--rule); }
.scope p { margin: 4px 0 0; color: var(--el-color-primary); }
.explanation { color: #885309; }
h3 { margin: 24px 0 10px; font-size: 16px; }
summary { cursor: pointer; font-weight: 600; color: var(--el-color-primary); padding: 8px 0; }
table { width: 100%; text-align: left; border-collapse: collapse; }
th, td { padding: 9px 6px; border-bottom: 1px solid var(--rule); }
th { background: #f3f6f7; }
th:nth-child(2) { min-width: 2em; }
@media (max-width: 600px) { .scope { grid-template-columns: 1fr; } }
</style>
