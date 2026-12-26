<script setup>
import { ref } from 'vue'
import { api } from '../api'

// 本地口令登录。页面不缓存角色、工作区或店铺，这些只来自服务端会话。
const emit = defineEmits(['logged-in'])
const form = ref({ username: '', password: '' })
const errorText = ref('')
const submitting = ref(false)

async function submit() {
  if (submitting.value) return
  errorText.value = ''
  submitting.value = true
  let result
  try {
    result = await api.login({
      username: form.value.username,
      password: form.value.password,
    })
  } catch {
    errorText.value = '无法连接本机平台，请检查服务后重试。'
    return
  } finally {
    submitting.value = false
  }
  if (result.ok) {
    emit('logged-in', result.data)
    return
  }
  errorText.value = result.data.detail || '登录失败。'
}
</script>

<template>
  <section class="auth-form" aria-labelledby="login-heading">
    <h2 id="login-heading">登录本机平台</h2>
    <p class="page-hint">使用本机账号登录，进入已授权的工作区。</p>
    <el-alert
      v-if="errorText"
      type="error"
      :closable="false"
      :title="errorText"
      show-icon
      style="margin-bottom: 16px"
    />
    <el-form label-position="top" :disabled="submitting" @submit.prevent="submit">
      <el-form-item label="账号标识">
        <el-input v-model="form.username" autocomplete="username" placeholder="请输入账号标识" />
      </el-form-item>
      <el-form-item label="口令">
        <el-input
          v-model="form.password"
          type="password"
          autocomplete="current-password"
          placeholder="请输入口令"
          show-password
        />
      </el-form-item>
      <el-button type="primary" native-type="submit" :loading="submitting">登录</el-button>
    </el-form>
  </section>
</template>
