<script setup>
import { onMounted, ref } from 'vue'
import { api } from '../api'
const notices = ref(null)
const failed = ref(false)
onMounted(async () => {
  try {
    const result = await api.domainNotices()
    if (result.ok) notices.value = result.data
    else failed.value = true
  } catch { failed.value = true }
})
</script>

<template>
  <el-alert v-if="failed" type="warning" :closable="false" title="业务提醒暂不可用，请刷新。" />
  <el-alert v-if="notices?.urgent" type="error" :closable="false" show-icon
    :title="'有 ' + notices.urgent + ' 张模拟安全工单待接收。请核对安全负责人的岗位和店铺授权。'" />
  <el-alert v-if="notices?.sources" type="warning" :closable="false" show-icon
    :title="'选品来源累计告警 ' + notices.sources + ' 次。请由获授权的运营人员在选品评审中核对来源及最近有效快照。'" />
</template>
