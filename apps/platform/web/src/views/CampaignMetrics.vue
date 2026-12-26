<script setup>
import { computed, ref } from 'vue'
import { levels, references } from '../campaign'

const props = defineProps({ report:Object, group:Object, links:Object })
const metrics = { acos:'ACOS', roas:'ROAS', tacos:'TACOS', spend:'花费', sales:'归因销售', orders:'归因订单',
  impressions:'曝光', clicks:'点击', ctr:'点击率 CTR', cpc:'点击成本 CPC', cvr:'转化率 CVR' }
const level = ref('')
const detail = ref(null)
const linked = computed(() => references(props.links, props.group, props.report))
const rows = computed(() => props.group.drill.filter(d => !level.value || d.level===level.value))
const original = computed(() => props.report.rows.map((row,i) => ({...row, line:i+1}))
  .filter(row => !detail.value || detail.value.refs.includes(row.line)))
</script>

<template>
  <div v-if="report.blocked.length" class="m-note">
    <strong>未计入的明细 · {{ report.blocked.length }} 行</strong>
    <p v-for="item in report.blocked" :key="item.line">第 {{ item.line }} 行 · {{ item.reason }}</p>
  </div>
  <template v-if="group">
    <div class="c-grid c-stats">
      <span v-for="(title,key) in metrics" :key="key">{{ title }}<b>{{ group[key] ?? '不可计算' }}</b></span>
    </div>
    <p>{{ group.mature ? '归因已成熟' : '归因未成熟' }} · {{ group.currency }} · {{ group.window }} 天窗 · 来源行 {{ group.refs.join('、') }}</p>
    <p v-for="note in group.notes" :key="note" class="muted">{{ note }}</p>
    <details><summary>合计口径与错误行均值对照</summary>
      <p>{{ group.row_mean_note }}</p>
      <div class="c-scroll"><table>
        <thead><tr><th>指标</th><th>原值合计后计算</th><th>错误行均值</th><th>原值差（合计减均值）</th></tr></thead>
        <tbody><tr v-for="item in group.comparison" :key="item.metric">
          <th>{{ metrics[item.metric] }}</th><td>{{ item.aggregate ?? '不可计算' }}</td>
          <td>{{ item.row_mean ?? '不可计算' }}</td><td>{{ item.difference ?? '不可计算' }}</td>
        </tr></tbody>
      </table></div>
    </details>
    <h3>层级下钻</h3>
    <div class="m-line">
      <label>查看层级<select v-model="level" @change="detail=null">
        <option value="">全部层级</option>
        <option v-for="(name,key) in levels" :key="key" :value="key">{{ name }}</option>
      </select></label>
      <span class="muted">各层级分别汇总，不能跨层相加。选择明细查看对应原始行。</span>
    </div>
    <div v-if="rows.length" class="c-scroll"><table>
      <thead><tr><th>层级</th><th>路径与风险提示</th><th v-for="(name,key) in metrics" :key="key">{{ name }}</th></tr></thead>
      <tbody><tr v-for="(row,i) in rows" :key="i">
        <th>{{ levels[row.level] }}</th>
        <td class="c-path"><button type="button" :aria-pressed="row===detail" @click="detail=row">{{ row.label }}</button>
          <p v-for="note in row.notes" :key="note">{{ note }}</p></td>
        <td v-for="(_,key) in metrics" :key="key">{{ row[key] ?? '不可计算' }}</td>
      </tr></tbody>
    </table></div>
    <p v-else class="muted">此层级缺少可核对的明细。</p>
  </template>
  <p v-if="detail" class="m-line">{{ detail.label }}<button type="button" @click="detail=null">查看全部原始行</button></p>
  <details :open="!!detail || !group"><summary>原始报表 · {{ original.length }} 行</summary>
    <div class="c-scroll"><table>
      <thead><tr><th>行号</th><th>日期</th><th>活动</th><th>广告组</th><th>关键词</th><th>搜索词</th><th>SKU</th>
        <th>币种</th><th>窗口（天）</th><th>曝光</th><th>点击</th><th>归因订单</th><th>花费</th><th>归因销售</th><th>总销售</th></tr></thead>
      <tbody><tr v-for="r in original" :key="r.line">
        <td>{{ r.line }}</td><td>{{ r.date || '缺失' }}</td><td>{{ r.campaign || '缺失' }}</td>
        <td>{{ r.group || '缺失' }}</td><td>{{ r.keyword || '缺失' }}</td><td>{{ r.term || '缺失' }}</td>
        <td>{{ r.sku || '缺失' }}</td><td>{{ r.currency || '缺失' }}</td><td>{{ r.window ?? '缺失' }}</td>
        <td>{{ r.impressions }}</td><td>{{ r.clicks }}</td><td>{{ r.orders }}</td>
        <td>{{ r.spend }}</td><td>{{ r.sales }}</td><td>{{ r.total_sales || '缺失' }}</td>
      </tr></tbody>
    </table></div>
  </details>
  <template v-if="group">
    <h3>利润与库存联查 · {{ group.sku || '无唯一 SKU' }}</h3>
    <p v-for="p in linked.profits" :key="p.snapshot_id">
      快照 #{{ p.snapshot_id }} · {{ p.period }} · 截点 {{ p.cutoff }} · {{ p.currency }}
      净销售 {{ p.net_sales ?? '缺失' }} · 贡献利润 {{ p.contribution_profit ?? '缺失' }}
    </p>
    <p v-if="!linked.profits.length" class="muted">未找到同 SKU、同币种、同完整账月的授权利润快照。</p>
    <p v-for="p in linked.inventory" :key="p.plan_id">
      计划 #{{ p.plan_id }} · {{ p.as_of }} · FBA 可售 {{ p.available ?? '缺失' }} · {{ p.source }}
    </p>
    <p v-if="!linked.inventory.length" class="muted">未找到同 SKU、报表结束日的授权库存。</p>
  </template>
</template>
