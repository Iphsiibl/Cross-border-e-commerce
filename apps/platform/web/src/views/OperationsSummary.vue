<script setup>
import { ref } from 'vue'
import { modelStatuses } from '../operations'
import ModelControl from './ModelControl.vue'

defineProps({ summary: Object })
const denied = ref(false)
const groups = { interfaces: '复算接口', tasks: '同步任务' }
</script>

<template>
  <p v-if="denied" role="alert">当前会话无权查看运维摘要，请重新核对身份。</p>
  <section v-else class="surface statistics">
    <div class="panel-header">
      <h2>接口与任务</h2>
      <span class="muted">当前授权店铺范围 · 接口或单个任务页达到 60 秒计为超时</span>
    </div>
    <div class="board-grid">
      <div v-for="(label,key) in groups" :key="key" class="group">
        <div class="panel-header">
          <strong>{{ label }}</strong>
          <span v-if="key === 'interfaces'">成功率 {{ summary.interfaces.success_rate ?? '暂无数据' }}</span>
        </div>
        <dl>
          <div><dt>总数</dt><dd>{{ summary[key].total }}</dd></div>
          <div><dt>失败</dt><dd>{{ summary[key].failed }}</dd></div>
          <div><dt>超时</dt><dd>{{ summary[key].timeouts }}</dd></div>
          <div><dt>平均耗时</dt>
            <dd>{{ summary[key].average_ms == null ? '暂无数据' : summary[key].average_ms + ' ms' }}</dd>
          </div>
        </dl>
        <div v-if="key === 'interfaces'" class="muted">
          最近 50 次可见复算追踪，按每次的步骤总耗时统计。缺汇率计为失败。
        </div>
        <div v-else class="muted">
          全部授权同步任务，未完成也计为失败。按每项任务已结束的执行页总耗时取平均，排除排队和没有已结束页的任务。
        </div>
      </div>
    </div>
    <div class="panel-header">
      <h2>模型 API</h2>
      <strong>{{ modelStatuses[summary.model.deepseek] ?? '未配置' }}</strong>
    </div>
    <p><strong>DeepSeek · deepseek-flash</strong></p>
    <p class="muted">上方为本机配置与历史验证状态。开启后不会自动调用模型，也不会发送业务数据。</p>
    <ModelControl @denied="denied=true" />
    <div class="panel-header">
      <h2>回放预算</h2>
      <strong>{{ summary.model.enabled ? '回放已启用' : '回放已关闭' }}</strong>
    </div>
    <p class="muted">额度仅用于当前工作区的本地回放，按次预留。模型 API 的实际调用预算和费用另计。</p>
    <dl class="budget">
      <div><dt>回放调用</dt><dd>{{ summary.model.calls }} 次</dd></div>
      <div><dt>已用 / 额度</dt><dd>{{ summary.model.used }} / {{ summary.model.limit }} 次</dd></div>
      <div><dt>拒绝</dt><dd>{{ summary.model.denied }} 次</dd></div>
      <div><dt>超时</dt><dd>{{ summary.model.timeouts }} 次</dd></div>
    </dl>
    <el-alert v-for="(alert,i) in summary.alerts" :key="i" type="warning" :title="alert" :closable="false" show-icon />
  </section>
</template>

<style scoped>
.board-grid { margin: 12px 0 16px; }
.group { background: #f3f6f7; border-radius: 8px; padding: 14px; }
dl { display: grid; grid-template-columns: repeat(4,minmax(0,1fr)); gap: 10px; }
dt { color: var(--muted); font-size: 13px; }
dd { margin: 5px 0 0; font-size: 17px; font-weight: 600; }
.budget { padding: 14px; background: #edf7f5; border-radius: 8px; margin-bottom: 0; }
.muted { margin: 5px 0; }
.el-alert { margin-top: 8px; }
@media (max-width: 580px) { dl { grid-template-columns: repeat(2,minmax(0,1fr)); } }
</style>
