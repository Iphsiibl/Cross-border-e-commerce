<script setup>
import { computed } from 'vue'
import { kinds } from '../imports'
import { issueCounts, types } from '../quality'

const props = defineProps({ issues: { type: Array, required: true } })
const counts = computed(() => issueCounts(props.issues))
</script>

<template>
  <div class="findings">
    <div class="counts">
      <span v-for="(name,key) in types" :key="key">{{ name }} <strong>{{ counts[key] }}</strong></span>
    </div>
    <details v-if="issues.length">
      <summary>查看质量提示 · {{ issues.length }} 项</summary>
      <div class="board-row" v-for="(issue,i) in issues" :key="i">
        <span><strong>{{ types[issue.type] }}</strong> · {{ kinds[issue.kind] || issue.kind }} · {{ issue.record_id }}
          <code>{{ issue.field }}</code></span>
        <span>{{ issue.detail }}</span>
      </div>
    </details>
    <span v-else class="muted">本次检查未发现上述五类问题</span>
  </div>
</template>

<style scoped>
.counts { display: flex; flex-wrap: wrap; gap: 8px; justify-content: space-between;
  background: #edf7f5; padding: 12px 16px; border-radius: 8px; margin: 10px 0; }
.counts strong { font-size: 17px; margin-left: 6px; }
summary { color: var(--el-color-primary); cursor: pointer; padding: 6px 0; }
</style>
