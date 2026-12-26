<script setup>
import { computed, ref } from 'vue'
import { depots, hasRole, planStates } from '../supply'
import SupplyInput from './SupplyInput.vue'

const props = defineProps({ book:Object, plan:Object, pricing:Boolean, busy:Boolean })
const emit = defineEmits(['act', 'open', 'next'])
const supplier = ref('')
const reason = ref('')
const key = ref('')
const planner = computed(() => hasRole(props.book,'planner'))
const buyer = computed(() => hasRole(props.book,'buyer'))
const complete = computed(() => Object.keys(depots).every(k => props.book.warehouses.includes(k)))
const comparable = computed(() => props.book.state.plans.filter(p => p.sku === props.plan.sku))
const canQuote = computed(() => buyer.value && (['calculated','quoted'].includes(props.plan.status) ||
  props.plan.stop_reason === 'no_compliant_supplier'))
const existing = computed(() => (props.book.state.purchases || []).find(p =>
  comparable.value.some(plan => plan.id===p.plan_id && plan.as_of===props.plan.as_of &&
    plan.warehouse===props.plan.warehouse) && p.status!=='rejected'))
function send(action, data) {
  if (!props.busy && complete.value) emit('act', action, data)
}
</script>

<template>
  <p v-if="!complete" class="surface">复算和比较需要国内仓、海外仓及 FBA 三仓授权，请联系管理员。</p>
  <template v-else>
    <section v-if="plan" class="surface">
      <div class="panel-header"><h2>{{ plan.sku }} · {{ planStates[plan.status] }}</h2>
        <button v-if="!pricing" type="button" @click="emit('next')">查看报价与复核 →</button>
      </div>
      <div class="muted">#{{ plan.id }} · {{ plan.key }} · {{ plan.as_of }} · {{ plan.source }} · {{ depots[plan.warehouse] }} · {{ plan.unit }}</div>
      <div class="s-stats">
        <div>目标库存<b>{{ plan.target_stock ?? '—' }}</b></div>
        <div>有效在途<b>{{ plan.effective_transit ?? '—' }}</b></div>
        <div>净缺口<b>{{ plan.net_gap ?? '—' }}</b></div>
        <div>建议补货<b>{{ plan.qty ?? '—' }}</b></div>
        <div>金额 · {{ plan.currency }}<b>{{ plan.amount ?? '—' }}</b></div>
      </div>
      <p :class="{'s-note':plan.stop_reason || plan.status==='paused' || plan.status==='stopped'}">
        {{ plan.message }} <span v-if="plan.stop_reason">（{{ plan.stop_reason }}）</span>
      </p>
      <p v-if="plan.erp">模拟 ERP 建议 {{ plan.erp.quantity_sug_purchase }} {{ plan.erp.unit }} · {{ plan.erp.store }}
        · {{ plan.erp.sku }} · {{ plan.erp.observation_date }} · {{ plan.erp.window_days }} 天 · {{ plan.erp.inventory_scope }}</p>
      <p v-else class="muted">无 ERP 对照，数量仅来自本地复算。</p>
      <template v-if="!pricing">
        <h3>库存快照 · {{ plan.unit }}</h3>
        <div class="s-scroll"><table>
          <thead><tr><th>仓别</th><th>可用</th><th>在途</th><th>锁定</th><th>待检</th></tr></thead>
          <tbody><tr v-for="(row,k) in plan.stock" :key="k">
            <td>{{ depots[k] }}</td><td>{{ row.available }}</td><td>{{ row.transit }}</td>
            <td>{{ row.locked }}</td><td>{{ row.pending }}</td>
          </tr></tbody>
        </table></div>
        <p v-if="plan.window_days">采用 {{ plan.window_days }} 天窗口 · {{ plan.window_start }} 至 {{ plan.window_end }} · 净销量 {{ plan.net_sales_qty }}
          · 日均 {{ plan.daily_avg }} · 目标日 {{ plan.target_date }}</p>
        <p v-if="plan.qty>0" class="s-note">缺货预警 · 净缺口 {{ plan.net_gap }} {{ plan.unit }}，补足起订量后按整箱向上取整。</p>
        <p class="muted">{{ plan.basis }} 按货件号去重，已确认且不晚于目标日可用的在途才参与抵扣。</p>
        <details>
          <summary>销售、在途与成本依据</summary>
          <div class="s-scroll"><table>
            <thead><tr><th>窗口</th><th>销量</th><th>取消</th><th>促销</th><th>完整</th></tr></thead>
            <tbody><tr v-for="(row,i) in plan.sales" :key="i">
              <td>{{ row.window_days }} 天</td><td>{{ row.qty_sold }}</td><td>{{ row.qty_cancelled }}</td>
              <td>{{ row.is_promo ? '是' : '否' }}</td><td>{{ row.complete ? '是' : '否' }}</td>
            </tr></tbody>
          </table></div>
          <div v-if="plan.shipments.length" class="s-scroll"><table>
            <thead><tr><th>货件号</th><th>数量</th><th>预计可用日</th><th>已确认</th></tr></thead>
            <tbody><tr v-for="(row,i) in plan.shipments" :key="i">
              <td>{{ row.shipment_id }}</td><td>{{ row.qty }}</td><td>{{ row.eta_available }}</td><td>{{ row.confirmed ? '是' : '否' }}</td>
            </tr></tbody>
          </table></div>
          <p>原始单价 {{ plan.rule.unit_cost }} · 预算 {{ plan.rule.budget }} CNY · {{ plan.created?.actor }} {{ plan.created?.time }}</p>
        </details>
        <h3>同一 SKU 配置对照</h3>
        <div class="s-scroll"><table>
          <thead><tr><th>计划</th><th>观察日</th><th>交期 / 安全天数</th><th>季节 / 促销</th><th>起订 / 整箱</th><th>目标</th><th>建议</th></tr></thead>
          <tbody><tr v-for="p in comparable" :key="p.id">
            <td><button type="button" :disabled="busy || p.id===plan.id" @click="emit('open',p.id)">#{{ p.id }}</button></td>
            <td>{{ p.as_of }}</td><td>{{ p.rule.lead_time_days }} / {{ p.rule.safety_days }}</td>
            <td>{{ p.rule.season }} / {{ p.rule.promotion }}</td><td>{{ p.rule.moq }} / {{ p.rule.carton }}</td>
            <td>{{ p.target_stock ?? '—' }}</td><td>{{ p.qty ?? '—' }} {{ p.unit }}</td>
          </tr></tbody>
        </table></div>
      </template>
    </section>
    <details v-if="!pricing && planner" class="surface" :open="!plan">
      <summary>新建补货计划</summary><SupplyInput :book="book" :busy="busy" @act="send" />
    </details>
    <div v-else-if="!plan" class="surface empty">暂无可用计划，请由计划员先复算补货。</div>
    <template v-if="pricing && plan">
      <section class="surface" v-if="plan.quotes.length">
        <h2>供应商比较</h2>
        <p>评分权重 · 价格 {{ plan.weights.price }}% · 交期 {{ plan.weights.lead }}% · 质量 {{ plan.weights.quality }}% · 履约率 {{ plan.weights.delivery }}%</p>
        <div class="s-scroll"><table>
          <thead><tr><th>供应商</th><th>单价 / 有效至</th><th>起订 / 整箱 / 交期</th><th>价 / 期 / 质 / 履约</th><th>依据</th><th>得分或淘汰原因</th></tr></thead>
          <tbody><tr v-for="(quote,i) in plan.quotes" :key="i">
            <td>{{ quote.supplier }}<br>{{ quote.compliant ? '合规' : '未通过' }}</td>
            <td>{{ quote.price }} {{ quote.currency }}<br>{{ quote.expires }}</td>
            <td>{{ quote.moq }} / {{ quote.carton }} / {{ quote.lead }} 天</td>
            <td>{{ quote.price_score }} / {{ quote.lead_score }} / {{ quote.quality }} / {{ quote.delivery }}</td>
            <td>{{ quote.evidence || '缺失' }}</td><td>{{ quote.eligible ? quote.score : quote.reasons.join('、') }}</td>
          </tr></tbody>
        </table></div>
        <p class="muted">{{ plan.scoring?.reason }} {{ plan.scoring?.actor }} {{ plan.scoring?.time }}</p>
        <form v-if="buyer && plan.status==='quoted'" @submit.prevent="send('choose',{plan_id:plan.id,supplier,reason})">
          <div class="s-fields">
            <label>合格供应商<select v-model="supplier" required>
              <option value="" disabled>请选择</option>
              <option v-for="q in plan.quotes.filter(q=>q.eligible)" :key="q.supplier">{{ q.supplier }}</option>
            </select></label>
            <label>选择依据<input v-model.trim="reason" required></label>
          </div>
          <button class="primary" :disabled="busy || !supplier || !reason">确认供应商</button>
        </form>
        <p v-if="plan.supplier">已选 {{ plan.supplier }} · 单价 {{ plan.unit_cost }} {{ plan.currency }} · {{ plan.selection?.reason }}
          · {{ plan.selection?.actor }} {{ plan.selection?.time }}</p>
      </section>
      <details v-if="canQuote" class="surface" :open="!plan.quotes.length">
        <summary>录入供应商报价</summary><SupplyInput :book="book" :busy="busy" :plan-id="plan.id" @act="send" />
      </details>
      <section v-if="plan.review || ['paused','selected'].includes(plan.status)" class="surface">
        <h2>补货复核</h2>
        <p v-if="plan.review">{{ plan.review.reason }} · {{ plan.review.actor }} / {{ plan.review.username }} · {{ plan.review.time }}</p>
        <form v-else-if="planner" @submit.prevent="send('review_plan',{plan_id:plan.id,reason})">
          <p v-if="plan.status==='paused'" class="s-note">登记复核后仍暂停采购。请更正对照数据，使用新键复算。</p>
          <p><label>复核依据<input v-model.trim="reason" required></label></p>
          <button :disabled="busy || !reason" class="primary">登记计划复核</button>
        </form>
        <p v-else>等待计划员核对需求、在途与报价。</p>
        <template v-if="plan.ready && (planner || buyer)">
          <p class="s-note" v-if="existing">已有采购单 #{{ existing.id }}，请到采购审批查看。</p>
          <form v-else class="s-card" @submit.prevent="send('draft',{plan_id:plan.id,key})">
            <p><label>采购唯一键<input v-model.trim="key" required></label></p>
            <button :disabled="busy || !key" class="primary">创建采购草稿</button>
          </form>
        </template>
      </section>
    </template>
  </template>
</template>
