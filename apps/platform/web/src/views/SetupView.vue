<script setup>
import { ref } from 'vue'
import { ElMessage } from 'element-plus'
import { api } from '../api'

// 首次创建本地管理员：账号标识、口令与工作区类型。
const emit = defineEmits(['created'])
const form = ref({ username: '', password: '', passwordConfirm: '', workspaceKind: 'demo' })
const errorText = ref('')
const errorList = ref([])
const submitting = ref(false)

async function submit() {
  errorText.value = ''
  errorList.value = []
  if (form.value.password !== form.value.passwordConfirm) {
    errorText.value = '两次输入的口令不一致。'
    return
  }
  submitting.value = true
  const result = await api.setup({
    username: form.value.username,
    password: form.value.password,
    workspace_kind: form.value.workspaceKind,
  })
  submitting.value = false
  if (result.ok) {
    ElMessage.success('本地管理员创建成功，请用同一账号标识与口令登录。')
    emit('created', result.data)
    return
  }
  errorText.value = result.data.detail || '创建失败。'
  errorList.value = result.data.errors || []
}
</script>

<template>
  <el-card class="panel">
    <template #header>首次创建本地管理员</template>
    <el-alert
      v-if="errorText"
      type="error"
      :closable="false"
      :title="errorText"
      show-icon
      style="margin-bottom: 16px"
    />
    <ul v-if="errorList.length" class="error-list">
      <li v-for="item in errorList" :key="item">{{ item }}</li>
    </ul>
    <el-form label-width="110px" @submit.prevent="submit">
      <el-form-item label="账号标识">
        <el-input v-model="form.username" autocomplete="username" placeholder="本机登录账号标识" />
      </el-form-item>
      <el-form-item label="口令">
        <el-input
          v-model="form.password"
          type="password"
          autocomplete="new-password"
          show-password
          placeholder="由本机认证组件校验与存储"
        />
      </el-form-item>
      <el-form-item label="确认口令">
        <el-input
          v-model="form.passwordConfirm"
          type="password"
          autocomplete="new-password"
          show-password
        />
      </el-form-item>
      <el-form-item label="工作区类型">
        <el-radio-group v-model="form.workspaceKind">
          <el-radio value="demo">演示工作区</el-radio>
          <el-radio value="business">业务工作区</el-radio>
        </el-radio-group>
      </el-form-item>
      <el-form-item>
        <el-button type="primary" :loading="submitting" @click="submit">创建本地管理员</el-button>
      </el-form-item>
    </el-form>
  </el-card>
</template>

<style scoped>
.error-list {
  margin: 0 0 16px;
  padding-left: 20px;
  color: #c45656;
  font-size: 13px;
  line-height: 1.7;
}
</style>
