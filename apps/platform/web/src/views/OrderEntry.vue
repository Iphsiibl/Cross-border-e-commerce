<script setup>
import { computed, onBeforeUnmount, reactive } from 'vue'
import { api } from '../api'
import {
  cancelRequests, hasPreview, openRecord, panel, searchHistory, startEntry, submitEntry,
} from '../records'
import RecordResult from './RecordResult.vue'

const props = defineProps({ kind: String, shop: String, actions: Array, initial: Object })
defineEmits(['close'])
const state = reactive(panel(props.shop, props.actions))
const record = computed(() => state.record)
const event = computed(() => record.value?.event)
const previewed = computed(() => hasPreview(state))
const titles = { entry: '单笔利润桥', history: '历史与审计', detail: '复算记录' }
const groups = [
  ['订单信息', [
    ['order_id', '订单号'], ['sku', 'SKU'], ['as_of', '观察日', 'date'], ['source_id', '来源记录号（保存必填）'],
  ]],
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

if (props.initial.mode === 'entry') startEntry(state, props.kind)
else if (props.initial.mode === 'detail') openRecord(state, api, props.initial.id)
else searchHistory(state, api)
onBeforeUnmount(() => cancelRequests(state))
</script>

<template>
  <section class="surface entry-panel" :aria-busy="state.pending">
    <header class="panel-header">
      <h2>{{ titles[state.mode] }} · {{ shop || '未选择店铺' }}</h2>
      <div>
        <el-button v-if="state.mode !== 'history'" :disabled="state.pending || !shop"
          @click="searchHistory(state, api)">历史与审计</el-button>
        <el-button :disabled="state.pending" @click="$emit('close')">返回工作台</el-button>
      </div>
    </header>
    <template v-if="state.mode === 'history'">
      <el-form label-position="top" :disabled="state.pending" @submit.prevent="searchHistory(state, api)">
        <div class="filters">
          <el-form-item label="订单号"><el-input v-model.trim="state.filters.order_id" clearable /></el-form-item>
          <el-form-item label="观察日"><el-input v-model="state.filters.as_of" type="date" /></el-form-item>
          <el-form-item label="状态">
            <el-select v-model="state.filters.status" clearable placeholder="全部状态">
              <el-option label="已保存" value="已保存" /><el-option label="待补" value="待补" />
            </el-select>
          </el-form-item>
          <el-form-item><el-button type="primary" native-type="submit">查询</el-button></el-form-item>
        </div>
      </el-form>
      <p v-if="state.total != null" class="muted">{{ state.total ? '共 ' + state.total + ' 条记录' : '暂无符合条件的记录' }}</p>
      <button v-for="row in state.items" :key="row.id" class="board-row" @click="openRecord(state, api, row.id)">
        <span><strong>{{ row.order_id }}</strong> · {{ row.sku }} · {{ row.as_of }}</span>
        <span>#{{ row.id }} · 版本 {{ row.version }} · {{ row.status }}</span>
        <small class="muted">{{ row.event?.actor }} · {{ row.time }}</small>
        查看详情
      </button>
    </template>
    <template v-else-if="state.mode === 'entry'">
      <div class="entry-actions">
        <span v-if="state.editing">修订 #{{ state.editing.id }} · 版本 {{ state.editing.version }}，原版将保留</span>
        <template v-else>
          <span class="muted">预览不保存，离开页面将清空输入。</span>
          <el-button v-if="kind === 'demo'" :disabled="state.pending" plain type="primary"
            @click="startEntry(state, kind, true)">载入合成样例 O1</el-button>
          <el-button text :disabled="state.pending" @click="startEntry(state, kind)">清空</el-button>
        </template>
      </div>
      <el-alert v-if="!state.canCalculate" type="info" :closable="false"
        :title="kind === 'demo' ? '可载入样例查看。切换到有店铺授权的演示测试身份或财务身份后可预览和保存。' : '请使用已获店铺授权的财务身份预览和保存。'" />
      <el-form label-position="top" :disabled="state.pending || !state.canCalculate" @submit.prevent="submitEntry(state, api, false)">
        <fieldset v-for="[title, fields] in groups" :key="title">
          <legend>{{ title }}</legend>
          <div class="entry-fields">
            <el-form-item v-for="[key, label, type] in fields" :key="key" :label="label">
              <el-select v-if="key === 'cost_currency'" v-model="state.inputs[key]" clearable placeholder="选择币种">
                <el-option value="CNY" label="CNY" />
                <el-option value="USD" label="USD" />
              </el-select>
              <el-input v-else v-model="state.inputs[key]" :type="type || 'text'" :name="key"
                :readonly="key === 'source_id' && !!state.editing" autocomplete="off" />
            </el-form-item>
          </div>
        </fieldset>
        <div v-if="state.canCalculate" class="entry-actions">
          <el-button native-type="submit" :type="previewed ? 'default' : 'primary'">预览复算</el-button>
          <el-button v-if="state.canSave" type="primary" :disabled="!previewed || state.pending"
            @click="submitEntry(state, api, true)">{{ state.editing ? '保存新版本' : '保存记录' }}</el-button>
          <span v-if="previewed" class="muted">保存状态 · {{ state.result.record_status }}</span>
          <span v-else-if="state.result" class="muted">输入已修改，请重新预览。</span>
        </div>
      </el-form>
    </template>
    <p v-if="state.pending" role="status" class="muted">正在处理…</p>
    <div v-if="state.error" role="alert" class="entry-actions">
      <el-alert type="error" :title="state.error" :closable="false" />
      <el-button v-if="state.reloadId" type="primary" @click="openRecord(state, api, state.reloadId)">读取当前版本</el-button>
    </div>
    <el-alert v-if="state.message" type="success" :title="state.message" :closable="false" />
    <RecordResult v-if="previewed" :result="state.result" />
    <article v-if="record">
      <div class="panel-header">
        <h3>#{{ record.id }} · {{ record.order_id }} · 版本 {{ record.version }} · {{ record.status }}</h3>
        <div>
          <el-button v-if="record.previous_id" @click="openRecord(state, api, record.previous_id)">查看前版 #{{ record.previous_id }}</el-button>
          <el-button v-if="state.canSave" type="primary" @click="startEntry(state, kind, false, record)">修订并复算</el-button>
        </div>
      </div>
      <p class="muted">{{ record.workspace }} · {{ record.source }} · {{ record.sku }} · 观察日 {{ record.as_of }}</p>
      <div v-if="event" class="audit">
        <strong>审计事件</strong> · {{ event.action }} · 版本 {{ event.version }} · {{ event.success ? '成功' : '拒绝' }} · {{ event.reason }}
        <div class="muted">实际操作者 {{ event.actor }} · 当前身份 {{ event.username }} · {{ event.time }}</div>
      </div>
      <details>
        <summary>原始输入与历史汇率</summary>
        <dl v-for="[title, fields] in groups" :key="title" class="entry-fields">
          <div v-for="[key, label] in fields" :key="key">
            <dt class="muted">{{ label }}</dt><dd>{{ record.inputs[key] || '未提供' }}</dd>
          </div>
        </dl>
      </details>
      <RecordResult :result="record.result" />
    </article>
  </section>
</template>

<style scoped>
.entry-actions { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; margin: 14px 0 24px; }
.entry-actions .muted { margin-right: auto; }
.entry-actions .el-button { margin-left: 0; }
fieldset { padding: 0; border: 0; margin: 0; min-width: 0; }
legend { font-size: 15px; font-weight: 600; padding: 0 0 12px; }
.entry-panel { overflow-wrap: anywhere; }
.entry-fields, .filters { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 170px), 1fr)); gap: 8px 18px; }
.filters { align-items: end; margin-top: 18px; }
.entry-panel .el-alert { margin: 12px 0; }
.audit { margin: 14px 0; padding: 12px 14px; font-size: 14px; line-height: 1.7; background: #f3f6f7; }
summary { cursor: pointer; font-weight: 600; color: var(--el-color-primary); font-size: 14px; }
dd { margin: 2px 0; font-size: 14px; }
</style>
