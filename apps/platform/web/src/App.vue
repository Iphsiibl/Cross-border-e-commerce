<script setup>
import { defineAsyncComponent, onMounted, ref } from 'vue'
import { api } from './api'
import { canMaintain } from './maintenance'
import { canOperate } from './operations'
import SetupView from './views/SetupView.vue'
import LoginView from './views/LoginView.vue'
import WorkspaceView from './views/WorkspaceView.vue'

const MaintenanceView = defineAsyncComponent(() => import('./views/MaintenanceView.vue'))
const OperationsView = defineAsyncComponent(() => import('./views/OperationsView.vue'))
const restored = ref(false)
// 页面只按服务端返回的身份渲染，不从浏览器语言或地区推断任何配置。
const view = ref('loading')
const identity = ref(null)

async function bootstrap() {
  const status = await api.setupStatus()
  if (status.ok && status.data.setup_required) {
    view.value = 'setup'
    return
  }
  const session = await api.session()
  if (session.ok) {
    identity.value = session.data
    const path = window.location.pathname
    if (['/maintenance', '/maintenance/'].includes(path) && canMaintain(session.data)) view.value = 'maintenance'
    else if (['/operations', '/operations/'].includes(path) && canOperate(session.data)) view.value = 'operations'
    else view.value = 'workspace'
    return
  }
  view.value = 'login'
}

function onCreated() {
  // 创建成功：随后用同一账号标识与同一口令登录。
  identity.value = null
  view.value = 'login'
}

function onLoggedIn(payload) {
  restored.value = false
  identity.value = payload
  view.value = 'workspace'
}

function onLoggedOut() {
  identity.value = null
  view.value = 'login'
}

function onRestored() {
  window.history.replaceState(null, '', '/')
  restored.value = true
  onLoggedOut()
}

onMounted(bootstrap)
</script>

<template>
  <main class="page" :class="{ 'workspace-page': ['workspace', 'maintenance', 'operations'].includes(view) }">
    <div v-if="['workspace', 'maintenance', 'operations'].includes(view)" class="product">跨境电商 Agent 平台</div>
    <template v-else>
    <h1 class="page-title">跨境电商 Agent 平台</h1>
    <p class="page-hint">
      本机服务仅监听回环地址。站点、时区与币种取本机显式配置，不随浏览器语言或地区变化。
    </p>
    </template>
    <el-alert v-if="restored" type="success" :closable="false" title="本机实例已恢复。请重新登录并核验角色与店铺权限。" />
    <el-alert v-if="view === 'loading'" type="info" :closable="false" title="正在读取本机状态……" />
    <SetupView v-else-if="view === 'setup'" @created="onCreated" />
    <LoginView v-else-if="view === 'login'" @logged-in="onLoggedIn" />
    <MaintenanceView v-else-if="view === 'maintenance'" :identity="identity" @restored="onRestored" />
    <OperationsView v-else-if="view === 'operations'" :identity="identity" />
    <WorkspaceView v-else-if="view === 'workspace'" :identity="identity" @logged-out="onLoggedOut" />
  </main>
</template>
