<script setup>
import { reactive } from 'vue'
import { switches } from '../care'

defineProps({book:Object,busy:Boolean})
const emit = defineEmits(['act'])
const rule = reactive({term:'',reason:''})
</script>

<template>
  <section class="surface">
    <h2>自动回复开关</h2>
    <p class="muted">发送前重新核对当前授权、知识和拦截规则。恢复开关不会补发已拦截的消息。</p>
    <div class="board-row" v-for="(title,scope) in switches" :key="scope">
      <strong>{{ title }}</strong>
      <span :class="{'c-note':scope==='emergency' && book.state.switches[scope]}">
        {{ scope==='emergency' ? (book.state.switches[scope] ? '已紧急停用' : '未触发') : (book.state.switches[scope] ? '已启用' : '已关闭') }}
      </span>
      <button :disabled="busy" @click="emit('act','switch',{scope,enabled:!book.state.switches[scope]})">
        {{ scope==='emergency' ? (book.state.switches[scope] ? '解除紧急停用' : '立即紧急停用') :
          (book.state.switches[scope] ? '关闭' : '开启')+title }}
      </button>
    </div>
  </section>
  <section class="surface">
    <h2>加严拦截</h2>
    <p class="muted">已启用的强制拦截不能移除，只能增加规则。</p>
    <form @submit.prevent="emit('act','tighten',rule)">
      <div class="c-grid">
        <label>新增拦截词<input v-model.trim="rule.term" required></label>
        <label>加严依据<input v-model.trim="rule.reason" required></label>
      </div>
      <button class="primary" :disabled="busy || !rule.term || !rule.reason">增加拦截规则</button>
    </form>
    <p v-for="r in book.state.rules" :key="r.id">#{{ r.id }} · {{ r.term }} · {{ r.reason }} · {{ r.actor }} · {{ r.time }}</p>
  </section>
</template>
