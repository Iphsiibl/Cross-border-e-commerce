<script setup>
import { ref } from 'vue'
import { orderDraft } from '../workbench'

const props = defineProps({ kind: String, shop: String })
defineEmits(['close'])
const form = ref(orderDraft(props.kind))
const groups = [
  ['订单信息', [['order_id', '订单号'], ['sku', 'SKU'], ['as_of', '观察日', 'date']]],
  ['销售与收款 · USD', [
    ['sales', '标价销售'], ['discount', '折扣'], ['refund', '退款'], ['received', '已收款'],
  ]],
  ['成本与费用', [
    ['cost', '商品成本'], ['cost_currency', '成本币种'],
    ['platform_fee', '平台费 · USD'], ['fulfillment_fee', '履约费 · USD'], ['ad_fee', '广告费 · USD'],
  ]],
  ['历史汇率', [
    ['rate', '1 USD 可兑换的 CNY'], ['rate_date', '适用日', 'date'],
    ['rate_source', '来源'], ['rate_version', '版本'],
  ]],
]
</script>

<template>
  <section class="surface entry-panel">
    <header class="panel-header">
      <h2>单笔利润桥</h2>
      <el-button @click="$emit('close')">返回工作台</el-button>
    </header>
    <div class="entry-actions">
      <span class="muted">{{ shop || '未选择店铺' }} · 当前仅录入，离开页面将清空内容</span>
      <el-button v-if="kind === 'demo'" plain type="primary" @click="form = orderDraft(kind, true)">
        载入合成样例 O1
      </el-button>
      <el-button text @click="form = orderDraft(kind)">清空</el-button>
    </div>
    <el-form label-position="top" @submit.prevent>
      <fieldset v-for="[title, fields] in groups" :key="title">
        <legend>{{ title }}</legend>
        <div class="entry-fields">
          <el-form-item v-for="[key, label, type] in fields" :key="key" :label="label">
            <el-select v-if="key === 'cost_currency'" v-model="form[key]" clearable placeholder="选择币种">
              <el-option value="CNY" label="CNY" />
              <el-option value="USD" label="USD" />
            </el-select>
            <el-input v-else v-model="form[key]" :type="type || 'text'" :name="key" autocomplete="off" />
          </el-form-item>
        </div>
      </fieldset>
    </el-form>
  </section>
</template>

<style scoped>
.entry-actions { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; margin: 14px 0 24px; }
.entry-actions .muted { margin-right: auto; }
.entry-actions .el-button { margin-left: 0; }
fieldset { padding: 0; border: 0; margin: 0; min-width: 0; }
legend { font-size: 15px; font-weight: 600; padding: 0 0 12px; }
.entry-fields { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 196px), 1fr)); gap: 0 18px; }
</style>
