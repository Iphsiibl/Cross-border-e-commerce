<script setup>
import { computed, ref } from 'vue'
import { stages, variables } from '../campaign'
import MarketInput from './MarketInput.vue'

const props = defineProps({ book:Object, busy:Boolean, item:Object, canDecide:Boolean, canRecord:Boolean })
const emit = defineEmits(['act','open','import'])
const reason = ref('')
const experiment = computed(() => props.book.state.experiments?.find(e => e.proposal_id===props.item.id))
const choices = computed(() => {
  const p = props.item
  return props.book.state.reports.filter(r => r.start===p.start && r.end===p.end)
    .flatMap(report => report.groups.filter(g => g.mature && g.campaign===p.campaign &&
      g.currency===p.currency && g.window===p.window).map(group => ({report,group}))).reverse()
})
const index = ref(0)
const form = ref({ operation:'', promotion:null, interference:'', note:'' })

function decide(approve) {
  if (props.canDecide && reason.value.trim()) emit('act','decide',{ id:props.item.id, approve, reason:reason.value })
}
function record() {
  const selected = choices.value[index.value]
  if (props.canRecord && selected && typeof form.value.promotion==='boolean') {
    emit('act','record',{ ...form.value, proposal_id:props.item.id, report_id:selected.report.id, group_id:selected.group.id })
  }
}
</script>

<template>
  <section class="surface">
    <h3>#{{ item.id }} · {{ item.campaign }} · {{ experiment ? '已复盘' : stages[item.status] }}</h3>
    <p>{{ item.level }} · {{ item.username }}（操作人 {{ item.actor }}） · {{ item.time }}</p>
    <p class="m-line">
      <button type="button" :disabled="busy" @click="emit('open',item)">基准报表 #{{ item.report_id }}</button>
      {{ item.currency }} · {{ item.window }} 天窗 · {{ item.sku || '未确定唯一 SKU' }}
      <span v-if="item.snapshot_id">利润快照 #{{ item.snapshot_id }}</span>
      <span v-if="item.plan_id">库存计划 #{{ item.plan_id }}</span>
    </p>
    <p><strong>{{ variables[item.variable] }}</strong> · {{ item.before || '未添加' }} → {{ item.after }} · {{ item.why }}</p>
    <p>观察期 {{ item.start }} 至 {{ item.end }}</p>
    <p class="m-note">{{ item.guidance }}</p>
    <MarketInput v-if="canDecide" :book="book" :busy="busy" :samples="{decide:'载入审批样例'}" @load="reason=$event.reason">
      <label>审批理由<textarea required v-model="reason"></textarea></label>
      <div class="m-line">
        <button type="button" class="primary" :disabled="!reason.trim()" @click="decide(true)">批准建议</button>
        <button type="button" :disabled="!reason.trim()" @click="decide(false)">驳回建议</button>
      </div>
    </MarketInput>
    <p v-else-if="item.status==='pending'" class="muted">需由另一位广告负责人独立审批，发起人切换身份后仍不能自审。</p>
    <p v-else>审批人 {{ item.reviewer }}（操作人 {{ item.reviewer_actor }}） · {{ item.review_time }} · {{ item.reason }}</p>
  </section>

  <section v-if="experiment" class="surface">
    <h3>人工实验 #{{ experiment.id }} · {{ experiment.start }} 至 {{ experiment.end }}</h3>
    <p>{{ experiment.operation }} · {{ experiment.username }}（操作人 {{ experiment.actor }}） · {{ experiment.time }}</p>
    <p class="m-line"><button type="button" :disabled="busy" @click="emit('open',experiment)">观察期报表 #{{ experiment.report_id }}</button>
      ACOS {{ experiment.baseline_acos ?? '不可计算' }} → {{ experiment.observed_acos ?? '不可计算' }}
    </p>
    <p>促销 {{ experiment.promotion ? '有' : '无' }} · 其他干扰 {{ experiment.interference || '无' }} · {{ experiment.note }}</p>
    <p class="m-note">
      <strong>{{ experiment.stop===null ? '停止线不可判断' : experiment.stop ? '已达到停止线' : '未达到停止线' }}</strong>
      · {{ experiment.conclusion }}
    </p>
    <p>回退方案 · {{ experiment.rollback }}</p>
  </section>

  <section v-else-if="canRecord" class="surface">
    <h3>登记人工实验</h3>
    <p>请先导入覆盖观察期每一天、归因成熟且明细范围相同的报表。每份建议仅可复盘一次。</p>
    <button type="button" :disabled="busy" @click="emit('import')">导入观察期报表</button>
    <form v-if="choices.length" @submit.prevent="record">
      <MarketInput :book="book" :busy="busy" :samples="{record:'载入复盘样例'}" @load="form=$event">
        <label>观察期报表<select v-model="index">
          <option v-for="({report,group},i) in choices" :key="report.id" :value="i">
            #{{ report.id }} · {{ report.source }} · 截点 {{ report.cutoff }} · ACOS {{ group.acos ?? '不可计算' }}
          </option>
        </select></label>
        <label>人工操作说明<textarea required v-model="form.operation"></textarea></label>
        <div class="c-grid">
          <label>同期促销<select v-model="form.promotion" required>
            <option disabled :value="null">请选择</option><option :value="true">有</option><option :value="false">无</option>
          </select></label>
          <label>其他干扰因素<input v-model="form.interference" placeholder="没有可留空"></label>
        </div>
        <label>复盘说明<textarea required v-model="form.note"></textarea></label>
        <button type="submit" class="primary" :disabled="form.promotion===null">保存复盘</button>
      </MarketInput>
    </form>
    <p v-else class="muted">暂无匹配观察期的报表。</p>
  </section>
</template>
