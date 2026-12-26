<script setup>
import { computed, ref } from 'vue'
import { ordersFor, sourceRows } from '../period'
import RecordResult from './RecordResult.vue'
import PeriodSources from './PeriodSources.vue'

const props = defineProps({ snapshot: Object })
const profit = computed(() => props.snapshot.profit)
const selected = ref(null)
const orders = computed(() => selected.value ? ordersFor(profit.value, selected.value) : [])
</script>

<template>
  <section class="surface">
    <h2>订单利润 · {{ snapshot.period }} · {{ snapshot.shop }}</h2>
    <p class="muted">贡献率按可算订单的利润与净销售合计计算。贡献利润不等于全部净利润，未知费用不按零计。</p>
    <p v-if="!profit.groups.length" class="empty">本期没有可汇总的订单</p>
    <article v-for="group in profit.groups" :key="group.currency">
      <div class="panel-header">
        <strong :class="{ warning: group.partial }">
          {{ group.currency || '币种缺失' }} · {{ group.partial ? '可算小计' : '合计' }}
        </strong>
        <span>可算 {{ group.computed }} 笔 · 排除 {{ group.excluded }} 笔</span>
      </div>
      <dl>
        <div><dt>净销售</dt><dd>{{ group.net_sales ?? '不可用' }}</dd></div>
        <div><dt>贡献利润</dt><dd>{{ group.contribution_profit ?? '不可用' }}</dd></div>
        <div><dt>贡献率</dt><dd>{{ group.contribution_rate ?? '不可用' }}</dd></div>
      </dl>
    </article>
    <h2>SKU 明细</h2>
    <div v-for="(sku,index) in profit.skus" :key="index">
      <button class="board-row" :aria-expanded="selected === sku" @click="selected = selected === sku ? null : sku">
        <span>
          <strong>{{ sku.sku || '缺少 SKU' }}</strong> · {{ sku.currency || '币种缺失' }}
          · {{ sku.partial ? '可算小计' : '合计' }} · 可算 {{ sku.computed }} / 排除 {{ sku.excluded }}
        </span>
        <span>净销售 {{ sku.net_sales ?? '不可用' }} · 贡献利润 {{ sku.contribution_profit ?? '不可用' }}
          · 贡献率 {{ sku.contribution_rate ?? '不可用' }}　{{ selected === sku ? '收起' : '查看订单' }}</span>
      </button>
      <div v-if="selected === sku" class="orders">
        <article v-for="(order,i) in orders" :key="i">
          <h2>{{ order.order_no || '缺少订单号' }} · 行 {{ order.line_no || '未提供' }} · {{ order.computed ? '可算' : '未计入' }}</h2>
          <div v-if="order.rate">
            历史汇率 · 1 USD = {{ order.rate.rate }} CNY · {{ order.rate.rate_date }} ·
            {{ order.rate.rate_source }} · {{ order.rate.rate_version }}
          </div>
          <div v-if="!order.erp_comparison" class="muted">未提供 ERP 对照</div>
          <RecordResult :result="order" />
          <details>
            <summary>追溯原文件行 · {{ order.refs.length }} 条</summary>
            <PeriodSources :rows="sourceRows(snapshot, order.refs)" />
          </details>
        </article>
      </div>
    </div>
    <template v-if="profit.unallocated.length">
      <h2>未分配费用 · {{ profit.unallocated.length }} 条</h2>
      <article v-for="fee in profit.unallocated" :key="fee.id">
        <span class="warning">{{ fee.reason }}</span>
        <PeriodSources :rows="sourceRows(snapshot,[fee.id])" />
      </article>
    </template>
  </section>
</template>

<style scoped>
article { padding: 12px 0; }
dl { display: grid; grid-template-columns: repeat(auto-fit,minmax(min(100%,180px),1fr)); gap: 10px;
  margin: 10px 0; background: #123d45; color: white; border-radius: 9px; padding: 18px; }
dt { font-size: 13px; color: #c5ddd9; }
dd { margin: 4px 0 0; font-size: 24px; font-weight: 600; }
.orders { padding: 0 14px; margin-bottom: 12px; border-left: 3px solid #7db8af; }
.warning { color: #a23a17; }
summary { color: var(--el-color-primary); cursor: pointer; }
</style>
