<script setup>
import { computed, onBeforeUnmount, onMounted, reactive } from 'vue'
import { api } from '../api'
import { modelControl, perform, canAct, clearControl, costText } from '../modelControl'

const emit = defineEmits(['denied'])
const state = reactive(modelControl())
const current = computed(() => state.data)
const last = computed(() => current.value?.last)
const toggle = computed(() => current.value?.enabled ? 'disable' : 'enable')

async function run(action) {
  await perform(state, api, action)
  if (state.denied) emit('denied')
}

onMounted(() => run('read'))
onBeforeUnmount(() => clearControl(state))
</script>

<template>
  <section class="control" aria-label="真实模型测试">
    <div class="actions">
      <strong>真实模型开关</strong>
      <button type="button" role="switch" aria-label="真实模型开关" aria-describedby="model-terms"
              :aria-checked="!!current?.enabled"
              :disabled="!canAct(state,toggle)" @click="run(toggle)">
        <span class="track"></span>
        {{ current ? current.enabled ? '已开启' : '已关闭' : '状态待核对' }}
      </button>
      <div class="tools">
        <el-button type="primary" :disabled="!canAct(state,'test') || state.confirm"
                   :aria-expanded="state.confirm" aria-describedby="model-terms"
                   @click="state.confirm=true">测试一次</el-button>
        <el-button :disabled="!canAct(state,'read')" @click="run('read')">刷新状态</el-button>
      </div>
    </div>
    <p id="model-terms" class="muted">默认关闭，切换不计费。每次确认只发送一个固定合成样例，预算 0.01 元。关闭不会取消已提交的请求。</p>
    <p v-if="state.error" role="alert">{{ state.error }}</p>
    <p v-if="state.pending==='test' || current?.busy" role="status">测试正在进行，请稍后刷新状态核对结果。</p>
    <p v-else-if="current && !current.available" role="status">模型配置不可用，暂时无法开启或测试。</p>
    <p v-else-if="state.pending" role="status">正在核对开关状态…</p>
    <div v-if="state.confirm" class="confirm" role="group" aria-label="确认真实调用">
      <p>确定向 DeepSeek 发送一次固定合成样例？本次可能产生费用，预算 0.01 元。</p>
      <el-button @click="state.confirm=false">取消</el-button>
      <el-button type="primary" :disabled="!canAct(state,'test')" @click="run('test')">确认调用一次</el-button>
    </div>
    <div v-if="last" class="results" role="status">
      <strong :class="{ failed: !last.passed }">上次测试 · {{ last.passed ? '通过' : '未通过' }}</strong>
      <span>耗时 {{ last.elapsed_ms }} ms</span>
      <span>输入 Token {{ last.input_tokens ?? '暂无数据' }}</span>
      <span>输出 Token {{ last.output_tokens ?? '暂无数据' }}</span>
      <span>费用上限 {{ costText(last.max_cost_micro_cny) }}</span>
    </div>
    <p v-else-if="current && !current.busy && state.pending!=='test'" class="muted no-record">暂无手动测试记录。</p>
  </section>
</template>

<style scoped>
.control { margin-top: 12px; padding: 12px 18px; border: 1px solid #d9e5ff; border-radius: 10px; background: #f4f8ff; }
.actions, .results, .tools, .confirm { display: flex; align-items: center; flex-wrap: wrap; gap: 8px 14px; }
.tools { gap: 8px; margin-left: auto; }
.el-button { margin: 0; }
[role=switch] {
  display: inline-flex; align-items: center; gap: 8px; cursor: pointer; color: inherit;
  padding: 4px; border: 0; border-radius: 6px; background: none; font: inherit; min-height: 40px;
}
[role=switch]:focus-visible { outline: 2px solid var(--el-color-primary); outline-offset: 2px; }
[role=switch]:disabled { cursor: not-allowed; color: var(--muted); }
.track { box-sizing: border-box; width: 42px; padding: 3px; border-radius: 20px; background: #637594; }
.track::after { display: block; content: ''; width: 18px; height: 18px; border-radius: 50%; background: white; }
[aria-checked=true] .track { background: var(--el-color-primary); }
[aria-checked=true] .track::after { margin-left: auto; }
p { margin: 6px 0 0; }
.results, .no-record { margin-top: 10px; padding-top: 10px; border-top: 1px solid #d9e5ff; }
.results strong { color: #056a50; }
.confirm { margin-top: 12px; padding: 12px; background: #fff6e4; border-radius: 8px; color: #714107; }
.confirm p { margin: 0 auto 0 0; line-height: 1.6; }
[role=alert], .results .failed { color: #a33124; }
@media (max-width: 540px) {
  .control { padding: 12px; }
  .tools { margin-left: 0; width: 100%; }
  .el-button { min-height: 40px; flex: 1 1 auto; }
  .results { align-items: flex-start; flex-direction: column; }
}
</style>
