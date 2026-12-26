<script setup>
import { ref } from 'vue'
import { newReport, newRow, readReport } from '../campaign'
import MarketInput from './MarketInput.vue'

const props = defineProps({ book:Object, busy:Boolean })
const emit = defineEmits(['save'])
const form = ref(newReport(props.book.shop))
const samples = { report:'载入基准样例', after:'载入观察期样例', linked_report:'载入联查样例' }
const dimensions = { campaign:'活动', group:'广告组', keyword:'关键词', term:'搜索词', sku:'SKU' }
const counts = { impressions:'曝光', clicks:'点击', orders:'归因订单' }
const amounts = { spend:'花费', sales:'归因销售', total_sales:'同范围总销售（可选）' }

function save() {
  if (props.busy || !form.value.rows.length) return
  const rows = form.value.rows.map(row => ({ ...row, window:row.window || null, total_sales:row.total_sales || null }))
  emit('save', { ...form.value, rows })
}
</script>

<template>
  <section class="surface">
    <h3>导入广告报表 · {{ book.shop }}</h3>
    <p class="muted">只录入已获授权的报表。按站点日期逐行填写，金额使用主单位，最多两位小数。总销售须逐行独立，不能重复填写整店总额。</p>
    <form @submit.prevent="save">
      <MarketInput :book="book" :busy="busy" :parse="text => readReport(book.shop,text)"
                   :template-data="form" :samples="samples" @load="form=$event">
        <div class="c-grid">
          <label>来源<input required v-model="form.source" placeholder="报表名和版本"></label>
          <label>报表开始<input type="date" required v-model="form.start"></label>
          <label>报表结束<input type="date" required :min="form.start" v-model="form.end"></label>
          <label>数据截点（已结束日）<input type="date" required :min="form.end" v-model="form.cutoff"></label>
        </div>
        <p class="muted">不确定的维度留空。缺少活动、日期、归因窗或币种的明细会单独列出，供核对。</p>
        <div v-for="(row,i) in form.rows" :key="i" class="c-row">
          <div class="m-line"><strong>明细 {{ i+1 }}</strong>
            <button type="button" @click="form.rows.splice(i+1,0,{...row})">复制一行</button>
            <button type="button" :disabled="form.rows.length===1" @click="form.rows.splice(i,1)">移除本行</button>
          </div>
          <div class="c-grid">
            <label v-for="(label,key) in dimensions" :key="key">{{ label }}<input v-model="row[key]"></label>
            <label>业务日期<input type="date" v-model="row.date"></label>
            <label>币种<input v-model="row.currency" pattern="[A-Z]{3}" placeholder="USD"></label>
            <label>归因窗口<select v-model="row.window">
              <option :value="null">未知</option>
              <option v-for="days in [7,14]" :key="days" :value="days">{{ days }} 天</option>
              <option v-if="row.window && ![7,14].includes(row.window)" :value="row.window">{{ row.window }} 天（待核对）</option>
            </select></label>
            <label v-for="(label,key) in counts" :key="key">{{ label }}
              <input required type="number" min="0" step="1" v-model="row[key]">
            </label>
            <label v-for="(label,key) in amounts" :key="key">{{ label }}
              <input :required="key!=='total_sales'" inputmode="decimal" v-model="row[key]">
            </label>
          </div>
        </div>
        <div class="m-line">
          <button type="button" @click="form.rows.push(newRow(book.shop))">新增明细</button>
          <button type="submit" class="primary" :disabled="!form.rows.length">保存并分析</button>
        </div>
      </MarketInput>
    </form>
  </section>
</template>
