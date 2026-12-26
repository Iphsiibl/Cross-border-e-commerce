<script setup>
import { computed, onBeforeUnmount, reactive, watch } from 'vue'
import { api } from '../api'
import { clearInvestigation, evidenceNames, investigate, investigationState } from '../investigation'
import { sourceRows } from '../period'
import PeriodSources from './PeriodSources.vue'

const props = defineProps({ snapshot: Object, identity: Object, entry: Number })
const emit = defineEmits(['denied'])
const state = reactive(investigationState())
const data = computed(() => state.data)
const sections = { hypotheses: '待验证推测', missing: '缺失依据', checklist: '取证清单' }

function clear() {
  clearInvestigation(state)
}

async function load() {
  await investigate(state, api, props.identity, props.snapshot, props.entry)
  if (state.denied) emit('denied', state.error)
}

watch(() => [props.snapshot, props.entry, props.identity], clear, { flush: 'sync' })
onBeforeUnmount(clear)
</script>

<template>
  <section class="investigation" :aria-busy="state.pending">
    <div class="panel-header">
      <el-button v-if="!data" type="primary" plain :loading="state.pending" @click="load">调查取证</el-button>
      <template v-else>
        <strong>规则模式 · {{ data.classification }}</strong>
        <el-button @click="clear">收起调查</el-button>
      </template>
    </div>
    <el-alert v-if="state.error" :title="state.error" type="error" :closable="false" />
    <template v-if="data">
      <p class="muted">仅查询快照 #{{ snapshot.id }} 内的记录。推测需人工核实，调查不会改变差异状态。</p>
      <div class="findings">
        <section v-for="(label,key) in sections" :key="key">
          <strong>{{ label }}</strong>
          <ul v-if="data[key].length">
            <li v-for="(text,i) in data[key]" :key="i">{{ text }}</li>
          </ul>
          <p v-else class="muted">暂无</p>
        </section>
      </div>
      <details v-for="item in data.evidence" :key="item.tool" open>
        <summary>{{ evidenceNames[item.tool] }}证据 · {{ item.refs.length }} 条原始引用</summary>
        <div v-for="(fact,index) in item.facts" :key="index">{{ fact }}</div>
        <PeriodSources :rows="sourceRows(snapshot,item.refs)" />
      </details>
    </template>
  </section>
</template>

<style scoped>
.investigation { margin-top: 12px; }
.findings { display: grid; grid-template-columns: repeat(auto-fit,minmax(min(100%,220px),1fr)); gap: 10px; }
.findings section { padding: 14px; border-radius: 8px; background: #f3f6f7; }
.findings section:last-child { background: #eaf5f3; }
ul { margin: 6px 0 0; padding-left: 20px; }
details { padding: 10px 0; border-bottom: 1px solid var(--rule); }
summary { cursor: pointer; padding-block: 4px; color: var(--el-color-primary); }
</style>
