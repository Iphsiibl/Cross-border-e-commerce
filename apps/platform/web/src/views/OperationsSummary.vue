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
    <section aria-label="模型 API">
      <div class="panel-header">
        <div class="model-heading">
          <h2>模型 API</h2>
          <span>DeepSeek · deepseek-flash</span>
        </div>
        <strong class="chip" :class="{ verified: summary.model.deepseek === 'verified',
                                      unavailable: summary.model.deepseek === 'unavailable' }">
          {{ modelStatuses[summary.model.deepseek] ?? '未配置' }}
        </strong>
      </div>
      <p class="muted">上方为本机配置与历史验证状态。开启后不会自动调用模型，也不会发送业务数据。</p>
      <ModelControl @denied="denied=true" />
    </section>
    <section aria-label="接口与任务">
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
    </section>
    <section aria-label="回放预算">
      <div class="panel-header">
        <h2>回放预算</h2>
        <strong class="chip">{{ summary.model.enabled ? '回放已启用' : '回放已关闭' }}</strong>
      </div>
      <p class="muted">额度仅用于当前工作区的本地回放，按次预留。模型 API 的实际调用预算和费用另计。</p>
      <dl class="budget">
        <div><dt>回放调用</dt><dd>{{ summary.model.calls }} 次</dd></div>
        <div><dt>已用 / 额度</dt><dd>{{ summary.model.used }} / {{ summary.model.limit }} 次</dd></div>
        <div><dt>拒绝</dt><dd>{{ summary.model.denied }} 次</dd></div>
        <div><dt>超时</dt><dd>{{ summary.model.timeouts }} 次</dd></div>
      </dl>
    </section>
    <el-alert v-for="(alert,i) in summary.alerts" :key="i" type="warning" :title="alert" :closable="false" show-icon />
  </section>
</template>

<style scoped>
.statistics > section + section { border-top: 1px solid var(--rule); margin-top: 20px; padding-top: 18px; }
.model-heading { display: flex; gap: 4px 14px; align-items: center; flex-wrap: wrap; }
.model-heading span { color: var(--el-color-primary); font-weight: 600; }
.chip { background: #eef2f8; color: #4d607b; border-radius: 6px; padding: 5px 10px; font-size: 13px; }
.verified { color: #056a50; background: #e4f8f1; }
.unavailable { color: #924909; background: #fff3db; }
.board-grid { margin: 12px 0 0; }
.group { border: 1px solid var(--rule); border-radius: 10px; padding: 16px; }
.group strong { font-size: 15px; }
.group .panel-header span { color: var(--muted); font-size: 13px; }
dl { display: grid; grid-template-columns: repeat(4,minmax(0,1fr)); gap: 12px; }
dt { color: var(--muted); font-size: 13px; }
dd { margin: 5px 0 0; font-size: 18px; font-weight: 600; }
.group dd { font-size: 17px; }
.budget { padding: 16px; background: #f5f8fc; border-radius: 10px; margin-bottom: 0; }
.muted { margin: 4px 0 0; }
.el-alert { margin-top: 8px; }
@media (max-width: 920px) { .board-grid { grid-template-columns: minmax(0, 1fr); } }
@media (max-width: 540px) {
  dl { grid-template-columns: repeat(2,minmax(0,1fr)); }
  .budget, .group { padding: 12px; }
}
</style>
