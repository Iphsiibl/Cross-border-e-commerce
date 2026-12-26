<script setup>
import { computed, ref } from 'vue'
import { channels, incoming, outcomes, readIncoming } from '../care'
import MarketInput from './MarketInput.vue'

const props = defineProps({book:Object,busy:Boolean})
const emit = defineEmits(['act'])
const form = ref(incoming())
const selected = computed({
  get:()=>props.book.orders.findIndex(o=>o.order===form.value.order && o.sku===form.value.sku),
  set:index=>{
    form.value.order=props.book.orders[index].order
    form.value.sku=props.book.orders[index].sku
  },
})
const capabilities = {vector:'向量检索',primary:'主模型',backup:'备用模型',template:'已验证模板'}
const samples = {receive:'载入 O2 外语咨询',injection:'载入注入样例',smoke:'载入发热冒烟样例'}
function submit() {
  if (selected.value>=0 && !props.busy) emit('act','receive',form.value)
}
</script>

<template>
  <section class="surface">
    <h2>模拟客户来信</h2>
    <p class="muted">先由知识岗发布有效的退货流程。仅在通过权限、订单、风险和引用核验后自动模拟答复，否则转人工。</p>
    <div v-if="!book.orders.length" class="c-note">无授权演练订单，请联系管理员核对范围。</div>
    <form v-else @submit.prevent="submit">
      <MarketInput :book="book" :busy="busy" :samples="samples" :template-data="incoming()"
                   :parse="text=>readIncoming(book,text)" @load="form=$event">
        <p><label>授权订单及商品<select v-model="selected" required>
          <option :value="-1" disabled>选择订单</option>
          <option v-for="(o,i) in book.orders" :key="i" :value="i">{{ o.order }} / {{ o.sku }} · {{ o.source }}</option>
        </select></label></p>
        <div class="c-grid">
          <label>来信渠道<select v-model="form.channel"><option v-for="(name,key) in channels" :key="key" :value="key">{{ name }}</option></select></label>
          <label>会话编号<input v-model.trim="form.conversation" required></label>
          <label>来信事件编号<input v-model.trim="form.event" required></label>
          <label>品类<input v-model.trim="form.category" required></label>
        </div>
        <p class="muted">渠道、会话、事件共同标识一封来信。重复提交不重发，测试其他情形请换用新事件编号。</p>
        <label>合成来信<textarea v-model="form.text" rows="4" required autocomplete="off"></textarea></label>
        <p><label>模拟附件说明（选填）<input v-model.trim="form.attachment" autocomplete="off"></label></p>
        <h3>离线故障演练</h3>
        <div class="c-line">
          <label v-for="(label,key) in capabilities" :key="key"><input type="checkbox" v-model="form[key]">{{ label }}可用</label>
        </div>
        <p class="muted">向量不可用时改用关键词。回复依次尝试主模型、备用模型、适用模板，证据或翻译不足时转人工。</p>
        <div class="c-line">
          <label>模拟发送结果<select v-model="form.outcome"><option v-for="(label,key) in outcomes" :key="key" :value="key">{{ label }}</option></select></label>
          <button class="primary" :disabled="selected<0 || !form.text.trim()">提交模拟来信</button>
        </div>
      </MarketInput>
    </form>
  </section>
</template>
