<script setup>
import { ref } from 'vue'
import { api } from '../api'

// 本地口令登录。页面不缓存角色、工作区或店铺，这些只来自服务端会话。
const emit = defineEmits(['logged-in'])
const form = ref({ username: '', password: '' })
const errorText = ref('')
const submitting = ref(false)

async function submit() {
  errorText.value = ''
  submitting.value = true
  const result = await api.login({
    username: form.value.username,
    password: form.value.password,
  })
  submitting.value = false
  if (result.ok) {
    emit('logged-in', result.data)
    return
  }
  errorText.value = result.data.detail || '登录失败。'
}
</script>

<template>
  <el-card class="panel">
    <template #header>登录本机平台</template>
    <el-alert
      v-if="errorText"
      type="error"
      :closable="false"
      :title="errorText"
      show-icon
      style="margin-bottom: 16px"
    />
    <el-form label-width="110px" @submit.prevent="submit">
      <el-form-item label="账号标识">
        <el-input v-model="form.username" autocomplete="username" />
      </el-form-item>
      <el-form-item label="口令">
        <el-input
          v-model="form.password"
          type="password"
          autocomplete="current-password"
          show-password
        />
      </el-form-item>
      <el-form-item>
        <el-button type="primary" :loading="submitting" @click="submit">登录</el-button>
      </el-form-item>
    </el-form>
  </el-card>
</template>
