<script setup>
import { ref } from 'vue'
import { ElMessage } from 'element-plus'
import { api } from '../api'
import { businessFields, setupPayload } from '../setup'

// 首次创建本地管理员：账号标识、口令与工作区类型。
const emit = defineEmits(['created'])
const form = ref({
  username: '', password: '', passwordConfirm: '', workspaceKind: 'demo',
  manual: true, values: {},
})
const errorText = ref('')
const errorList = ref([])
const submitting = ref(false)

async function submit() {
  if (submitting.value) return
  errorText.value = ''
  errorList.value = []
  if (form.value.password !== form.value.passwordConfirm) {
    errorText.value = '两次输入的口令不一致。'
    return
  }
  let payload, result
  try { payload = setupPayload(form.value) }
  catch (error) { errorText.value = error.message; return }
  submitting.value = true
  try { result = await api.setup(payload) }
  catch {
    errorText.value = '未收到创建结果，请刷新页面核对后再操作。'
    return
  } finally { submitting.value = false }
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
  <section class="auth-form" aria-labelledby="setup-heading">
    <h2 id="setup-heading">首次创建本地管理员</h2>
    <p class="page-hint">设置登录凭据并选择工作区。创建后请用此账号登录。</p>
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
    <el-form label-position="top" :disabled="submitting" @submit.prevent="submit">
      <el-form-item label="账号标识">
        <el-input v-model="form.username" autocomplete="username" placeholder="设置本机登录账号标识" />
      </el-form-item>
      <el-form-item label="口令">
        <el-input
          v-model="form.password"
          type="password"
          autocomplete="new-password"
          show-password
          placeholder="设置登录口令"
        />
      </el-form-item>
      <el-form-item label="确认口令">
        <el-input
          v-model="form.passwordConfirm"
          type="password"
          autocomplete="new-password"
          placeholder="再次输入登录口令"
          show-password
        />
      </el-form-item>
      <el-form-item label="工作区类型">
        <el-radio-group v-model="form.workspaceKind" class="workspace-options" aria-label="工作区类型">
          <el-radio value="demo">演示工作区</el-radio>
          <el-radio value="business">业务工作区</el-radio>
        </el-radio-group>
      </el-form-item>
      <template v-if="form.workspaceKind === 'business'">
        <el-form-item label="业务配置">
          <el-radio-group v-model="form.manual" class="source-options" aria-label="业务配置">
            <el-radio :value="true">手动填写</el-radio>
            <el-radio :value="false">使用本机部署配置</el-radio>
          </el-radio-group>
        </el-form-item>
        <template v-if="form.manual">
          <p class="page-hint">请核对真实店铺和账期设置。创建后无法在此修改。业务区不会自动开通 ERP 权限。</p>
          <el-form-item v-for="([label, limit, hint], key) in businessFields" :key="key" :label="label" required>
            <el-input v-model="form.values[key]" :aria-label="label" :placeholder="hint"
                      :maxlength="limit" autocomplete="off" />
          </el-form-item>
        </template>
        <p v-else class="page-hint">仅适用于已在本机配齐七项业务参数的实例。未配置时请选择手动填写。</p>
      </template>
      <p v-else class="page-hint">演示区使用合成数据。请勿在此录入真实交易或客户资料。</p>
      <el-button type="primary" native-type="submit" :loading="submitting">创建本地管理员</el-button>
    </el-form>
  </section>
</template>

<style scoped>
.workspace-options {
  width: 100%;
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 10px;
}
.workspace-options .el-radio {
  box-sizing: border-box;
  min-width: 0;
  min-height: 44px;
  height: auto;
  padding: 8px 6px;
  justify-content: center;
  margin: 0;
  color: var(--ink);
  border: 1px solid var(--rule);
  border-radius: 9px;
}
.workspace-options .el-radio.is-checked {
  border-color: var(--el-color-primary);
  background: var(--el-color-primary-light-9);
}
.workspace-options .el-radio:focus-within {
  outline: 2px solid var(--el-color-primary);
  outline-offset: 2px;
}
.workspace-options :deep(.el-radio__label) {
  white-space: normal;
  padding-left: 7px;
  line-height: 1.4;
}
.source-options { column-gap: 16px; }
.source-options .el-radio { margin: 0; }
.error-list {
  margin: 0 0 16px;
  padding-left: 20px;
  color: #b3292c;
  font-size: 13px;
  line-height: 1.7;
}
</style>
