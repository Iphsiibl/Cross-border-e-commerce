<script setup>
import { computed, ref, watch, onMounted, onBeforeUnmount } from 'vue'

const props = defineProps({ book: Object, busy: Boolean })
const emit = defineEmits(['act', 'dismiss'])
const reason = ref('')
const ticket = ref(null)
const order = ref('')
const confirm = ref(false)
const fields = { dialogue:'对话', attachment:'附件', backup:'客服副本' }
const actions = { inspect_care:'抽查', hold:'变更受控留存', private_copy:'保存客服副本', retention:'调整期限', purge:'到期清理' }
const policy = ref({ ...props.book.state.retention })
const held = computed(() => props.book.state.holds.includes(ticket.value))
const ready = computed(() => reason.value.trim() && !props.busy)
function submit(action) {
  const body = { reason: reason.value.trim() }
  if (action === 'retention') Object.assign(body, policy.value)
  else {
    body.ticket_id = ticket.value
    if (action === 'inspect_care') body.order = order.value.trim()
    if (action === 'hold') body.enabled = !held.value
  }
  emit('act', action, body)
}
function dismiss() { emit('dismiss') }
function onHidden() { if (document.hidden) dismiss() }
onMounted(() => document.addEventListener('visibilitychange', onHidden))
onBeforeUnmount(() => document.removeEventListener('visibilitychange', onHidden))
watch([order, ticket], dismiss)
watch(() => props.book.revision, () => {
  confirm.value = false
  reason.value = ''
  policy.value = { ...props.book.state.retention }
})
</script>

<template>
  <section class="surface care-admin" aria-label="管理员抽查与清理">
    <h2>管理员抽查与清理</h2>
    <p class="muted">只使用合成内容。按当前店铺抽查，或限定工单、订单中的一项。每次查询记录操作者与理由。离开当前标签页后隐藏结果。</p>
    <fieldset :disabled="busy">
      <label>工单范围<select v-model="ticket" :disabled="!!order.trim()">
        <option :value="null">当前店铺</option>
        <option v-for="t in book.state.tickets" :key="t.id" :value="t.id">#{{ t.id }}</option>
      </select></label>
      <label>订单筛选<input v-model="order" :disabled="ticket !== null" maxlength="128"></label>
      <label>操作理由<input v-model="reason" placeholder="请勿填写私有内容" maxlength="300"></label>
      <div class="controls">
        <el-button :disabled="!ready" type="primary" @click="submit('inspect_care')">抽查对话</el-button>
        <el-button :disabled="!ready || !ticket" @click="submit('private_copy')">保存客服副本</el-button>
        <el-button :disabled="!ready || !ticket" @click="submit('hold')">{{ held ? '解除受控留存' : '受控留存' }}</el-button>
      </div>
    </fieldset>
    <section v-if="book.private" class="review">
      <div class="panel-header"><h3>本次抽查 · 仅当前授权人查看</h3><el-button @click="dismiss">隐藏结果</el-button></div>
      <article v-for="m in book.private.messages" :key="m.id">
        <strong>工单 #{{ m.ticket_id }} · {{ m.time }} · {{ m.status }}</strong>
        <p v-if="m.redacted">对话已清理或维护回切已剔除原文。</p>
        <template v-else>
          <p>来信　{{ m.data.text }}</p><p>译文　{{ m.result.translation }}</p>
          <p>答复　{{ m.result.answer }}</p><p>中文　{{ m.result.answer_zh }}</p>
        </template>
        <details><summary>引用、规则、模型与回执</summary><pre>{{ JSON.stringify(m, null, 2) }}</pre></details>
      </article>
    </section>
    <details @toggle="dismiss">
      <summary>合成数据留存 · 受控留存 {{ book.state.holds.length }} 单 · 客服副本 {{ book.state.copies.length }} 份</summary>
      <p>按各自创建时间计算。零天表示可立即清理，受控留存工单全部跳过。系统维护备份始终剔除私有对话、附件及客服副本。</p>
      <fieldset :disabled="busy">
        <label v-for="(title,key) in fields" :key="key">{{ title }}天数<input v-model.number="policy[key]" type="number" min="0" step="1"></label>
        <el-button :disabled="!ready || !Object.keys(fields).every(k => Number.isInteger(policy[k]) && policy[k] >= 0)"
          @click="submit('retention')">保存期限</el-button>
        <p v-if="book.state.retention">当前期限（天）
          <span v-for="(title,key) in fields" :key="key"> {{ title }} {{ book.state.retention[key] }} </span>
        </p>
        <label><input v-model="confirm" type="checkbox">按已保存期限清理当前店铺的到期合成内容</label>
        <el-button type="danger" :disabled="!confirm || !book.state.retention || busy"
          @click="emit('act','purge',{ confirm:true })">确认到期清理</el-button>
      </fieldset>
    </details>
    <details><summary>抽查与留存记录</summary>
      <article v-for="(row,i) in [...book.state.privacy_log].reverse()" :key="i">
        {{ row.time }} · {{ row.actor }} · {{ actions[row.action] }} · {{ row.reason }}
        <span v-if="row.tickets"> · 工单 {{ row.tickets.join('、') }}</span>
        <span v-if="row.enabled != null">{{ row.enabled ? ' · 已留存' : ' · 已解除' }}</span>
        <span v-for="(title,k) in fields" :key="k">
          <template v-if="row.counts"> · {{ title }} {{ row.counts[k] }} 条</template>
          <template v-if="row.policy"> · {{ title }} {{ row.policy[k] }} 天</template>
        </span>
      </article>
    </details>
  </section>
</template>

<style scoped>
.care-admin { overflow-wrap:anywhere; }
fieldset { border:0; margin:0; padding:0; min-width:0; }
label { display:inline-flex; flex-wrap:wrap; gap:6px; align-items:center; margin:6px 14px 6px 0; }
select, input { max-width:100%; padding:7px; }
.controls { display:flex; flex-wrap:wrap; gap:10px; margin:12px 0; }
.controls .el-button { margin:0; }
details { margin:14px 0; }
summary { cursor:pointer; }
.review { border-left:3px solid var(--el-color-primary); padding:12px; }
article { padding:10px 0; border-top:1px solid var(--rule); }
pre { white-space:pre-wrap; overflow-wrap:anywhere; }
</style>
