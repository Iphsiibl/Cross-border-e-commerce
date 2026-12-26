<script setup>
import { defineAsyncComponent, onMounted, ref } from 'vue'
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
const AccountManager = defineAsyncComponent(() => import('./AccountManager.vue'))
const manager = props.identity.actions.includes('manage')
const includeDisabled = ref(false)
let sequence = 0

// 本工作区的读取面：店铺集合、账号集合与账号计数都由服务端按会话绑定的工作区
// 过滤后返回。页面不传工作区编号，也不提供切换到其他工作区或演示身份的入口。
const shops = ref([])
const accounts = ref([])
const accountTotal = ref(0)
const scopeError = ref('')

async function loadScope() {
  const token = ++sequence
  scopeError.value = ''
  shops.value = []
  accounts.value = []
  accountTotal.value = 0
  try {
    const [shopResult, accountResult] = await Promise.all([
      api.shops(), api.accounts(includeDisabled.value),
    ])
    if (token !== sequence) return
    if (!shopResult.ok || !accountResult.ok) {
      scopeError.value = shopResult.data.detail || accountResult.data.detail || '读取工作区失败。'
      return
    }
    shops.value = shopResult.data.items
    accounts.value = accountResult.data.items
    accountTotal.value = accountResult.data.total
  } catch {
    if (token === sequence) scopeError.value = '读取工作区失败，请刷新后重试。'
  }
}

async function onLogout() {
  busy.value = true
  const result = await api.logout()
  busy.value = false
  if (result.ok) {
    ElMessage.success('已退出，旧会话已失效。')
    emit('logged-out')
  }
}

onMounted(loadScope)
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
        <span class="identity-value">{{ props.identity.shop.code || '未授权' }}</span>
      </el-descriptions-item>
      <el-descriptions-item label="来源">
        <span class="identity-value">{{ props.identity.source }}</span>
      </el-descriptions-item>
      <el-descriptions-item v-if="identity.shop.code" label="站点">{{ props.identity.shop.site }}</el-descriptions-item>
      <el-descriptions-item v-if="identity.shop.code" label="时区">{{ props.identity.shop.timezone }}</el-descriptions-item>
      <el-descriptions-item v-if="identity.shop.code" label="币种">{{ props.identity.shop.currency }}</el-descriptions-item>
    </el-descriptions>
  </el-card>

  <el-card class="panel">
    <template #header>本工作区的店铺与账号</template>
    <el-alert
      v-if="scopeError"
      type="error"
      :closable="false"
      :title="scopeError"
      show-icon
      style="margin-bottom: 16px"
    />
    <div class="panel-header">
      <el-checkbox v-model="includeDisabled" @change="loadScope">显示已停用账号</el-checkbox>
      <el-button link type="primary" @click="loadScope">刷新</el-button>
    </div>
    <template v-if="!scopeError">
    <el-descriptions :column="2" border>
      <el-descriptions-item label="店铺数">{{ shops.length }}</el-descriptions-item>
      <el-descriptions-item label="启用账号数">{{ accountTotal }}</el-descriptions-item>
    </el-descriptions>
    <el-table :data="shops" size="small" style="margin-top: 16px">
      <el-table-column prop="code" label="店铺编号" />
      <el-table-column prop="display_name" label="显示名" />
      <el-table-column prop="site" label="站点" />
      <el-table-column prop="currency" label="币种" />
    </el-table>
    <AccountManager v-if="manager" :identity="identity" :accounts="accounts" @refresh="loadScope" />
    <el-table v-else :data="accounts" size="small" style="margin-top: 16px">
      <el-table-column prop="username" label="账号标识" />
      <el-table-column prop="role_label" label="角色" />
      <el-table-column prop="shop" label="绑定店铺" />
    </el-table>
    </template>
  </el-card>
</template>
