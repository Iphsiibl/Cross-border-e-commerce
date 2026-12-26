<script setup>
import { computed, ref } from 'vue'
import { references, variables } from '../campaign'
import MarketInput from './MarketInput.vue'

const props = defineProps({ book:Object, report:Object, group:Object, busy:Boolean })
const emit = defineEmits(['propose'])
const form = ref({ variable:'bid', before:'', after:'', why:'', start:'', end:'', stop_acos:'',
  rollback:'', snapshot_id:null, plan_id:null })
const linked = computed(() => references(props.book.links, props.group, props.report))
const terms = computed(() => {
  const values = props.group.drill.filter(row => row.level==='term')
    .map(row => ({ term:props.report.rows[row.refs[0]-1].term, valid:!row.notes.length }))
  return values.filter(v => v.valid && values.filter(w => w.term===v.term).length===1)
})

function load(data) {
  if (!linked.value.profits.some(p => p.snapshot_id===data.snapshot_id)) data.snapshot_id=null
  if (!linked.value.inventory.some(p => p.plan_id===data.plan_id)) data.plan_id=null
  form.value=data
}
function submit() {
  emit('propose', { ...form.value, report_id:props.report.id, group_id:props.group.id })
}
</script>

<template>
  <section class="surface">
    <h3>单变量建议 · {{ group.campaign }} · {{ group.currency }}</h3>
    <p v-if="!group.mature || group.acos===null" class="m-note">需先确认归因已成熟，且基准 ACOS 可计算。</p>
    <form v-else @submit.prevent="submit">
      <MarketInput :book="book" :busy="busy" :samples="{propose:'载入建议样例',linked_propose:'载入联查建议'}" @load="load">
        <div class="c-grid">
          <label>单一改动<select v-model="form.variable" @change="form.before=''; form.after=''">
            <option v-for="(name,key) in variables" :key="key" :value="key">{{ name }}</option>
          </select></label>
          <label v-if="form.variable==='negative_keyword'">否定词
            <select v-model="form.after" required>
              <option disabled value="">{{ terms.length ? '选择唯一且样本充分的搜索词' : '暂无样本充分且唯一的搜索词' }}</option>
              <option v-for="item in terms" :key="item.term" :value="item.term">{{ item.term }}</option>
            </select>
          </label>
          <template v-else>
            <label>调整前<input v-model="form.before" inputmode="decimal" required></label>
            <label>调整后<input v-model="form.after" inputmode="decimal" required></label>
          </template>
          <label>观察开始（截点后）<input type="date" v-model="form.start" required></label>
          <label>观察结束<input type="date" v-model="form.end" :min="form.start" required></label>
          <label>ACOS 停止线（%）<input v-model="form.stop_acos" required inputmode="decimal"></label>
          <label>利润快照<select v-model="form.snapshot_id">
            <option :value="null">不关联</option>
            <option v-for="p in linked.profits" :key="p.snapshot_id" :value="p.snapshot_id">#{{ p.snapshot_id }} · {{ p.period }}</option>
          </select></label>
          <label>库存计划<select v-model="form.plan_id">
            <option :value="null">不关联</option>
            <option v-for="p in linked.inventory" :key="p.plan_id" :value="p.plan_id">#{{ p.plan_id }} · {{ p.as_of }}</option>
          </select></label>
        </div>
        <label>改动原因<textarea v-model="form.why" required></textarea></label>
        <label>停止与回退依据<textarea v-model="form.rollback" required></textarea></label>
        <button type="submit" class="primary">提交建议</button>
      </MarketInput>
    </form>
  </section>
</template>
