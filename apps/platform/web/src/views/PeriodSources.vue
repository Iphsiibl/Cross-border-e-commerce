<script setup>
import { ref } from 'vue'
import { kinds } from '../imports'
import ImportValues from './ImportValues.vue'
defineProps({ rows: Array })
const selected = ref(null)
</script>

<template>
  <div class="sources">
    <div v-if="!rows.length" class="muted">暂无原文件行</div>
    <div v-for="row in rows" :key="row.id">
      <button class="board-row" :aria-expanded="selected === row.id"
        @click="selected = selected === row.id ? null : row.id">
        <span>{{ row.record_id }} · {{ kinds[row.kind] }} · {{ row.source }}</span>
        <span>批次 #{{ row.batch_id }} · 第 {{ row.line }} 行 · V{{ row.version }} {{ selected === row.id ? '−' : '+' }}</span>
      </button>
      <div v-if="selected === row.id">
        <p>明细 #{{ row.id }} · 文件 {{ row.file_id }} · 模板 {{ row.template_version }}</p>
        <p class="muted">观察时间 {{ row.observed_at }} · {{ row.actor }} 于 {{ row.time }} 导入</p>
        <p v-if="row.manual_id">关联手录 #{{ row.manual_id }}</p>
        <p v-if="row.previous_id">前版明细 #{{ row.previous_id }} · {{ row.reason }}</p>
        <p v-if="row.candidate_source">候选来源 {{ row.candidate_source }} · {{ row.candidate_record_id }} · {{ row.decided_by }} · {{ row.decided_at }}</p>
        <div class="board-grid">
          <ImportValues title="原始值" :values="row.raw" />
          <ImportValues title="标准值" :values="row.values" />
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped>
.sources { margin: 10px 0; }
.board-grid { margin: 10px 0; padding: 14px; background: #f5f8f9; border-radius: 8px; }
</style>
