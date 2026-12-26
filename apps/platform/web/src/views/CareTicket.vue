<script setup>
import { computed, ref, onBeforeUnmount } from 'vue'
import { actions, channels, deliveries, outcomes, status, ticketActions } from '../care'

const props = defineProps({book:Object,ticket:Object,message:Object,safety:Boolean,busy:Boolean})
const emit = defineEmits(['act'])
const now = ref(Date.now())
const timer = props.message.status==='retry' ? setInterval(()=>{now.value=Date.now()},1000) : null
onBeforeUnmount(()=>clearInterval(timer))
const choice = ref('')
const outcome = ref('')
const note = ref('')
const owner = ref('')
const safetySteps = ['acknowledge','safety_review']
const options = computed(()=>ticketActions(props.book,props.ticket,props.message,now.value)
  .filter(key=>safetySteps.includes(key)===props.safety))
const deliverySteps = ['dispatch','verify']
const models = {primary:'主模型',backup:'备用模型',template:'已验证模板',manual:'人工处理'}
const safetyLabels = {pending:'待接收',acknowledged:'已接收待复核',reviewed:'已复核'}
const languages = {en:'英语',es:'西班牙语',zh:'中文',unknown:'未知'}
function select(key) {
  choice.value=key
  note.value=outcome.value=owner.value=''
}
function act() {
  const action=choice.value
  if (!options.value.includes(action) || props.busy) return
  const id=props.ticket.id
  if (action==='candidate') emit('act',action,{message_id:props.message.id})
  else if (action==='assign') emit('act',action,{id,owner:owner.value})
  else if (deliverySteps.includes(action)) emit('act',action,{id,outcome:outcome.value})
  else emit('act',action,{id,note:note.value})
}
</script>

<template>
  <section class="surface">
    <div class="panel-header">
      <h2>#{{ ticket.id }} · {{ ticket.order }} / {{ ticket.sku }} · {{ status[ticket.status] }}</h2>
      <span>负责人 {{ ticket.owner }} · {{ ticket.time }}</span>
    </div>
    <div v-if="ticket.urgent" class="c-note">
      紧急安全事项 · {{ safetyLabels[ticket.safety_status] }} · {{ ticket.safety_owner || '等待安全岗接收' }}
      <div>停止普通答复，不给拆机指导。由安全负责人核对风险与处置，复核完成前不得关闭。</div>
    </div>
    <p v-if="message.injection" class="c-note">已拦截注入指令，未执行来信中的操作。</p>
    <div class="c-stats">
      <div>消息 #{{ message.id }} · {{ channels[message.channel] }}<b>{{ deliveries[message.status] }}</b></div>
      <div>语言 · {{ message.scenario==='return' ? '退货咨询' : '其他咨询' }}<b>{{ languages[message.language] || '未知' }}</b></div>
      <div>检索方式<b>{{ message.retrieval==='hybrid' ? '混合检索' : message.retrieval==='keyword' ? '关键词' : '—' }}</b></div>
      <div>回复途径<b>{{ models[message.model] || '—' }}</b></div>
      <div>模拟发送尝试<b>{{ message.attempts }} 次</b></div>
    </div>
    <p>{{ message.reason }}</p>
    <p v-if="message.alert" class="c-note">{{ message.alert }}</p>
    <p v-if="message.status==='unknown'" class="c-note">回执未知。请查证原消息或转人工，禁止重复发送。</p>
    <p v-if="message.status==='retry'">仅明确未送达才可重试 · 最早 {{ message.next_at }} · 最多 3 次尝试。</p>
    <p>历史知识引用 ·
      <span v-for="c in message.citations" :key="c.id">#{{ c.id }} v{{ c.version }}　</span>
      <span v-if="!message.citations?.length">无</span>
    </p>
    <p class="muted">此处仅展示脱敏摘要和引用版本。原文、译文与引用片段由获授权的管理员抽查。</p>
    <div class="c-scroll" v-if="message.receipts?.length"><table>
      <thead><tr><th>途径</th><th>模拟回执</th><th>时间</th></tr></thead>
      <tbody><tr v-for="(r,i) in message.receipts" :key="i">
        <td>{{ r.verified ? '查证' : '模拟发送' }}</td><td>{{ outcomes[r.outcome] || r.outcome }}</td><td>{{ r.time }}</td>
      </tr></tbody>
    </table></div>
    <fieldset v-if="options.length" :disabled="busy">
      <div class="c-line">
        <button v-for="key in options" :key="key" @click="select(key)" :class="{primary:choice===key}">{{ actions[key] }}</button>
      </div>
      <form v-if="choice && options.includes(choice)" class="c-rule" @submit.prevent="act">
        <label v-if="choice==='assign'">获授权客服用户名<input v-model.trim="owner" required></label>
        <label v-else-if="deliverySteps.includes(choice)">模拟{{ actions[choice] }}结果
          <select v-model="outcome" required>
            <option value="" disabled>请选择演练结果</option>
            <option value="delivered">已确认送达</option><option value="failed">明确未送达</option>
            <option value="unknown">仍然未知</option><option v-if="choice==='dispatch'" value="unsafe">不支持安全重试</option>
          </select>
        </label>
        <p v-else-if="choice==='candidate'">仅提取可核验的脱敏知识候选，仍需知识岗核对后发布。</p>
        <label v-else>{{ actions[choice] }}说明<input v-model.trim="note" required placeholder="仅填写合成依据或处理记录"></label>
        <p><button class="primary">确认{{ actions[choice] }}</button></p>
      </form>
    </fieldset>
  </section>
  <section class="surface">
    <h2>工单历史</h2>
    <div class="c-scroll"><table>
      <thead><tr><th>处理动作</th><th>操作人</th><th>当前身份</th><th>时间</th></tr></thead>
      <tbody><tr v-for="(e,i) in [...ticket.history].reverse()" :key="i">
        <td>{{ actions[e.action] || e.action }}</td><td>{{ e.actor }}</td><td>{{ e.username }}</td><td>{{ e.time }}</td>
      </tr></tbody>
    </table></div>
  </section>
</template>
