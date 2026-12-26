<script setup>
import { onMounted, ref } from 'vue'
import { api } from '../api'

const props = defineProps({ shop: String, quality: Boolean })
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
  <el-button v-for="(title, name) in links" :key="name" @click="$emit('open', name)">{{ title }}</el-button>
  <el-button v-if="urgent && !quality" type="danger" @click="$emit('open', 'care')">紧急工单待接收 · {{ urgent }}</el-button>
  <small v-if="failed" class="muted">业务授权暂不可用，请刷新</small>
</template>
