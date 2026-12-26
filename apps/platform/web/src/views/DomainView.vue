<script setup>
import { defineAsyncComponent, reactive, onMounted } from 'vue'
import { ElMessage } from 'element-plus'
import { api } from '../api'
import { transact } from '../domains'

const props = defineProps({ shop: String, domain: String, quality: Boolean })
defineEmits(['close'])
const pages = {
  care: defineAsyncComponent(() => import('./CareView.vue')),
  supply: defineAsyncComponent(() => import('./SupplyView.vue')),
  market: defineAsyncComponent(() => import('./MarketView.vue')),
  campaigns: defineAsyncComponent(() => import('./CampaignView.vue')),
}
const CarePrivacy = defineAsyncComponent(() => import('./CarePrivacy.vue'))
const view = reactive({ book: null, busy: false, error: '' })

async function refresh() {
  view.book = null
  view.busy = true
  view.error = ''
  try {
    const result = await api.book(props.domain, props.shop)
    if (result.ok) view.book = result.data
    else view.error = result.data.detail || '无权查看，请返回工作台刷新。'
  } catch { view.error = '读取失败，请稍后重试。' }
  finally { view.busy = false }
}
async function act(action, data) {
  if (await transact(view, api, props.domain, action, data)) ElMessage.success('已核对并保存')
  else if (view.error) ElMessage.error(view.error)
}
onMounted(refresh)
</script>

<template>
  <section :aria-busy="view.busy">
    <div class="panel-header">
      <span v-if="view.book" class="meta">{{ view.book.demo ? '合成演练' : '本地台账' }} · {{ shop }} · 版本 {{ view.book.revision }}</span>
      <div>
        <el-button v-if="domain === 'supply' && view.book?.roles.some(r => ['planner','buyer'].includes(r))"
          tag="a" :href="'/api/domains/supply/export?shop=' + encodeURIComponent(shop)">导出采购台账</el-button>
        <el-button :disabled="view.busy" @click="refresh">重新读取</el-button>
        <el-button :disabled="view.busy" @click="$emit('close')">返回工作台</el-button>
      </div>
    </div>
    <el-alert v-if="view.error" type="error" :title="view.error" :closable="false" />
    <component v-if="view.book" :is="pages[domain]" :book="view.book" :busy="view.busy"
      v-bind="domain === 'market' ? { quality } : {}" @act="act" />
    <CarePrivacy v-if="domain === 'care' && view.book?.roles.includes('care_admin')"
      :book="view.book" :busy="view.busy" @act="act" @dismiss="delete view.book.private" />
    <details v-if="view.book" class="surface">
      <summary>操作记录 · {{ view.book.revision }}</summary>
      <p v-for="row in view.book.events" :key="row.revision">
        #{{ row.revision }} · {{ row.action }} · {{ row.username }}（操作人 {{ row.actor }}） · {{ row.time }}
      </p>
    </details>
  </section>
</template>
