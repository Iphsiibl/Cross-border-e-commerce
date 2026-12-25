<script setup>
import { ref } from 'vue'
import { ElMessage } from 'element-plus'
import { api } from '../api'

// 登录后标明当前身份、当前工作区、店铺与来源。
// 全部取自服务端会话的返回，不从页面或浏览器推断。
const props = defineProps({
  identity: {
    type: Object,
    required: true,
  },
})
const emit = defineEmits(['logged-out'])
const busy = ref(false)

async function onLogout() {
  busy.value = true
  const result = await api.logout()
  busy.value = false
  if (result.ok) {
    ElMessage.success('已退出，旧会话已失效。')
    emit('logged-out')
  }
}
</script>

<template>
  <el-card class="panel">
    <template #header>
      <div class="panel-header">
        <span>当前会话</span>
        <el-button type="danger" plain :loading="busy" @click="onLogout">退出</el-button>
      </div>
    </template>
    <el-descriptions :column="1" border>
      <el-descriptions-item label="当前身份">
        <span class="identity-value">{{ props.identity.role_label }}</span>
        <span>（{{ props.identity.username }}）</span>
      </el-descriptions-item>
      <el-descriptions-item label="当前工作区">
        <span class="identity-value">{{ props.identity.workspace.kind_label }}</span>
        <span>（{{ props.identity.workspace.code }} · {{ props.identity.workspace.display_name }}）</span>
      </el-descriptions-item>
      <el-descriptions-item label="店铺">
        <span class="identity-value">{{ props.identity.shop.code }}</span>
      </el-descriptions-item>
      <el-descriptions-item label="来源">
        <span class="identity-value">{{ props.identity.source }}</span>
      </el-descriptions-item>
      <el-descriptions-item label="站点">{{ props.identity.shop.site }}</el-descriptions-item>
      <el-descriptions-item label="时区">{{ props.identity.shop.timezone }}</el-descriptions-item>
      <el-descriptions-item label="币种">{{ props.identity.shop.currency }}</el-descriptions-item>
    </el-descriptions>
  </el-card>
</template>
