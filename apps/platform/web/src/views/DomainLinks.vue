<script setup>
import { onMounted, ref } from 'vue'
import { api } from '../api'

const props = defineProps({ shop: String })
defineEmits(['open'])
const links = ref({})
const failed = ref(false)
onMounted(async () => {
  try {
    const result = await api.domainOptions(props.shop)
    if (result.ok) links.value = result.data.links
    else failed.value = true
  } catch { failed.value = true }
})
</script>

<template>
  <el-button v-for="(title, name) in links" :key="name" @click="$emit('open', name)">{{ title }}</el-button>
  <small v-if="failed" class="muted">业务授权暂不可用，请刷新</small>
</template>
