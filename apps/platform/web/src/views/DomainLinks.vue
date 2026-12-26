<script setup>
import { onMounted, ref } from 'vue'
import { api } from '../api'
import UiIcon from './UiIcon.vue'

const props = defineProps({ shop: String, quality: Boolean, active: String })
defineEmits(['open'])
const links = ref({})
const failed = ref(false)
const urgent = ref(0)
onMounted(async () => {
  try {
    const result = await api.domainOptions(props.shop)
    if (result.ok) {
      const all = result.data.links
      urgent.value = result.data.urgent || 0
      links.value = props.quality ? (all.market ? { market: '选品来源冲突复核' } : {}) : all
    }
    else failed.value = true
  } catch { failed.value = true }
})
</script>

<template>
  <template v-if="!quality && Object.keys(links).length">
    <span class="nav-label">业务中心</span>
    <button v-for="(title, name) in links" :key="name"
      :aria-current="active === name ? 'page' : undefined" @click="$emit('open', name)">
      <UiIcon :name="name" />{{ title }}
    </button>
  </template>
  <template v-else-if="quality">
    <el-button v-for="(title, name) in links" :key="name" @click="$emit('open', name)">{{ title }}</el-button>
  </template>
  <el-button v-if="urgent && !quality" class="urgent-queue" type="danger" @click="$emit('open', 'care')">紧急工单待接收 · {{ urgent }}</el-button>
  <small v-if="failed" class="muted">业务授权暂不可用，请刷新</small>
</template>
